from __future__ import annotations

import contextlib
import socket
import threading
import typing
from concurrent.futures import ThreadPoolExecutor
from test import LONG_TIMEOUT
from unittest import mock

import h2.config
import h2.connection
import h2.events
import h2.exceptions
import h2.settings
import pytest
from h2.errors import ErrorCodes

from urllib3.connection import (
    HTTPConnection,
    HTTPSConnection,
    Stream,
    _get_default_user_agent,
)
from urllib3.exceptions import ProtocolError, StreamError
from urllib3.http2.connection import (
    HTTP2ProtocolHelper,
    HTTP2StreamData,
    _is_illegal_header_value,
    _is_legal_header_name,
)

_DEFAULT_SETTINGS = h2.settings.Settings()
INITIAL_WINDOW_SIZE = _DEFAULT_SETTINGS.initial_window_size
MAX_FRAME_SIZE = _DEFAULT_SETTINGS.max_frame_size

# [1] https://httpwg.org/specs/rfc9113.html#n-field-validity


class _H2Pair(typing.NamedTuple):
    """
    A client connection and the HTTP/2 server on the other end of its
    socket.
    """

    conn: HTTPConnection
    server: h2.connection.H2Connection
    server_sock: socket.socket
    executor: ThreadPoolExecutor

    def flush(self) -> None:
        self.server_sock.sendall(self.server.data_to_send())

    def serve_until(self, event_type: type[h2.events.Event]) -> list[h2.events.Event]:
        """
        Run the server side until it receives an event of the given type.
        """
        events: list[h2.events.Event] = []
        while not any(isinstance(event, event_type) for event in events):
            received = self.server_sock.recv(65535)
            assert received, "the client closed the connection"
            for event in self.server.receive_data(received):
                events.append(event)
                if isinstance(event, h2.events.DataReceived) and event.data:
                    self.server.increment_flow_control_window(
                        len(event.data), event.stream_id
                    )
            self.flush()
        return events


@pytest.fixture
def h2_pair() -> typing.Generator[_H2Pair]:
    """
    For tests that need real sockets because patching is not enough.
    For example, when a thread must block in ``recv()``.
    """
    client_sock, server_sock = socket.socketpair()
    server_sock.settimeout(LONG_TIMEOUT)
    server = h2.connection.H2Connection(
        config=h2.config.H2Configuration(client_side=False)
    )
    conn = HTTPConnection("localhost", http1=False, http2=True, timeout=LONG_TIMEOUT)
    conn.sock = client_sock

    # The server socket closes first, so client threads don't hang if a
    # test fails.
    with (
        contextlib.closing(client_sock),
        ThreadPoolExecutor() as executor,
        contextlib.closing(server_sock),
    ):
        conn._protocol_helper.connect()
        server.initiate_connection()
        yield _H2Pair(conn, server, server_sock, executor)


