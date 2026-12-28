from __future__ import annotations

import logging
import re
import threading
import types
import typing
from dataclasses import dataclass, field
from http.client import ResponseNotReady
from importlib.metadata import version

import h2.config
import h2.connection
import h2.errors
import h2.events
import h2.exceptions

from .._base_connection import _TYPE_BODY
from .._collections import HTTPHeaderDict
from ..connection import (
    _CONTAINS_CONTROL_CHAR_RE,
    BaseProtocolHelper,
    HTTPConnection,
    HTTPSConnection,
    Stream,
    _get_default_user_agent,
)
from ..exceptions import ConnectionError, IncompleteRead, ProtocolError, StreamError
from ..response import _READ_CHUNK_SIZE, BytesQueueBuffer, HTTPResponse
from ..util import SKIP_HEADER, SKIPPABLE_HEADERS
from ..util.util import to_str

orig_HTTPSConnection = HTTPSConnection

T = typing.TypeVar("T")

log = logging.getLogger(__name__)

RE_IS_LEGAL_HEADER_NAME = re.compile(rb"^[!#$%&'*+\-.^_`|~0-9a-z]+$")
RE_IS_ILLEGAL_HEADER_VALUE = re.compile(rb"[\0\x00\x0a\x0d\r\n]|^[ \r\n\t]|[ \r\n\t]$")


def _is_legal_header_name(name: bytes) -> bool:
    """
    "An implementation that validates fields according to the definitions in Sections
    5.1 and 5.5 of [HTTP] only needs an additional check that field names do not
    include uppercase characters." (https://httpwg.org/specs/rfc9113.html#n-field-validity)

    `http.client._is_legal_header_name` does not validate the field name according to the
    HTTP 1.1 spec, so we do that here, in addition to checking for uppercase characters.

    This does not allow for the `:` character in the header name, so should not
    be used to validate pseudo-headers.
    """
    return bool(RE_IS_LEGAL_HEADER_NAME.match(name))


def _is_illegal_header_value(value: bytes) -> bool:
    """
    "A field value MUST NOT contain the zero value (ASCII NUL, 0x00), line feed
    (ASCII LF, 0x0a), or carriage return (ASCII CR, 0x0d) at any position. A field
    value MUST NOT start or end with an ASCII whitespace character (ASCII SP or HTAB,
    0x20 or 0x09)." (https://httpwg.org/specs/rfc9113.html#n-field-validity)
    """
    return bool(RE_IS_ILLEGAL_HEADER_VALUE.search(value))


class _LockedObject(typing.Generic[T]):
    """
    A wrapper class that hides a specific object behind a lock.
    The goal here is to provide a simple way to protect access to an object
    that cannot safely be simultaneously accessed from multiple threads. The
    intended use of this class is simple: take hold of it with a context
    manager, which returns the protected object.
    """

    __slots__ = (
        "lock",
        "_obj",
    )

    def __init__(self, obj: T):
        self.lock = threading.RLock()
        self._obj = obj

    def __enter__(self) -> T:
        self.lock.acquire()
        return self._obj

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: types.TracebackType | None,
    ) -> None:
        self.lock.release()


@dataclass
class HTTP2StreamData:
    url: str = field(default="")
    headers: list[tuple[bytes, bytes]] = field(default_factory=list)
    preload_content: bool = field(default=True)
    decode_content: bool = field(default=True)
    enforce_content_length: bool = field(default=True)
    status: int = field(default=0)
    response_headers: HTTPHeaderDict = field(default_factory=HTTPHeaderDict)
    response_buffer: BytesQueueBuffer = field(default_factory=BytesQueueBuffer)
    response_bytes_read: int = field(default=0)
    request_reset: bool = field(default=False)
    response_reset: bool = field(default=False)
    response_eof: bool = field(default=False)

    def is_eof(self) -> bool:
        return (
            # Check the flags first because the reader sets them after
            # adding the last data.
            (self.response_eof or self.response_reset)
            and len(self.response_buffer) == 0
        )


