from __future__ import annotations

import datetime
import socket
import typing
from http.client import HTTPMessage, ResponseNotReady
from io import BytesIO
from unittest import mock

import pytest

from urllib3.connection import (  # type: ignore[attr-defined]
    RECENT_DATE,
    CertificateError,
    HTTPConnection,
    HTTPSConnection,
    Stream,
    _match_hostname,
    _normalize_header_value,
    _normalize_header_values,
    _url_from_connection,
    _wrap_proxy_error,
)
from urllib3.exceptions import HTTPError, ProxyError, SSLError, StreamError
from urllib3.util import ssl_
from urllib3.util.request import SKIP_HEADER
from urllib3.util.ssl_match_hostname import (
    CertificateError as ImplementationCertificateError,
)
from urllib3.util.ssl_match_hostname import _dnsname_match, match_hostname

if typing.TYPE_CHECKING:
    from urllib3.util.ssl_ import _TYPE_PEER_CERT_RET_DICT


class TestConnection:
    """
    Tests in this suite should not make any network requests or connections.
    """

    def test_match_hostname_no_cert(self) -> None:
        cert = None
        asserted_hostname = "foo"
        with pytest.raises(ValueError):
            _match_hostname(cert, asserted_hostname)

    def test_match_hostname_empty_cert(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {}
        asserted_hostname = "foo"
        with pytest.raises(ValueError):
            _match_hostname(cert, asserted_hostname)

    def test_match_hostname_match(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {"subjectAltName": (("DNS", "foo"),)}
        asserted_hostname = "foo"
        _match_hostname(cert, asserted_hostname)

    def test_match_hostname_mismatch(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {"subjectAltName": (("DNS", "foo"),)}
        asserted_hostname = "bar"
        try:
            with mock.patch("urllib3.connection.log.warning") as mock_log:
                _match_hostname(cert, asserted_hostname)
        except CertificateError as e:
            assert "hostname 'bar' doesn't match 'foo'" in str(e)
            mock_log.assert_called_once_with(
                "Certificate did not match expected hostname: %s. Certificate: %s",
                "bar",
                {"subjectAltName": (("DNS", "foo"),)},
            )
            assert e._peer_cert == cert  # type: ignore[attr-defined]

    def test_match_hostname_no_dns(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {"subjectAltName": (("DNS", ""),)}
        asserted_hostname = "bar"
        try:
            with mock.patch("urllib3.connection.log.warning") as mock_log:
                _match_hostname(cert, asserted_hostname)
        except CertificateError as e:
            assert "hostname 'bar' doesn't match ''" in str(e)
            mock_log.assert_called_once_with(
                "Certificate did not match expected hostname: %s. Certificate: %s",
                "bar",
                {"subjectAltName": (("DNS", ""),)},
            )
            assert e._peer_cert == cert  # type: ignore[attr-defined]

    def test_match_hostname_startwith_wildcard(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {"subjectAltName": (("DNS", "*"),)}
        asserted_hostname = "foo"
        _match_hostname(cert, asserted_hostname)

    def test_match_hostname_dnsname(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {
            "subjectAltName": (("DNS", "xn--p1b6ci4b4b3a*.xn--11b5bs8d"),)
        }
        asserted_hostname = "xn--p1b6ci4b4b3a*.xn--11b5bs8d"
        _match_hostname(cert, asserted_hostname)

    def test_match_hostname_include_wildcard(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {"subjectAltName": (("DNS", "foo*"),)}
        asserted_hostname = "foobar"
        _match_hostname(cert, asserted_hostname)

    def test_match_hostname_more_than_one_dnsname_error(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {
            "subjectAltName": (("DNS", "foo*"), ("DNS", "fo*"))
        }
        asserted_hostname = "bar"
        with pytest.raises(CertificateError, match="doesn't match either of"):
            _match_hostname(cert, asserted_hostname)

    def test_dnsname_match_include_more_than_one_wildcard_error(self) -> None:
        with pytest.raises(CertificateError, match="too many wildcards in certificate"):
            _dnsname_match("foo**", "foobar")

    def test_match_hostname_ignore_common_name(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {"subject": ((("commonName", "foo"),),)}
        asserted_hostname = "foo"
        with pytest.raises(
            ImplementationCertificateError,
            match="no appropriate subjectAltName fields were found",
        ):
            match_hostname(cert, asserted_hostname)

    def test_match_hostname_check_common_name(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {"subject": ((("commonName", "foo"),),)}
        asserted_hostname = "foo"
        match_hostname(cert, asserted_hostname, True)

    def test_match_hostname_ip_address(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {
            "subjectAltName": (("IP Address", "1.1.1.1"),)
        }
        asserted_hostname = "1.1.1.2"
        try:
            with mock.patch("urllib3.connection.log.warning") as mock_log:
                _match_hostname(cert, asserted_hostname)
        except CertificateError as e:
            assert "hostname '1.1.1.2' doesn't match '1.1.1.1'" in str(e)
            mock_log.assert_called_once_with(
                "Certificate did not match expected hostname: %s. Certificate: %s",
                "1.1.1.2",
                {"subjectAltName": (("IP Address", "1.1.1.1"),)},
            )
            assert e._peer_cert == cert  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        ["asserted_hostname", "san_ip"],
        [
            ("1:2::3:4", "1:2:0:0:0:0:3:4"),
            ("1:2:0:0::3:4", "1:2:0:0:0:0:3:4"),
            ("::0.1.0.2", "0:0:0:0:0:0:1:2"),
            ("::1%42", "0:0:0:0:0:0:0:1"),
            ("::2%iface", "0:0:0:0:0:0:0:2"),
        ],
    )
    def test_match_hostname_ip_address_ipv6(
        self, asserted_hostname: str, san_ip: str
    ) -> None:
        """Check that hostname matches follow RFC 9110 rules for IPv6."""
        cert: _TYPE_PEER_CERT_RET_DICT = {"subjectAltName": (("IP Address", san_ip),)}
        match_hostname(cert, asserted_hostname)

    def test_match_hostname_ip_address_ipv6_doesnt_match(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {
            "subjectAltName": (("IP Address", "1:2::2:1"),)
        }
        asserted_hostname = "1:2::2:2"
        try:
            with mock.patch("urllib3.connection.log.warning") as mock_log:
                _match_hostname(cert, asserted_hostname)
        except CertificateError as e:
            assert "hostname '1:2::2:2' doesn't match '1:2::2:1'" in str(e)
            mock_log.assert_called_once_with(
                "Certificate did not match expected hostname: %s. Certificate: %s",
                "1:2::2:2",
                {"subjectAltName": (("IP Address", "1:2::2:1"),)},
            )
            assert e._peer_cert == cert  # type: ignore[attr-defined]

    def test_match_hostname_dns_with_brackets_doesnt_match(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {
            "subjectAltName": (
                ("DNS", "localhost"),
                ("IP Address", "localhost"),
            )
        }
        asserted_hostname = "[localhost]"
        with pytest.raises(CertificateError) as e:
            _match_hostname(cert, asserted_hostname)
        assert (
            "hostname '[localhost]' doesn't match either of 'localhost', 'localhost'"
            in str(e.value)
        )

    def test_match_hostname_ip_address_ipv6_brackets(self) -> None:
        cert: _TYPE_PEER_CERT_RET_DICT = {
            "subjectAltName": (("IP Address", "1:2::2:1"),)
        }
        asserted_hostname = "[1:2::2:1]"
        # Assert no error is raised
        _match_hostname(cert, asserted_hostname)

    def test_recent_date(self) -> None:
        # This test is to make sure that the RECENT_DATE value
        # doesn't get too far behind what the current date is.
        # When this test fails update urllib3.connection.RECENT_DATE
        # according to the rules defined in that file.
        two_years = datetime.timedelta(days=365 * 2)
        assert RECENT_DATE > (datetime.datetime.today() - two_years).date()

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("ordinary\tvalue", "ordinary\tvalue"),
            ("before \t\r\n\t  after", "before after"),
            ("one\r\n two\t\r\n\tthree", "one two three"),
            ("one\r\n \r\n\tthree", "one  three"),
            # A bare CR or LF is not an obs-fold; each one is replaced with SP.
            ("one\n two", "one  two"),
            ("one\r two", "one  two"),
            ("value\ninjected", "value injected"),
            ("value\rinjected", "value injected"),
            ("one\r\n\ttwo\n three", "one two  three"),
            # NUL is replaced with SP as well.
            ("value\x00injected", "value injected"),
            # Leading and trailing SP and HTAB are trimmed.
            (" \tvalue\t ", "value"),
            ("value \r\n ", "value"),
            ("value\x00", "value"),
            (" \t", ""),
        ],
    )
    def test_normalize_header_value(self, value: str, expected: str) -> None:
        assert _normalize_header_value(value) == expected

    def test_normalize_header_values_preserves_message(self) -> None:
        message = HTTPMessage()
        message["X-First"] = "one"
        message["Set-Cookie"] = "a=1 \r\n two"
        message["X-Second"] = "three"
        message["Set-Cookie"] = "b=2"
        message.set_payload("payload")
        defects = message.defects
        policy = message.policy

        header_items = _normalize_header_values(message)

        expected = [
            ("X-First", "one"),
            ("Set-Cookie", "a=1 two"),
            ("X-Second", "three"),
            ("Set-Cookie", "b=2"),
        ]
        assert header_items == expected
        assert message.items() == expected
        assert message.get_all("Set-Cookie") == ["a=1 two", "b=2"]
        assert message.get_payload() == "payload"
        assert message.defects is defects
        assert message.policy is policy

    def test_HTTPSConnection_default_socket_options(self) -> None:
        conn = HTTPSConnection("not.a.real.host", port=443)
        assert conn.socket_options == [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]

    @pytest.mark.parametrize(
        "proxy_scheme, err_part",
        [
            ("http", "Unable to connect to proxy"),
            (
                "https",
                "Unable to connect to proxy. Your proxy appears to only use HTTP and not HTTPS",
            ),
        ],
    )
    def test_wrap_proxy_error(self, proxy_scheme: str, err_part: str) -> None:
        new_err = _wrap_proxy_error(HTTPError("unknown protocol"), proxy_scheme)
        assert isinstance(new_err, ProxyError) is True
        assert err_part in new_err.args[0]

    def test_url_from_pool(self) -> None:
        conn = HTTPConnection("google.com", port=80)

        path = "path?query=foo"
        assert f"http://google.com:80/{path}" == _url_from_connection(conn, path)

    def test_getresponse_requires_reponseoptions(self) -> None:
        conn = HTTPConnection("google.com", port=80)

        # Should error if a request has not been sent
        with pytest.raises(ResponseNotReady):
            conn.getresponse()

    def test_https_http2_only_requires_alpn(self) -> None:
        conn = HTTPSConnection("example.com", http1=False, http2=True)
        tls_socket = mock.Mock()
        tls_socket.selected_alpn_protocol.return_value = None

        with (
            mock.patch.object(conn, "_new_conn"),
            mock.patch(
                "urllib3.connection._ssl_wrap_socket_and_match_hostname",
                return_value=(tls_socket, True),
            ),
            pytest.raises(SSLError, match="TLS server selected no protocol via ALPN"),
        ):
            conn.connect()

        assert conn.sock is None
        tls_socket.close.assert_called_once_with()
        tls_socket.sendall.assert_not_called()

    def test_https_connect_again_selects_http1_after_http2(self) -> None:
        conn = HTTPSConnection("example.com", http1=True, http2=True)
        h2_socket = mock.Mock()
        h2_socket.selected_alpn_protocol.return_value = "h2"
        http1_socket = mock.Mock()
        http1_socket.selected_alpn_protocol.return_value = "http/1.1"

        with (
            mock.patch.object(conn, "_new_conn"),
            mock.patch(
                "urllib3.connection._ssl_wrap_socket_and_match_hostname",
                side_effect=[(h2_socket, True), (http1_socket, True)],
            ),
        ):
            conn.connect()
            conn.connect()

        assert h2_socket.sendall.call_args.args[0].startswith(b"PRI * HTTP/2.0\r\n")
        http1_socket.sendall.assert_not_called()
        conn.request("GET", "/")
        assert http1_socket.sendall.call_args.args[0].startswith(b"GET / HTTP/1.1\r\n")

    def test_assert_fingerprint_closes_socket(self) -> None:
        context = mock.create_autospec(ssl_.SSLContext)
        context.wrap_socket.return_value.getpeercert.return_value = b"fake cert"
        conn = HTTPSConnection(
            "google.com",
            port=443,
            assert_fingerprint="AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA:AA",
            ssl_context=context,
        )
        with mock.patch.object(conn, "_new_conn"):
            with pytest.raises(SSLError):
                conn.connect()

        context.wrap_socket.return_value.close.assert_called_once_with()

    def test_assert_hostname_closes_socket(self) -> None:
        context = mock.create_autospec(ssl_.SSLContext)
        context.wrap_socket.return_value.getpeercert.return_value = {
            "subjectAltName": (("DNS", "google.com"),)
        }
        conn = HTTPSConnection(
            "google.com", port=443, assert_hostname="example.com", ssl_context=context
        )
        with mock.patch.object(conn, "_new_conn"):
            with pytest.raises(ImplementationCertificateError):
                conn.connect()

        context.wrap_socket.return_value.close.assert_called_once_with()

    @pytest.mark.parametrize(
        "accept_encoding",
        [
            "Accept-Encoding",
            "accept-encoding",
            b"Accept-Encoding",
            b"accept-encoding",
            None,
        ],
    )
    @pytest.mark.parametrize("host", ["Host", "host", b"Host", b"host", None])
    @pytest.mark.parametrize(
        "user_agent", ["User-Agent", "user-agent", b"User-Agent", b"user-agent", None]
    )
    @pytest.mark.parametrize("chunked", [True, False])
    def test_skip_header(
        self,
        accept_encoding: str | None,
        host: str | None,
        user_agent: str | None,
        chunked: bool,
    ) -> None:
        headers = {}
        if accept_encoding is not None:
            headers[accept_encoding] = SKIP_HEADER
        if host is not None:
            headers[host] = SKIP_HEADER
        if user_agent is not None:
            headers[user_agent] = SKIP_HEADER

        with (
            mock.patch("urllib3.util.connection.create_connection"),
            mock.patch(
                "urllib3.connection._HTTPConnection.putheader"
            ) as http_client_putheader,
        ):
            conn = HTTPConnection("")
            conn.request("GET", "/headers", headers=headers, chunked=chunked)

        request_headers = {}
        for call in http_client_putheader.call_args_list:
            header, value = call.args
            request_headers[header] = value

        if accept_encoding is None:
            assert "Accept-Encoding" in request_headers
        else:
            assert accept_encoding not in request_headers
        if host is None:
            assert "Host" in request_headers
        else:
            assert host not in request_headers
        if user_agent is None:
            assert "User-Agent" in request_headers
        else:
            assert user_agent not in request_headers

    def test_putheader_multiple_values(self) -> None:
        with mock.patch(
            "urllib3.connection._HTTPConnection.putheader"
        ) as http_client_putheader:
            conn = HTTPConnection("")
            conn.putheader("X-Test", "a", "b")

        http_client_putheader.assert_called_once_with("X-Test", "a", "b")

    @pytest.mark.parametrize(
        "body,content_length",
        [
            (b"hello", "3"),
            (b"hello", "10"),
            ("hello", "3"),
            (None, "5"),
            (b"hello", "abc"),
        ],
    )
    def test_request_rejects_mismatched_content_length(
        self, body: object, content_length: str
    ) -> None:
        # A Content-Length that disagrees with a body whose length is known
        # up front must be rejected before anything is sent: emitting it
        # would split the message at the wrong boundary and leave stray
        # bytes to corrupt the next response on a reused connection.
        with (
            mock.patch("urllib3.util.connection.create_connection"),
            mock.patch("urllib3.connection._HTTPConnection.putheader"),
        ):
            conn = HTTPConnection("")
            with pytest.raises(ValueError, match="Content-Length"):
                conn.request(
                    "POST",
                    "/submit",
                    body=body,  # type: ignore[arg-type]
                    headers={"Content-Length": content_length},
                )

    @pytest.mark.parametrize(
        "body,content_length",
        [
            (b"hello", "5"),
            ("hello", "5"),
            # Length not known up front: the caller's value is respected.
            ([b"he", b"llo"], "3"),
        ],
    )
    def test_request_accepts_matching_or_unknown_content_length(
        self, body: object, content_length: str
    ) -> None:
        with (
            mock.patch("urllib3.util.connection.create_connection"),
            mock.patch("urllib3.connection._HTTPConnection.putheader"),
        ):
            conn = HTTPConnection("")
            conn.request(
                "POST",
                "/submit",
                body=body,  # type: ignore[arg-type]
                headers={"Content-Length": content_length},
            )

    @pytest.mark.parametrize(
        "headers,chunked",
        [
            # RFC 9112 section 6.3: when Transfer-Encoding is present,
            # Content-Length is ignored, so a mismatch is not an error.
            ({"Content-Length": "3", "Transfer-Encoding": "chunked"}, False),
            ({"Content-Length": "3"}, True),
        ],
    )
    def test_request_does_not_check_content_length_with_chunked_framing(
        self, headers: dict[str, str], chunked: bool
    ) -> None:
        with (
            mock.patch("urllib3.util.connection.create_connection"),
            mock.patch("urllib3.connection._HTTPConnection.putheader") as putheader,
        ):
            conn = HTTPConnection("")
            conn.request(
                "POST", "/submit", body=b"hello", headers=headers, chunked=chunked
            )

        # The caller's framing headers are still sent as given.
        sent = [call.args for call in putheader.call_args_list]
        for header, value in headers.items():
            assert (header, value) in sent

    def test_stream(self) -> None:
        with (
            mock.patch("urllib3.util.connection.create_connection"),
            mock.patch("urllib3.connection._HTTPConnection.putheader"),
            mock.patch(
                "urllib3.connection._HTTPConnection.getresponse",
            ) as getresponse,
        ):
            getresponse().status = 202
            getresponse().msg = {"some-header": "some-value"}

            conn = HTTPConnection("")
            with conn.request("GET", "/foo") as stream:
                resp = stream.getresponse()
            conn.close()

            assert resp.status == 202
            assert resp.headers["some-header"] == "some-value"

    def test_413_response_after_broken_pipe_on_reused_connection(self) -> None:
        sock = mock.Mock()
        sock.makefile.side_effect = [
            BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n"),
            BytesIO(b"HTTP/1.1 413 Too Large\r\nContent-Length: 9\r\n\r\nToo large"),
        ]

        def sendall(data: bytes) -> None:
            if data == b"upload":
                raise BrokenPipeError()

        sock.sendall.side_effect = sendall
        with mock.patch(
            "urllib3.util.connection.create_connection", return_value=sock
        ) as connect:
            conn = HTTPConnection("example.test")
            conn.request("GET", "/")
            assert conn._last_stream is None
            assert conn.getresponse().status == 200

            with pytest.raises(BrokenPipeError):
                conn.request("POST", "/", body=b"upload")
            response = conn.getresponse()
            assert conn._last_stream is None
            conn.close()

        connect.assert_called_once()
        sock.sendall.assert_called_with(b"upload")
        assert response.status == 413
        assert response.data == b"Too large"

    def test_invalid_stream(self) -> None:
        with (
            mock.patch("urllib3.util.connection.create_connection"),
            mock.patch("urllib3.connection._HTTPConnection.putheader"),
            mock.patch(
                "urllib3.connection._HTTPConnection.getresponse",
            ) as getresponse,
        ):
            getresponse().status = 202
            getresponse().msg = {"some-header": "some-value"}

            conn = HTTPConnection("")
            with conn.request("GET", "/foo"):
                bad_stream = Stream(conn)
                bad_stream.stream_id = 9999
                with pytest.raises(StreamError):
                    conn.getresponse(stream=bad_stream)
            conn.close()

    def test_stream_getresponse_without_request(self) -> None:
        with (
            mock.patch("urllib3.util.connection.create_connection"),
            mock.patch("urllib3.connection._HTTPConnection.putheader"),
        ):
            conn = HTTPConnection("")
            stream = conn.request("GET", "/foo")
            stream.stream_id = None
            with pytest.raises(ValueError):
                stream.getresponse()