class TestHTTP2Connection:
    def test__is_legal_header_name(self) -> None:
        assert _is_legal_header_name(b"foo"), "foo"
        assert _is_legal_header_name(b"foo-bar"), "foo-bar"
        assert _is_legal_header_name(b"foo-bar-baz"), "foo-bar-baz"

        # A field name MUST NOT contain characters in the ranges 0x00-0x20,
        # 0x41-0x5a, or 0x7f-0xff (all ranges inclusive). [1]
        for i in range(0x00, 0x20):
            assert not _is_legal_header_name(
                f"foo{chr(i)}bar".encode()
            ), f"foo\\x{i}bar"
        for i in range(0x41, 0x5A):
            assert not _is_legal_header_name(
                f"foo{chr(i)}bar".encode()
            ), f"foo\\x{i}bar"
        for i in range(0x7F, 0xFF):
            assert not _is_legal_header_name(
                f"foo{chr(i)}bar".encode()
            ), f"foo\\x{i}bar"

        # This specifically excludes all non-visible ASCII characters, ASCII SP
        # (0x20), and uppercase characters ('A' to 'Z', ASCII 0x41 to 0x5a). [1]
        assert not _is_legal_header_name(b"foo bar"), "foo bar"
        assert not _is_legal_header_name(b"foo\x20bar"), "foo\\x20bar"
        assert not _is_legal_header_name(b"Foo-Bar"), "Foo-Bar"

        # With the exception of pseudo-header fields (Section 8.3), which have a
        # name that starts with a single colon, field names MUST NOT include a
        # colon (ASCII COLON, 0x3a). [1]
        assert not _is_legal_header_name(b":foo"), ":foo"
        assert not _is_legal_header_name(b"foo:bar"), "foo:bar"
        assert not _is_legal_header_name(b"foo:"), "foo:"

    def test__is_illegal_header_value(self) -> None:
        assert not _is_illegal_header_value(b"foo"), "foo"
        assert not _is_illegal_header_value(b"foo bar"), "foo bar"
        assert not _is_illegal_header_value(b"foo\tbar"), "foo\\tbar"

        # A field value MUST NOT contain the zero value (ASCII NUL, 0x00), line
        # feed (ASCII LF, 0x0a), or carriage return (ASCII CR, 0x0d) at any
        # position. [1]
        assert _is_illegal_header_value(b"foo\0bar"), "foo\\0bar"
        assert _is_illegal_header_value(b"foo\x00bar"), "foo\\x00bar"
        assert _is_illegal_header_value(b"foo\x0abar"), "foo\\x0abar"
        assert _is_illegal_header_value(b"foo\x0dbar"), "foo\\x0dbar"
        assert _is_illegal_header_value(b"foo\rbar"), "foo\\rbar"
        assert _is_illegal_header_value(b"foo\nbar"), "foo\\nbar"
        assert _is_illegal_header_value(b"foo\r\nbar"), "foo\\r\\nbar"

        # A field value MUST NOT start or end with an ASCII whitespace character
        # (ASCII SP or HTAB, 0x20 or 0x09). [1]
        assert _is_illegal_header_value(b" foo"), " foo"
        assert _is_illegal_header_value(b"foo "), "foo "
        assert _is_illegal_header_value(b"foo\x20"), "foo\\x20"
        assert _is_illegal_header_value(b"\tfoo"), "\\tfoo"
        assert _is_illegal_header_value(b"foo\t"), "foo\\t"
        assert _is_illegal_header_value(b"foo\x09"), "foo\\x09"

    def test_default_socket_options(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        assert conn.socket_options == [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]
        assert conn.port == 443

    def test_putheader(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        stream = Stream(conn)
        conn.putrequest("GET", "/", stream=stream)
        conn.putheader("foo", "bar", stream=stream)
        conn.putheader("Content-Length", 42, stream=stream)  # type: ignore[arg-type]
        protocol_helper = typing.cast(HTTP2ProtocolHelper, conn._protocol_helper)
        assert (b"foo", b"bar") in protocol_helper._stream_data[stream].headers
        assert (b"content-length", b"42") in protocol_helper._stream_data[
            stream
        ].headers

    def test_request_putheader(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper.putheader = mock.MagicMock(return_value=None)  # type: ignore[method-assign]
        conn.request("GET", "/", headers={"foo": "bar"})
        conn._protocol_helper.putheader.assert_has_calls(
            [
                mock.call("foo", "bar", stream=conn._last_stream),
                mock.call(
                    "User-Agent", _get_default_user_agent(), stream=conn._last_stream
                ),
            ]
        )

    def test_putrequest_StreamError(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )

        with pytest.raises(StreamError):
            conn.putrequest("GET", "/")

        stream = Stream(conn)
        conn.putrequest("GET", "/", stream=stream)
        with pytest.raises(StreamError):
            conn.putrequest("GET", "/", stream=stream)

    def test_putheader_ValueError(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        stream = Stream(conn)

        with pytest.raises(ValueError):
            conn.putheader("foo\0bar", "baz", stream=stream)
        with pytest.raises(ValueError):
            conn.putheader("foo", "foo\r\nbar", stream=stream)
        # HTTPConnection.putheader validates first; the HTTP/2 helper keeps its
        # own guard for the request() path.
        helper = typing.cast(HTTP2ProtocolHelper, conn._protocol_helper)
        with pytest.raises(ValueError):
            helper.putheader("foo", "foo\r\nbar", stream=stream)

    def test_putheader_StreamError(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)

        with pytest.raises(StreamError):
            conn.putheader("foo", "bar")

    def test_endheaders_StreamError(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        with pytest.raises(StreamError):
            conn.endheaders()

    def test_send_StreamError(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)

        with pytest.raises(StreamError):
            conn.send(b"foo")

        stream = Stream(conn)
        with pytest.raises(StreamError):
            conn.send(b"foo", stream=stream)

    def test_send_bytes(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        stream = Stream(conn)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"bar")  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.end_stream = mock.Mock(return_value=None)  # type: ignore[attr-defined]

        conn.putrequest("GET", "/", stream=stream)
        conn.endheaders(stream=stream)
        conn.send(b"foo", stream=stream)

        conn._protocol_helper._h2_conn._obj.data_to_send.assert_called_with()  # type: ignore[attr-defined]
        conn.sock.sendall.assert_called_with(b"bar")
        conn._protocol_helper._h2_conn._obj.send_data.assert_called_with(  # type: ignore[attr-defined]
            1, b"foo", end_stream=False
        )
        conn._protocol_helper._h2_conn._obj.end_stream.assert_called_with(1)  # type: ignore[attr-defined]

    def test_send_str(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        stream = Stream(conn)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"bar")  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.end_stream = mock.Mock(return_value=None)  # type: ignore[attr-defined]

        conn.putrequest("GET", "/", stream=stream)
        conn.endheaders(message_body=b"foo", stream=stream)
        conn.send("foo", stream=stream)

        conn._protocol_helper._h2_conn._obj.data_to_send.assert_called_with()  # type: ignore[attr-defined]
        conn.sock.sendall.assert_called_with(b"bar")
        conn._protocol_helper._h2_conn._obj.send_data.assert_called_with(  # type: ignore[attr-defined]
            1, b"foo", end_stream=False
        )
        conn._protocol_helper._h2_conn._obj.end_stream.assert_called_with(1)  # type: ignore[attr-defined]

    def test_send_iter(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        stream = Stream(conn)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"baz")  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.end_stream = mock.Mock(return_value=None)  # type: ignore[attr-defined]

        conn.putrequest("GET", "/", stream=stream)
        conn.endheaders(message_body=[b"foo", b"bar"], stream=stream)
        conn.send([b"foo", b"bar"], stream=stream)

        conn._protocol_helper._h2_conn._obj.data_to_send.assert_has_calls(  # type: ignore[attr-defined]
            [
                mock.call(),
                mock.call(),
            ]
        )
        conn.sock.sendall.assert_has_calls(
            [
                mock.call(b"baz"),
                mock.call(b"baz"),
            ]
        )
        conn._protocol_helper._h2_conn._obj.send_data.assert_has_calls(  # type: ignore[attr-defined]
            [
                mock.call(1, b"foo", end_stream=False),
                mock.call(1, b"bar", end_stream=False),
            ]
        )
        conn._protocol_helper._h2_conn._obj.end_stream.assert_called_with(1)  # type: ignore[attr-defined]

    def test_send_file_str(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        stream = Stream(conn)
        mock_open = mock.mock_open(read_data="foo\r\nbar\r\n")
        with mock.patch("builtins.open", mock_open):
            conn.sock = mock.MagicMock(
                sendall=mock.Mock(return_value=None),
            )
            conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"foo")  # type: ignore[attr-defined]
            conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
            conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]
            conn._protocol_helper._h2_conn._obj.end_stream = mock.Mock(return_value=None)  # type: ignore[attr-defined]

            with open("foo") as body:
                conn.putrequest("GET", "/", stream=stream)
                conn.endheaders(message_body=body, stream=stream)
                conn.send(body, stream=stream)

                conn._protocol_helper._h2_conn._obj.data_to_send.assert_called_with()  # type: ignore[attr-defined]
                conn.sock.sendall.assert_called_with(b"foo")
                conn._protocol_helper._h2_conn._obj.send_data.assert_called_with(  # type: ignore[attr-defined]
                    1, b"foo\r\nbar\r\n", end_stream=False
                )
                conn._protocol_helper._h2_conn._obj.end_stream.assert_called_with(1)  # type: ignore[attr-defined]

    def test_send_file_bytes(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        stream = Stream(conn)
        mock_open = mock.mock_open(read_data=b"foo\r\nbar\r\n")
        with mock.patch("builtins.open", mock_open):
            conn.sock = mock.MagicMock(
                sendall=mock.Mock(return_value=None),
            )
            conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"foo")  # type: ignore[attr-defined]
            conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
            conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]
            conn._protocol_helper._h2_conn._obj.end_stream = mock.Mock(return_value=None)  # type: ignore[attr-defined]

            body = open("foo", "rb")
            conn.putrequest("GET", "/", stream=stream)
            conn.endheaders(message_body=body, stream=stream)
            conn.send(body, stream=stream)

            conn._protocol_helper._h2_conn._obj.data_to_send.assert_called_with()  # type: ignore[attr-defined]
            conn.sock.sendall.assert_called_with(b"foo")
            conn._protocol_helper._h2_conn._obj.send_data.assert_called_with(  # type: ignore[attr-defined]
                1, b"foo\r\nbar\r\n", end_stream=False
            )
            conn._protocol_helper._h2_conn._obj.end_stream.assert_called_with(1)  # type: ignore[attr-defined]

    def test_send_invalid_type(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        stream = Stream(conn)
        stream.stream_id = 1
        conn.putrequest("GET", "/", stream=stream)
        with pytest.raises(TypeError):
            conn.send(1, stream=stream)

    @pytest.mark.parametrize(
        "conn_cls,scheme,port",
        [
            [HTTPSConnection, b"https", 443],
            [HTTPConnection, b"http", 80],
        ],
    )
    def test_request_GET(
        self, conn_cls: type[HTTPConnection], scheme: bytes, port: int
    ) -> None:
        conn = conn_cls("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        sendall = conn.sock.sendall
        data_to_send = conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(  # type: ignore[attr-defined]
            return_value=b"foo"
        )
        send_headers = conn._protocol_helper._h2_conn._obj.send_headers = mock.Mock(  # type: ignore[attr-defined]
            return_value=None
        )
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(  # type: ignore[attr-defined]
            return_value=1
        )
        close_connection = conn._protocol_helper._h2_conn._obj.close_connection = (  # type: ignore[attr-defined]
            mock.Mock(return_value=None)
        )

        conn.request("GET", "/")
        conn.close()

        data_to_send.assert_called_with()
        sendall.assert_called_with(b"foo")
        send_headers.assert_called_with(
            stream_id=1,
            headers=[
                (b":scheme", scheme),
                (b":method", b"GET"),
                (b":authority", f"example.com:{port}".encode()),
                (b":path", b"/"),
                (b"user-agent", _get_default_user_agent().encode()),
            ],
            end_stream=True,
        )

        close_connection.assert_called_with()

    def test_request_authority_port_zero(self) -> None:
        conn = HTTPSConnection("example.com", port=0, http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"foo")  # type: ignore[attr-defined]
        send_headers = conn._protocol_helper._h2_conn._obj.send_headers = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.close_connection = mock.Mock(return_value=None)  # type: ignore[attr-defined]

        conn.request("GET", "/")
        conn.close()

        send_headers.assert_called_with(
            stream_id=1,
            headers=[
                (b":scheme", b"https"),
                (b":method", b"GET"),
                (b":authority", b"example.com:0"),
                (b":path", b"/"),
                (b"user-agent", _get_default_user_agent().encode()),
            ],
            end_stream=True,
        )

    @pytest.mark.parametrize(
        "window_size, body, chunks",
        [
            pytest.param(INITIAL_WINDOW_SIZE, b"foo", [b"foo"], id="not split"),
            pytest.param(2, b"foo", [b"fo", b"o"], id="split by window"),
            pytest.param(
                INITIAL_WINDOW_SIZE,
                b"x" * (MAX_FRAME_SIZE + 1),
                [b"x" * MAX_FRAME_SIZE, b"x"],
                id="split by frame size",
            ),
        ],
    )
    def test_request_POST(
        self, window_size: int, body: bytes, chunks: list[bytes]
    ) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        sendall = conn.sock.sendall
        data_to_send = conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"foo")  # type: ignore[attr-defined]
        send_headers = conn._protocol_helper._h2_conn._obj.send_headers = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        send_data = conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        local_flow_control_window = conn._protocol_helper._h2_conn._obj.local_flow_control_window = mock.Mock(return_value=window_size)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]
        end_stream = conn._protocol_helper._h2_conn._obj.end_stream = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        close_connection = conn._protocol_helper._h2_conn._obj.close_connection = mock.Mock(  # type: ignore[attr-defined]
            return_value=None
        )

        conn.request("POST", "/", body=body)
        conn.close()

        data_to_send.assert_called_with()
        sendall.assert_called_with(b"foo")
        send_headers.assert_called_with(
            stream_id=1,
            headers=[
                (b":scheme", b"https"),
                (b":method", b"POST"),
                (b":authority", b"example.com:443"),
                (b":path", b"/"),
                (b"user-agent", _get_default_user_agent().encode()),
            ],
            end_stream=False,
        )
        assert send_data.call_args_list == [
            mock.call(1, chunk, end_stream=False) for chunk in chunks
        ]
        local_flow_control_window.assert_called_with(1)
        end_stream.assert_called_with(1)
        close_connection.assert_called_with()

    def test_request_after_goaway(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock()  # type: ignore[attr-defined]
        conn._protocol_helper._goaway_received = True  # type: ignore[attr-defined]

        with pytest.raises(ProtocolError):
            conn.request("POST", "/", body=b"foo")

    def test_request_reset(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock(  # type: ignore[attr-defined]
            side_effect=[
                [h2.events.StreamReset(stream_id=1, error_code=ErrorCodes.CANCEL)],
            ]
        )
        conn._protocol_helper._h2_conn._obj.local_flow_control_window = mock.Mock(return_value=0)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]

        with pytest.raises(StreamError):
            conn.request("POST", "/", body=b"foo")

    def test_receive_stream_after_goaway(self) -> None:
        # Note that current versions of the h2 package stop handling streams
        # after a GOAWAY frame (a ConnectionTerminated event) is received.
        # This test uses a correct sequence of events, assuming this bug is fixed.
        # See https://github.com/python-hyper/h2/issues/1181
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock(  # type: ignore[attr-defined]
            side_effect=[
                [
                    h2.events.ResponseReceived(
                        stream_id=1, headers=[(b":status", b"200")]
                    )
                ],
                [
                    h2.events.DataReceived(
                        stream_id=1, data=b"respon", flow_controlled_length=6
                    )
                ],
                [h2.events.ConnectionTerminated()],
                [
                    h2.events.DataReceived(
                        stream_id=1, data=b"se", flow_controlled_length=2
                    )
                ],
                [h2.events.StreamEnded(stream_id=1)],
            ]
        )
        conn._protocol_helper._h2_conn._obj.local_flow_control_window = mock.Mock(return_value=0)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]

        conn.request("POST", "/", body=b"foo")
        resp = conn.getresponse()
        assert resp.status == 200
        assert resp.data == b"response"

    def test_receive_goaway_protocol_error(self) -> None:
        # Note that current versions of the h2 package stop handling streams
        # after a GOAWAY frame (a ConnectionTerminated event) is received.
        # This test models the incorrect behavior, which causes a ProtocolError
        # exception to be raised immediately after the GOAWAY frame is hanlded.
        # See https://github.com/python-hyper/h2/issues/1181
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock(  # type: ignore[attr-defined]
            side_effect=[
                [
                    h2.events.ResponseReceived(
                        stream_id=1, headers=[(b":status", b"200")]
                    )
                ],
                [
                    h2.events.ResponseReceived(
                        stream_id=3, headers=[(b":status", b"204")]
                    )
                ],
                [
                    h2.events.ResponseReceived(
                        stream_id=5, headers=[(b":status", b"200")]
                    )
                ],
                [
                    h2.events.DataReceived(
                        stream_id=1, data=b"foo", flow_controlled_length=3
                    )
                ],
                [
                    h2.events.DataReceived(
                        stream_id=5, data=b"respon", flow_controlled_length=6
                    )
                ],
                [
                    h2.events.DataReceived(
                        stream_id=5, data=b"se", flow_controlled_length=2
                    )
                ],
                [h2.events.StreamEnded(stream_id=5)],
                [h2.events.ConnectionTerminated()],
                h2.exceptions.ProtocolError(),
            ]
        )
        conn._protocol_helper._h2_conn._obj.local_flow_control_window = mock.Mock(return_value=0)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(side_effect=[1, 3, 5])  # type: ignore[attr-defined]

        stream1 = conn.request("GET", "/first")
        stream2 = conn.request("GET", "/second")
        stream3 = conn.request("GET", "/third")

        # this stream should raise when it reaches the protocol error
        with pytest.raises(ProtocolError):
            stream1.getresponse()

        # the second stream is also incomplete, so it should raise too
        with pytest.raises(ProtocolError):
            stream2.getresponse()

        # the third stream ended before the error, so it should be okay
        resp = stream3.getresponse()
        assert resp.status == 200
        assert resp.data == b"response"

    def test_request_socket_close(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            fileno=mock.Mock(return_value=123),
            recv=mock.Mock(return_value=b""),
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock(  # type: ignore[attr-defined]
            side_effect=[
                [h2.events.StreamReset(stream_id=1, error_code=ErrorCodes.CANCEL)]
            ]
        )
        conn._protocol_helper._h2_conn._obj.local_flow_control_window = mock.Mock(return_value=0)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]

        with pytest.raises(ProtocolError, match="The connection was closed"):
            conn.request("POST", "/", body=b"foo")

    def test_close(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(side_effect=Exception("foo")),
        )
        stream = Stream(conn)
        stream.stream_id = 1
        sendall = conn.sock.sendall
        data_to_send = conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"foo")  # type: ignore[attr-defined]
        close_connection = conn._protocol_helper._h2_conn._obj.close_connection = mock.Mock(  # type: ignore[attr-defined]
            return_value=None
        )

        try:
            conn.close()
        except Exception:
            assert False, "Exception was raised"

        close_connection.assert_called_with()
        data_to_send.assert_called_with()
        sendall.assert_called_with(b"foo")

    def test_close_stream(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(side_effect=Exception("foo")),
        )
        stream = Stream(conn)
        stream.stream_id = 1
        conn._protocol_helper._stream_data[stream] = mock.Mock(response_eof=True)  # type: ignore[attr-defined]
        conn._protocol_helper._stream_data[1] = conn._protocol_helper._stream_data[stream]  # type: ignore[attr-defined]
        sendall = conn.sock.sendall
        data_to_send = conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"foo")  # type: ignore[attr-defined]
        reset_stream = conn._protocol_helper._h2_conn._obj.reset_stream = mock.Mock(  # type: ignore[attr-defined]
            return_value=None
        )
        conn.close_stream(stream=stream)

        reset_stream.assert_called_once_with(1, error_code=ErrorCodes.NO_ERROR)
        data_to_send.assert_called_with()
        sendall.assert_called_with(b"foo")
        assert stream not in conn._protocol_helper._stream_data  # type: ignore[attr-defined]
        assert 1 not in conn._protocol_helper._stream_data  # type: ignore[attr-defined]

    def test_close_stream_cancel(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(side_effect=Exception("foo")),
        )
        stream = Stream(conn)
        stream.stream_id = 1
        conn._protocol_helper._stream_data[stream] = mock.Mock(response_eof=False)  # type: ignore[attr-defined]
        conn._protocol_helper._stream_data[1] = conn._protocol_helper._stream_data[stream]  # type: ignore[attr-defined]
        sendall = conn.sock.sendall
        data_to_send = conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"foo")  # type: ignore[attr-defined]
        reset_stream = conn._protocol_helper._h2_conn._obj.reset_stream = mock.Mock(  # type: ignore[attr-defined]
            return_value=None
        )
        conn.close_stream(stream=stream)

        reset_stream.assert_called_once_with(1, error_code=ErrorCodes.CANCEL)
        data_to_send.assert_called_with()
        sendall.assert_called_with(b"foo")
        assert stream not in conn._protocol_helper._stream_data  # type: ignore[attr-defined]
        assert 1 not in conn._protocol_helper._stream_data  # type: ignore[attr-defined]

    def test_close_stream_StreamError(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)

        with pytest.raises(StreamError):
            conn.close_stream()

        stream = Stream(conn)
        with pytest.raises(StreamError):
            conn.close_stream(stream=stream)

    def test_request_ignore_chunked(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        sendall = conn.sock.sendall
        data_to_send = conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"foo")  # type: ignore[attr-defined]
        send_headers = conn._protocol_helper._h2_conn._obj.send_headers = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]
        close_connection = conn._protocol_helper._h2_conn._obj.close_connection = mock.Mock(  # type: ignore[attr-defined]
            return_value=None
        )

        conn.request("GET", "/", headers={"Transfer-Encoding": "chunked"}, chunked=True)
        conn.close()

        data_to_send.assert_called_with()
        sendall.assert_called_with(b"foo")
        send_headers.assert_called_with(
            stream_id=1,
            headers=[
                (b":scheme", b"https"),
                (b":method", b"GET"),
                (b":authority", b"example.com:443"),
                (b":path", b"/"),
                (b"user-agent", _get_default_user_agent().encode()),
            ],
            end_stream=True,
        )

        close_connection.assert_called_with()

    def test_getresponse_reset(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock(  # type: ignore[attr-defined]
            side_effect=[[h2.events.StreamReset(stream_id=1)]]
        )
        stream = Stream(conn)
        stream.stream_id = 1
        conn._protocol_helper._stream_data[stream] = HTTP2StreamData()  # type: ignore[attr-defined]
        conn._protocol_helper._stream_data[1] = conn._protocol_helper._stream_data[  # type: ignore[attr-defined]
            stream
        ]
        with pytest.raises(StreamError):
            conn.getresponse(stream=stream)

    def test_getresponse_read_stream_reset(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.increment_flow_control_window = mock.Mock()  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock(  # type: ignore[attr-defined]
            side_effect=[
                [
                    h2.events.ResponseReceived(
                        stream_id=1, headers=[(b":status", b"200")]
                    ),
                    h2.events.DataReceived(
                        stream_id=1,
                        data=b"foo",
                        flow_controlled_length=3,
                    ),
                ],
                [h2.events.StreamReset(stream_id=1)],
            ],
        )
        stream = Stream(conn)
        stream.stream_id = 1
        conn._protocol_helper._stream_data[stream] = HTTP2StreamData(  # type: ignore[attr-defined]
            preload_content=False,
        )
        conn._protocol_helper._stream_data[1] = conn._protocol_helper._stream_data[  # type: ignore[attr-defined]
            stream
        ]
        resp = conn.getresponse(stream=stream)
        with pytest.raises(StreamError):
            resp.data

    def _create_test_response_stream(
        self,
        status: int,
        headers: list[tuple[bytes, bytes]],
        *chunks: bytes | tuple[bytes, int],  # tuples are for padded frames
        **response_opts: typing.Any,
    ) -> tuple[HTTPConnection, Stream]:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        events: list[list[h2.events.Event]] = [
            [
                h2.events.ResponseReceived(
                    stream_id=1, headers=[(b":status", str(status).encode())] + headers
                ),
            ],
        ]
        if len(chunks) > 0:
            if isinstance(chunks[0], tuple):
                data = chunks[0][0]
                pad = chunks[0][1]
            else:
                data = chunks[0]
                pad = 0
            events[0].append(
                h2.events.DataReceived(
                    stream_id=1,
                    data=data,
                    flow_controlled_length=len(data) + pad,
                ),
            )
        for chunk in chunks[1:]:
            if isinstance(chunk, tuple):
                data = chunk[0]
                pad = chunk[1]
            else:
                data = chunk
                pad = 0
            events.append(
                [
                    h2.events.DataReceived(
                        stream_id=1,
                        data=data,
                        flow_controlled_length=len(data) + pad,
                    ),
                ],
            )
        events[-1].append(h2.events.StreamEnded(stream_id=1))
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock(  # type: ignore[attr-defined]
            side_effect=events,
        )
        conn._protocol_helper._h2_conn._obj.increment_flow_control_window = mock.Mock()  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.data_to_send = mock.Mock(return_value=b"flow")  # type: ignore[attr-defined]
        conn._protocol_helper.close_stream = mock.Mock()  # type: ignore[method-assign]
        stream = Stream(conn)
        stream.stream_id = 1
        conn._protocol_helper._stream_data[stream] = HTTP2StreamData(**response_opts)  # type: ignore[attr-defined]
        conn._protocol_helper._stream_data[1] = conn._protocol_helper._stream_data[  # type: ignore[attr-defined]
            stream
        ]
        return conn, stream

    def test_flow_control(self) -> None:
        conn, stream = self._create_test_response_stream(200, [], (b"fo", 5), b"o")
        inc_window = conn._protocol_helper._h2_conn._obj.increment_flow_control_window  # type: ignore[attr-defined]
        data_to_send = conn._protocol_helper._h2_conn._obj.data_to_send  # type: ignore[attr-defined]

        resp = conn.getresponse(stream=stream)
        assert resp.status == 200
        assert resp.data == b"foo"
        inc_window.call_args_list == [
            mock.call(2, None),  # data frame returned to connection
            mock.call(5, 1),  # padding returned to stream
            mock.call(2, 1),  # data returned to stream
            mock.call(1, None),  # data frame returned to connection
            mock.call(1, 1),  # data returned to stream
        ]
        data_to_send.assert_called_with()
        conn.sock.sendall.assert_called_with(b"flow")  # type: ignore[union-attr]

    def test_response_preload(self) -> None:
        conn, stream = self._create_test_response_stream(
            200, [], b"first,", b"second,", b"third"
        )
        resp = conn.getresponse(stream=stream)
        assert resp.status == 200
        assert resp._body == b"first,second,third"
        assert resp.data == b"first,second,third"
        conn._protocol_helper.close_stream.assert_called_once_with(stream)  # type: ignore[attr-defined]

    def test_response_read_on_demand(self) -> None:
        conn, stream = self._create_test_response_stream(
            200, [], b"first,", b"second,", b"third", preload_content=False
        )
        resp = conn.getresponse(stream=stream)
        assert resp._body is None
        assert resp.status == 200
        assert resp.data == b"first,second,third"
        assert resp._body == b"first,second,third"
        conn._protocol_helper.close_stream.assert_called_once_with(stream)  # type: ignore[attr-defined]

    def test_response_read_in_chunks(self) -> None:
        conn, stream = self._create_test_response_stream(
            200, [], (b"first,", 2), b"second,", (b"third", 4), preload_content=False
        )
        resp = conn.getresponse(stream=stream)
        assert resp.status == 200
        data = resp.read(3) + resp.read(12)
        assert not resp.isclosed()
        assert not resp.closed
        conn._protocol_helper.close_stream.assert_not_called()  # type: ignore[attr-defined]
        data += resp.read()
        assert data == b"first,second,third"
        conn._protocol_helper.close_stream.assert_called_once_with(stream)  # type: ignore[attr-defined]
        inc_window = conn._protocol_helper._h2_conn._obj.increment_flow_control_window  # type: ignore[attr-defined]
        assert inc_window.call_args_list == [
            mock.call(8, None),  # first data frame released to connection
            mock.call(2, 1),  # padding released to stream
            mock.call(3, 1),  # read(3) released to stream
            mock.call(3, 1),  # first 3 bytes of read(12) released to stream
            mock.call(7, None),  # second data frame released to connection
            mock.call(7, 1),  # second data frame released to stream
            mock.call(9, None),  # third data frame released to connection
            mock.call(4, 1),  # padding released to stream
            mock.call(2, 1),  # last 2 bytes of read(12) released to stream
            mock.call(3, 1),  # final read released to stream
        ]

    def test_response_enforce_content_length(self) -> None:
        conn, stream = self._create_test_response_stream(
            200,
            [(b"content-length", b"4")],
            b"foo",
            preload_content=False,
            enforce_content_length=True,
        )
        resp = conn.getresponse(stream=stream)
        with pytest.raises(
            ProtocolError, match="IncompleteRead.*3 bytes read, 1 more expected"
        ):
            resp.read(4)

    def test_response_after_reset(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        conn.sock = mock.MagicMock(
            sendall=mock.Mock(return_value=None),
        )
        conn._protocol_helper._h2_conn._obj.send_data = mock.Mock(return_value=None)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.receive_data = mock.Mock(  # type: ignore[attr-defined]
            side_effect=[
                [h2.events.StreamReset(stream_id=1, error_code=ErrorCodes.NO_ERROR)],
                [
                    h2.events.ResponseReceived(
                        stream_id=1, headers=[(b":status", b"413")]
                    ),
                    h2.events.DataReceived(
                        stream_id=1, data=b"too large", flow_controlled_length=9
                    ),
                    h2.events.StreamEnded(stream_id=1),
                ],
            ]
        )
        conn._protocol_helper._h2_conn._obj.local_flow_control_window = mock.Mock(return_value=0)  # type: ignore[attr-defined]
        conn._protocol_helper._h2_conn._obj.get_next_available_stream_id = mock.Mock(return_value=1)  # type: ignore[attr-defined]

        stream = conn.request("POST", "/", body=b"foo")
        resp = stream.getresponse()

        assert resp.status == 413
        assert resp.data == b"too large"
        conn._protocol_helper._h2_conn._obj.send_data.assert_not_called()  # type: ignore[attr-defined]

    # With a 1 byte window, the upload needs window updates that are
    # read by the GET thread.
    @pytest.mark.parametrize("initial_window_size", [65535, 1])
    def test_concurrent_post_while_response_is_pending(
        self, h2_pair: _H2Pair, initial_window_size: int
    ) -> None:
        conn, server, _, executor = h2_pair
        server.update_settings(
            {h2.settings.SettingCodes.INITIAL_WINDOW_SIZE: initial_window_size}
        )
        get_stream = conn.request("GET", "/")
        h2_pair.serve_until(h2.events.RequestReceived)
        get_response = executor.submit(conn.getresponse, stream=get_stream)
        # The ACK shows that the GET thread is reading the socket.
        h2_pair.serve_until(h2.events.SettingsAcknowledged)

        post_request = executor.submit(conn.request, "POST", "/", body=b"body")
        events = h2_pair.serve_until(h2.events.StreamEnded)
        body = b"".join(
            event.data for event in events if isinstance(event, h2.events.DataReceived)
        )
        assert body == b"body"
        assert not get_response.done()

        post_response = executor.submit(
            conn.getresponse, stream=post_request.result(timeout=LONG_TIMEOUT)
        )
        server.send_headers(3, [(b":status", b"201")], end_stream=True)
        h2_pair.flush()
        assert post_response.result(timeout=LONG_TIMEOUT).status == 201
        assert not get_response.done()

        server.send_headers(1, [(b":status", b"200")], end_stream=True)
        h2_pair.flush()
        assert get_response.result(timeout=LONG_TIMEOUT).status == 200

    def test_concurrent_responses_received_in_one_read(self, h2_pair: _H2Pair) -> None:
        conn, server, _, executor = h2_pair
        first_stream = conn.request("GET", "/")
        h2_pair.serve_until(h2.events.RequestReceived)
        second_stream = conn.request("GET", "/")
        h2_pair.serve_until(h2.events.RequestReceived)

        first_response = executor.submit(conn.getresponse, stream=first_stream)
        h2_pair.serve_until(h2.events.SettingsAcknowledged)

        condition = conn._protocol_helper._receive_condition  # type: ignore[attr-defined]
        wait = condition.wait
        waiting = threading.Event()

        # The responses must arrive while the second thread is waiting.
        def signal_and_wait() -> None:
            waiting.set()
            wait()

        condition.wait = signal_and_wait
        second_response = executor.submit(conn.getresponse, stream=second_stream)
        assert waiting.wait(timeout=LONG_TIMEOUT)

        server.send_headers(1, [(b":status", b"200")], end_stream=True)
        server.send_headers(3, [(b":status", b"201")], end_stream=True)
        h2_pair.flush()

        assert first_response.result(timeout=LONG_TIMEOUT).status == 200
        assert second_response.result(timeout=LONG_TIMEOUT).status == 201