class HTTP2ProtocolHelper(BaseProtocolHelper):
    """Protocol helper class for HTTP/2."""

    name: str = "http2"
    version_checked: bool = False

    def __init__(self, conn: HTTPConnection):

        if not HTTP2ProtocolHelper.version_checked:
            # check if h2 version is valid
            h2_version = version("h2")
            if not h2_version.startswith("4."):
                raise ImportError(
                    "urllib3 v2 supports h2 version 4.x.x, currently "
                    f"the 'h2' module is compiled with {h2_version!r}. "
                    "See: https://github.com/urllib3/urllib3/issues/3290"
                )
            HTTP2ProtocolHelper.version_checked = True

        super().__init__(conn)

        # the h2 connection object
        self._h2_conn = self._new_h2_conn()

        # Only one thread at a time reads from the socket and stores
        # events and data in the _stream_data dictionary.
        # The condition is notified after each read, so waiting threads
        # can check if they can continue.
        self._receive_condition = threading.Condition()
        self._receiving: bool = False

        # the _stream_data dict holds state and data buffers for active streams
        self._stream_data: dict[Stream | int, HTTP2StreamData] = {}

        # keep track of when the server wants to end the connection and sent a GOAWAY frame
        self._goaway_received: bool = False

        # the h2 package currently considers the receipt of a GOAWAY frame an
        # immediate end (in spite of being a mistake according to the HTTP/2 spec)
        # and will raise ProtocolError when data received after this is given to
        # it, so we consider this error as fatal
        self._protocol_error: bool = False

    def _new_h2_conn(self) -> _LockedObject[h2.connection.H2Connection]:
        config = h2.config.H2Configuration(client_side=True)
        return _LockedObject(h2.connection.H2Connection(config=config))

    def connect(self) -> None:
        with self._h2_conn as h2_conn:
            h2_conn.initiate_connection()
            h2_conn.update_settings({h2.settings.SettingCodes.ENABLE_PUSH: 0})
            if data_to_send := h2_conn.data_to_send():
                if self.conn.sock is None:  # Defensive:
                    self.conn.connect()
                self.conn.sock.sendall(data_to_send)

        if self.conn.sock is not None:
            self.conn.sock.settimeout(self.conn.timeout)

    def is_connected(self) -> bool:
        if not super().is_connected():
            return False
        # if the server is gracefully closing this connection we say we are not
        # connected, so that the caller does not send more streams
        return not self._goaway_received

    def putrequest(
        self,
        method: str,
        url: str,
        skip_host: bool = False,
        skip_accept_encoding: bool = False,
        stream: Stream | None = None,
    ) -> bool:
        """putrequest
        This deviates from the HTTPConnection method signature since we never need to override
        sending accept-encoding headers or the host header.
        """
        if skip_host:
            raise NotImplementedError("`skip_host` isn't supported")
        if skip_accept_encoding:
            raise NotImplementedError("`skip_accept_encoding` isn't supported")
        if stream is None:
            raise ConnectionError("`stream` cannot be None")
        if stream in self._stream_data:
            raise ConnectionError("`put_request` was already called for this stream")

        match = _CONTAINS_CONTROL_CHAR_RE.search(method)
        if match:
            raise ValueError(
                f"Method cannot contain non-token characters {method!r} (found at least {match.group()!r})"
            )

        self._stream_data[stream] = HTTP2StreamData()
        self._stream_data[stream].url = url or "/"
        self.conn._validate_path(url)  # type: ignore[attr-defined]

        port = self.conn.port if self.conn.port is not None else self.conn.default_port
        if ":" in self.conn.host:
            authority = f"[{self.conn.host}]:{port}"
        else:
            authority = f"{self.conn.host}:{port}"

        self._stream_data[stream].headers.append(
            (
                b":scheme",
                b"https" if isinstance(self.conn, HTTPSConnection) else b"http",
            )
        )
        self._stream_data[stream].headers.append((b":method", method.encode()))
        self._stream_data[stream].headers.append((b":authority", authority.encode()))
        self._stream_data[stream].headers.append((b":path", url.encode()))

        return True

    def putheader(
        self, header: str, *values: str, stream: Stream | None = None
    ) -> bool:
        # TODO SKIPPABLE_HEADERS from urllib3 are ignored.
        if stream is None:
            raise ConnectionError("`stream` cannot be None")

        encoded_header = header.encode() if isinstance(header, str) else header
        encoded_header = (
            encoded_header.lower()
        )  # A lot of upstream code uses capitalized headers.
        if not _is_legal_header_name(encoded_header):
            raise ValueError(f"Illegal header name {str(header)}")

        for value in values:
            if not (isinstance(value, str) and value == SKIP_HEADER):
                encoded_value: bytes
                if hasattr(value, "encode"):
                    encoded_value = value.encode("latin-1")
                elif isinstance(value, int):
                    encoded_value = str(value).encode("ascii")
                else:
                    encoded_value = value  # type: ignore[assignment]
                if _is_illegal_header_value(encoded_value):
                    raise ValueError(f"Illegal header value {str(value)}")
                self._stream_data[stream].headers.append(
                    (encoded_header, encoded_value)
                )
            elif to_str(header.lower()) not in SKIPPABLE_HEADERS:
                skippable_headers = "', '".join(
                    [str.title(header) for header in sorted(SKIPPABLE_HEADERS)]
                )
                raise ValueError(
                    f"urllib3.util.SKIP_HEADER only supports '{skippable_headers}'"
                )
        return True

    def endheaders(
        self, message_body: typing.Any = None, stream: Stream | None = None
    ) -> bool:
        if stream is None:
            raise ConnectionError("`stream` cannot be None")

        with self._h2_conn as h2_conn:
            stream.stream_id = h2_conn.get_next_available_stream_id()

            h2_conn.send_headers(
                stream_id=stream.stream_id,
                headers=self._stream_data[stream].headers,
                end_stream=(message_body is None),
            )
            if data_to_send := h2_conn.data_to_send():
                if self.conn.is_closed:  # Defensive:
                    self.conn.connect()
                if self._goaway_received or self._protocol_error:
                    raise ConnectionError("server does not accept new streams")
                self.conn.sock.sendall(data_to_send)

            # for convenience we associate the stream data also with the h2 stream ID
            self._stream_data[stream.stream_id] = self._stream_data[stream]
        return True

    def request(
        self,
        method: str,
        url: str,
        body: _TYPE_BODY | None = None,
        headers: typing.Mapping[str, str] | None = None,
        *,
        chunked: bool = False,
        preload_content: bool = True,
        decode_content: bool = True,
        enforce_content_length: bool = True,
    ) -> Stream:
        """Send an HTTP/2 request"""
        if chunked:
            # TODO this is often present from upstream.
            # raise NotImplementedError("`chunked` isn't supported with HTTP/2")
            pass

        # Update the inner socket's timeout value to send the request.
        # This only triggers if the connection is re-used.
        if self.conn.sock is not None:
            self.conn.sock.settimeout(self.conn.timeout)

        stream = Stream(self.conn)
        self.putrequest(method, url, stream=stream)

        # store response options in the stream data
        self._stream_data[stream].preload_content = preload_content
        self._stream_data[stream].decode_content = decode_content
        self._stream_data[stream].enforce_content_length = enforce_content_length

        headers = headers or {}
        header_keys = frozenset(to_str(k.lower()) for k in headers)
        for k, v in headers.items():
            if k.lower() == "transfer-encoding" and v == "chunked":
                continue
            else:
                self.putheader(k, v, stream=stream)

        if "user-agent" not in header_keys:
            self.putheader("User-Agent", _get_default_user_agent(), stream=stream)

        if body:
            self.endheaders(message_body=body, stream=stream)
            self.send(body, stream=stream)
        else:
            self.endheaders(stream=stream)
        return stream

    def _receive(self, until: typing.Callable[[], bool]) -> None:
        """Process events until the ``until`` callable returns True.

        This is a generic event loop that runs until a condition provided by the
        caller triggers. Any data events for any streams that are received are
        cached. A connection that is terminated by the server raises a
        ``ConnectionError``.

        If another thread is already reading from the socket, wait for its read
        to finish and check ``until`` again.
        """
        while True:
            with self._receive_condition:
                if until():
                    return
                if self._receiving:
                    self._receive_condition.wait()
                    if until():
                        return
                    if self._receiving:
                        # another thread is still receiving events, so we wait again
                        continue
                self._receiving = True
            try:
                if self._protocol_error:
                    raise ProtocolError("An unrecoverable error has occurred")
                if received_data := self.conn.sock.recv(65535):
                    with self._h2_conn as h2_conn:
                        try:
                            events = h2_conn.receive_data(received_data)
                        except h2.exceptions.ProtocolError:
                            self._protocol_error = True
                            raise ProtocolError("An unrecoverable error has occurred")
                        for event in events:
                            if isinstance(event, h2.events.ConnectionTerminated):
                                self._goaway_received = True
                            elif isinstance(event, h2.events.ResponseReceived):
                                if event.stream_id in self._stream_data:
                                    status = None
                                    headers = HTTPHeaderDict()
                                    for header, value in event.headers:
                                        if header == b":status":
                                            status = int(value.decode())
                                        else:
                                            headers.add(
                                                header.decode("ascii"),
                                                value.decode("ascii"),
                                            )
                                    if not status:  # Defensive:
                                        raise ConnectionError("Missing response status")
                                    self._stream_data[
                                        event.stream_id
                                    ].response_headers = headers
                                    # Set the status last because waiting
                                    # threads check it without this lock.
                                    self._stream_data[event.stream_id].status = status
                            elif isinstance(event, h2.events.DataReceived):
                                if event.flow_controlled_length > 0:
                                    # release the amount read back to the connection window
                                    # also release padding bytes to the stream window
                                    # data bytes will be released to the stream when they are read
                                    try:
                                        h2_conn.increment_flow_control_window(
                                            event.flow_controlled_length, None
                                        )
                                        if event.flow_controlled_length > len(
                                            event.data
                                        ):
                                            h2_conn.increment_flow_control_window(
                                                event.flow_controlled_length
                                                - len(event.data),
                                                event.stream_id,
                                            )
                                    except (
                                        h2.exceptions.StreamClosedError
                                    ):  # Defensive:
                                        pass
                                if event.stream_id in self._stream_data:
                                    self._stream_data[
                                        event.stream_id
                                    ].response_buffer.put(event.data)
                                else:  # Defensive:
                                    # release this buffer, since we aren't going to use it
                                    try:
                                        h2_conn.increment_flow_control_window(
                                            len(event.data), event.stream_id
                                        )
                                    except (
                                        h2.exceptions.StreamClosedError
                                    ):  # Defensive:
                                        pass
                            elif isinstance(event, h2.events.StreamReset):
                                if event.stream_id in self._stream_data:
                                    if (
                                        event.error_code
                                        != h2.errors.ErrorCodes.NO_ERROR
                                    ):
                                        self._stream_data[
                                            event.stream_id
                                        ].response_reset = True
                                    else:
                                        self._stream_data[
                                            event.stream_id
                                        ].request_reset = True
                            elif isinstance(event, h2.events.StreamEnded):
                                if event.stream_id in self._stream_data:
                                    self._stream_data[event.stream_id].response_eof = (
                                        True
                                    )
                        if data_to_send := h2_conn.data_to_send():
                            self.conn.sock.sendall(data_to_send)
                else:
                    raise ConnectionError("The connection was closed")
            finally:
                with self._receive_condition:
                    self._receiving = False
                    self._receive_condition.notify_all()

    def _wait_for_response(self, stream: Stream) -> None:
        """Process events until the given stream returned a response."""
        assert stream.stream_id in self._stream_data
        stream_data = self._stream_data[stream.stream_id]
        self._receive(lambda: stream_data.status > 0 or stream_data.is_eof())

    def _wait_for_data(self, stream: Stream) -> None:
        """Process events until the given stream has response data available."""
        assert stream.stream_id in self._stream_data
        stream_data = self._stream_data[stream.stream_id]
        self._receive(
            lambda: len(stream_data.response_buffer) > 0 or stream_data.is_eof()
        )

    def _wait_for_flow_control(self, stream: Stream) -> int:
        """Process events until the given stream's flow control window is
        greater than zero or the stream was reset by the server."""
        if not stream.stream_id:  # Defensive:
            raise ConnectionError("Must call `request` to create a stream")

        window_size: int = 0

        def can_write() -> bool:
            # we will process events until one of:
            # - the flow control window is updated and is greater than 0
            # - the server reset the stream
            with self._h2_conn as h2_conn:
                nonlocal window_size
                window_size = h2_conn.local_flow_control_window(stream.stream_id)  # type: ignore[arg-type]
                return window_size > 0 or (
                    stream.stream_id in self._stream_data
                    and (
                        self._stream_data[stream.stream_id].response_eof
                        or self._stream_data[stream.stream_id].response_reset
                        or self._stream_data[stream.stream_id].request_reset
                    )
                )

        self._receive(can_write)
        return window_size

    def getresponse(self, stream: Stream | None = None) -> HTTPResponse:
        if stream is None:  # Defensive:
            raise ConnectionError("`stream` cannot be None")
        if not stream.stream_id or stream.stream_id not in self._stream_data:
            raise ResponseNotReady()

        # Since the connection's timeout value may have been updated
        # we need to set the timeout on the socket.
        self.conn.sock.settimeout(self.conn.timeout)

        self._wait_for_response(stream)
        stream_data = self._stream_data[stream]

        return HTTP2Response(
            request_url=stream_data.url,
            status=stream_data.status,
            headers=stream_data.response_headers,
            stream=stream,
            stream_data=stream_data,
            preload_content=stream_data.preload_content,
            decode_content=stream_data.decode_content,
            enforce_content_length=stream_data.enforce_content_length,
        )

    def _write_with_flow_control(self, data: bytes, stream: Stream) -> None:
        if not stream.stream_id:  # Defensive:
            raise ConnectionError("Must call `request` to create a stream")
        # A view avoids copying the rest of the data after each batch.
        view = memoryview(data)
        while view:
            if self._wait_for_flow_control(stream) <= 0:
                # this happens when the stream is reset by the server
                if self._stream_data[stream].response_reset:
                    # the server halted the stream and will not be sending a response
                    raise StreamError("The stream was reset")
                else:
                    # the server wants us to stop sending, but will send a response anyway
                    break
            with self._h2_conn as h2_conn:
                # Check again because the window may have changed.
                window = h2_conn.local_flow_control_window(stream.stream_id)
                if window <= 0:  # Defensive:
                    continue
                # Respect the max outbound frame size, but batch a few
                # frames to send fewer TLS records. The frame size is
                # usually 16 KiB, and such a frame with its header takes
                # two records, the second one very tiny.
                frame_size = h2_conn.max_outbound_frame_size
                batch = view[: min(window, 65536)]
                for start in range(0, len(batch), frame_size):
                    h2_conn.send_data(
                        stream.stream_id,
                        batch[start : start + frame_size],
                        end_stream=False,
                    )
                view = view[len(batch) :]
                if data_to_send := h2_conn.data_to_send():
                    self.conn.sock.sendall(data_to_send)

    def send(self, data: typing.Any, stream: Stream | None = None) -> bool:
        if stream is None:
            raise ConnectionError("`stream` cannot be None")
        if not stream.stream_id:
            raise ConnectionError("Must call `request` to create a stream")

        with self._h2_conn as h2_conn:
            if data_to_send := h2_conn.data_to_send():
                self.conn.sock.sendall(data_to_send)

        if hasattr(data, "read"):  # file-like objects
            while True:
                chunk = data.read(self.conn.blocksize)
                if not chunk:
                    break
                if isinstance(chunk, str):
                    chunk = chunk.encode()
                self._write_with_flow_control(chunk, stream)
            with self._h2_conn as h2_conn:
                h2_conn.end_stream(stream.stream_id)
                if data_to_send := h2_conn.data_to_send():
                    self.conn.sock.sendall(data_to_send)
            return True

        if isinstance(data, str):  # str -> bytes
            data = data.encode()

        try:
            if isinstance(data, bytes):
                self._write_with_flow_control(data, stream)
                with self._h2_conn as h2_conn:
                    h2_conn.end_stream(stream.stream_id)
                    if data_to_send := h2_conn.data_to_send():
                        self.conn.sock.sendall(data_to_send)
            else:
                for chunk in data:
                    self._write_with_flow_control(chunk, stream)
                with self._h2_conn as h2_conn:
                    h2_conn.end_stream(stream.stream_id)
                    if data_to_send := h2_conn.data_to_send():
                        self.conn.sock.sendall(data_to_send)
        except TypeError:
            raise TypeError(
                "`data` should be str, bytes, iterable, or file. got %r" % type(data)
            )
        return True

    def read_stream(self, stream: Stream, n: int = 0) -> bytes:
        """Read bytes from a stream."""
        if stream not in self._stream_data:  # Defensive:
            return b""
        stream_data = self._stream_data[stream]
        data = b""
        while len(stream_data.response_buffer) > 0 or not stream_data.is_eof():
            new_data = b""
            # The reader thread adds data to the buffer under this lock.
            with self._h2_conn as h2_conn:
                if n > 0:
                    need = n - len(data)
                    if need > 0 and len(stream_data.response_buffer) > 0:
                        new_data = stream_data.response_buffer.get(need)
                else:
                    new_data += stream_data.response_buffer.get_all()
                data += new_data
                # release the amount of bytes consumed to the stream's
                # flow control window
                if len(new_data) > 0:
                    try:
                        h2_conn.increment_flow_control_window(
                            len(new_data), stream.stream_id
                        )
                        if data_to_send := h2_conn.data_to_send():
                            self.conn.sock.sendall(data_to_send)
                    except h2.exceptions.StreamClosedError:
                        pass
            if n > 0 and len(data) == n:
                break  # we have what we need
            self._wait_for_data(stream)
        if n == 0:
            with self._h2_conn:
                data += stream_data.response_buffer.get_all()
        if stream_data.response_reset:
            if n == 0 or len(data) < n:
                raise StreamError("The stream was reset")
        if stream_data.response_eof and len(stream_data.response_buffer) == 0:
            # we just read the last of the response, so we can close the stream
            self.close_stream(stream)
        return data

    def num_streams(self) -> int:
        return len([s for s in self._stream_data if isinstance(s, Stream)])

    def is_stream_closed(self, stream: Stream | None = None) -> bool:
        if stream is None:  # Defensive:
            return True
        return stream not in self._stream_data

    def close(self) -> None:
        with self._h2_conn as h2_conn:
            try:
                h2_conn.close_connection()
                if data := h2_conn.data_to_send():
                    self.conn.sock.sendall(data)
            except Exception:
                pass

        # Reset all our HTTP/2 connection state.
        self._h2_conn = self._new_h2_conn()

        # remove stream IDs for active streams, as we don't want these streams
        # to collide with new streams that may be created later on on a
        # reconnection
        for s in self._stream_data:
            if isinstance(s, Stream):
                s.stream_id = None
        self._stream_data = {}
        self._goaway_received = False
        self._protocol_error = False

    def close_stream(self, stream: Stream | None = None) -> None:
        if stream is None:
            raise ConnectionError("`stream` cannot be None")
        if not stream.stream_id:
            raise ConnectionError("Must call `request` to create a stream")

        reset_code = h2.errors.ErrorCodes.NO_ERROR
        if stream in self._stream_data and not self._stream_data[stream].response_eof:
            reset_code = h2.errors.ErrorCodes.CANCEL
        with self._h2_conn as h2_conn:
            try:
                h2_conn.reset_stream(stream.stream_id, error_code=reset_code)
                if data := h2_conn.data_to_send():
                    self.conn.sock.sendall(data)
            except Exception:
                pass

            # Delete under the lock because the reader thread may be
            # using the data.
            if stream in self._stream_data:
                del self._stream_data[stream]
            if stream.stream_id in self._stream_data:
                del self._stream_data[stream.stream_id]
        stream.stream_id = None


