from __future__ import annotations

import datetime
import socket
import ssl
import typing
from http.client import HTTPMessage, ResponseNotReady
from unittest import mock

import pytest

from urllib3.connection import (  # type: ignore[attr-defined]
    RECENT_DATE,
    CertificateError,
    HTTPConnection,
    HTTPSConnection,
    _match_hostname,
    _normalize_header_value,
    _normalize_header_values,
    _url_from_connection,
    _wrap_proxy_error,
)
from urllib3.exceptions import HTTPError, ProxyError, SSLError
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

    def test_user_context_check_hostname_false_skips_hostname_matching(self) -> None:
        context = mock.create_autospec(ssl_.SSLContext)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
        context.wrap_socket.return_value.getpeercert.return_value = {
            "subjectAltName": (("DNS", "example.com"),)
        }
        conn = HTTPSConnection("google.com", port=443, ssl_context=context)
        with mock.patch.object(conn, "_new_conn"):
            conn.connect()

        context.wrap_socket.return_value.getpeercert.assert_not_called()
        assert conn.is_verified is True
        assert context.check_hostname is False

    def test_user_context_check_hostname_false_with_matching_assert_hostname(
        self,
    ) -> None:
        context = mock.create_autospec(ssl_.SSLContext)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
        context.wrap_socket.return_value.getpeercert.return_value = {
            "subjectAltName": (("DNS", "example.com"),)
        }
        conn = HTTPSConnection(
            "google.com", port=443, assert_hostname="example.com", ssl_context=context
        )
        with mock.patch.object(conn, "_new_conn"):
            conn.connect()

        context.wrap_socket.return_value.getpeercert.assert_called_once_with()
        assert conn.is_verified is True
        assert context.check_hostname is False

    def test_user_context_check_hostname_false_with_mismatching_assert_hostname(
        self,
    ) -> None:
        context = mock.create_autospec(ssl_.SSLContext)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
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

    def test_user_context_check_hostname_true_with_assert_hostname_false(self) -> None:
        context = mock.create_autospec(ssl_.SSLContext)
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        check_hostname_during_wrap: list[bool] = []

        def fake_wrap_socket(*args: typing.Any, **kwargs: typing.Any) -> mock.MagicMock:
            check_hostname_during_wrap.append(context.check_hostname)
            ssl_sock = mock.MagicMock()
            ssl_sock.getpeercert.return_value = {
                "subjectAltName": (("DNS", "example.com"),)
            }
            return ssl_sock

        context.wrap_socket.side_effect = fake_wrap_socket
        conn = HTTPSConnection(
            "google.com", port=443, assert_hostname=False, ssl_context=context
        )
        with mock.patch.object(conn, "_new_conn"):
            conn.connect()

        assert check_hostname_during_wrap == [False]
        assert context.check_hostname is True
        assert conn.is_verified is True

    def test_user_context_check_hostname_restored_on_wrap_error(self) -> None:
        context = mock.create_autospec(ssl_.SSLContext)
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        context.wrap_socket.side_effect = ssl.SSLError("handshake failed")

        conn = HTTPSConnection(
            "google.com", port=443, assert_hostname=False, ssl_context=context
        )
        with mock.patch.object(conn, "_new_conn"):
            with pytest.raises(ssl.SSLError):
                conn.connect()

        assert context.check_hostname is True

    def test_user_context_reused_without_never_check_common_name(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ssl_, "HAS_NEVER_CHECK_COMMON_NAME", False)
        context = mock.create_autospec(ssl_.SSLContext)
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        context.hostname_checks_common_name = False
        context.wrap_socket.return_value.getpeercert.return_value = {
            "subjectAltName": (("DNS", "google.com"),)
        }

        conn1 = HTTPSConnection("google.com", port=443, ssl_context=context)
        with mock.patch.object(conn1, "_new_conn"):
            conn1.connect()

        assert context.check_hostname is True

        context.wrap_socket.return_value.getpeercert.return_value = {
            "subjectAltName": (("DNS", "example.com"),)
        }
        conn2 = HTTPSConnection("google.com", port=443, ssl_context=context)
        with mock.patch.object(conn2, "_new_conn"):
            with pytest.raises(ImplementationCertificateError):
                conn2.connect()

        assert context.check_hostname is True

    def test_user_context_pyopenssl_still_matches_hostname(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ssl_, "IS_PYOPENSSL", True)
        context = mock.create_autospec(ssl_.SSLContext)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
        context.hostname_checks_common_name = False
        context.wrap_socket.return_value.getpeercert.return_value = {
            "subjectAltName": (("DNS", "example.com"),)
        }
        conn = HTTPSConnection("google.com", port=443, ssl_context=context)
        with mock.patch.object(conn, "_new_conn"):
            with pytest.raises(ImplementationCertificateError):
                conn.connect()

        context.wrap_socket.return_value.close.assert_called_once_with()

    def test_default_context_cert_optional_still_matches_hostname(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        context = mock.create_autospec(ssl_.SSLContext)
        context.options = 0
        context.verify_flags = 0
        context.post_handshake_auth = None
        context.wrap_socket.return_value.getpeercert.return_value = {
            "subjectAltName": (("DNS", "example.com"),)
        }
        monkeypatch.setattr(ssl_, "SSLContext", lambda *_, **__: context)

        conn = HTTPSConnection("google.com", port=443, cert_reqs=ssl.CERT_OPTIONAL)
        with mock.patch.object(conn, "_new_conn"):
            with pytest.raises(ImplementationCertificateError):
                conn.connect()

        assert context.check_hostname is False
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