class HTTP2Response(HTTPResponse):
    def __init__(
        self,
        status: int,
        headers: HTTPHeaderDict,
        request_url: str,
        stream: Stream,
        stream_data: HTTP2StreamData,
        preload_content: bool = True,
        decode_content: bool = True,
        enforce_content_length: bool = True,
    ) -> None:
        self._stream = stream
        self._stream_data = stream_data
        super().__init__(
            status=status,
            headers=headers,
            # Following CPython, we map HTTP versions to major * 10 + minor integers
            version=20,
            version_string="HTTP/2",
            # No reason phrase in HTTP/2
            reason=None,
            preload_content=preload_content,
            decode_content=decode_content,
            enforce_content_length=enforce_content_length,
            request_url=request_url,
            sock_shutdown=lambda _: None,
        )

    def _raw_read(
        self,
        amt: int | None = None,
        *,
        read1: bool = False,
    ) -> bytes:
        with self._error_catcher(close_connection_on_error=False):
            if self._stream.stream_id is None:
                # the connection has been closed
                if self.length_remaining == 0:
                    return b""
                raise IncompleteRead(self._fp_bytes_read, self.length_remaining or 0)
            data: bytes = self._stream.conn._protocol_helper.read_stream(  # type: ignore[attr-defined]
                self._stream, amt or 0
            )
            self._fp_bytes_read += len(data)
            if self.length_remaining is not None:
                self.length_remaining -= len(data)
            if not data:
                if (
                    self.enforce_content_length
                    and self.length_remaining is not None
                    and self.length_remaining != 0
                ):
                    raise IncompleteRead(self._fp_bytes_read, self.length_remaining)
            if not data or self._stream_data.is_eof():
                self.release_conn()
        return data

    def stream(
        self, amt: int | None = _READ_CHUNK_SIZE, decode_content: bool | None = None
    ) -> typing.Generator[bytes]:
        """
        A generator wrapper for the read() method. A call will block until
        ``amt`` bytes have been read from the connection or until the
        connection is closed.

        :param amt:
            How much of the content to read. The generator will return up to
            much data per iteration, but may return less. This is particularly
            likely when using compressed data. However, the empty string will
            never be returned.

        :param decode_content:
            If True, will attempt to decode the body based on the
            'content-encoding' header.
        """
        if amt == 0:  # Defensive:
            return

        while (
            not self._stream_data.response_eof
            or len(self._stream_data.response_buffer) > 0
            or len(self._decoded_buffer) > 0
            or (self._decoder and self._decoder.has_unconsumed_tail)
        ):
            data = self.read(amt=amt, decode_content=decode_content)

            if data:
                yield data

    @property
    def data(self) -> bytes:
        # For backwards-compat with earlier urllib3 0.4 and earlier.
        if self._body:
            return self._body  # type: ignore[return-value]

        return self.read(cache_content=True)

    def drain_conn(self) -> None:
        super().drain_conn()
        self._stream.close()
        self.release_conn()

    @property
    def closed(self) -> bool:
        return self._stream.is_closed()

    def isclosed(self) -> bool:
        return self.closed

    def close(self) -> None:
        self._stream.close()
        self.release_conn()
