from __future__ import annotations

import http.cookiejar
import urllib
from unittest import mock

import pytest

import urllib3.http2
from urllib3.response import HTTPResponse


class TestCookiejar:
    def test_extract(self) -> None:
        request = urllib.request.Request("http://google.com")
        cookiejar = http.cookiejar.CookieJar()
        response = HTTPResponse()

        cookies = [
            "sessionhash=abcabcabcabcab; path=/; HttpOnly",
            "lastvisit=1348253375; expires=Sat, 21-Sep-2050 18:49:35 GMT; path=/",
        ]
        for c in cookies:
            response.headers.add("set-cookie", c)
        cookiejar.extract_cookies(response, request)  # type: ignore[arg-type]
        assert len(cookiejar) == len(cookies)


class TestInitialization:
    @mock.patch("urllib3.http2.version")
    def test_h2_version_check(self, mock_version: mock.MagicMock) -> None:
        try:
            mock_version.return_value = "4.1.0"
            urllib3.http2.inject_into_urllib3()

            mock_version.return_value = "3.9.9"
            with pytest.raises(
                ImportError, match="urllib3 v2 supports h2 version 4.x.x.*"
            ):
                urllib3.http2.inject_into_urllib3()

            mock_version.return_value = "5.0.0"
            with pytest.raises(
                ImportError, match="urllib3 v2 supports h2 version 4.x.x.*"
            ):
                urllib3.http2.inject_into_urllib3()
        finally:
            urllib3.http2.extract_from_urllib3()

    @mock.patch("urllib3.http2.version", return_value="4.1.0")
    def test_http2_inject_extract_idempotent(
        self, mock_version: mock.MagicMock
    ) -> None:
        from urllib3 import connection as urllib3_connection
        from urllib3 import util as urllib3_util
        from urllib3.connectionpool import HTTPSConnectionPool
        from urllib3.http2.connection import HTTP2Connection
        from urllib3.util import ssl_ as urllib3_util_ssl

        orig_conn = urllib3_connection.HTTPSConnection
        orig_pool_cls = HTTPSConnectionPool.ConnectionCls
        orig_alpn = urllib3_util.ALPN_PROTOCOLS

        try:
            # Calling extract before inject must be a safe no-op.
            urllib3.http2.extract_from_urllib3()
            assert urllib3_connection.HTTPSConnection is orig_conn
            assert HTTPSConnectionPool.ConnectionCls is orig_pool_cls
            assert urllib3_util.ALPN_PROTOCOLS == orig_alpn
            assert urllib3_util_ssl.ALPN_PROTOCOLS == orig_alpn

            # Repeated inject must preserve the original HTTPSConnection.
            urllib3.http2.inject_into_urllib3()
            urllib3.http2.inject_into_urllib3()
            assert urllib3_connection.HTTPSConnection is HTTP2Connection
            assert HTTPSConnectionPool.ConnectionCls is HTTP2Connection
            assert urllib3_util.ALPN_PROTOCOLS == ["h2"]
            assert urllib3_util_ssl.ALPN_PROTOCOLS == ["h2"]

            # Extract restores the original connection classes.
            urllib3.http2.extract_from_urllib3()
            assert urllib3_connection.HTTPSConnection is orig_conn
            assert HTTPSConnectionPool.ConnectionCls is orig_pool_cls
            assert urllib3_util.ALPN_PROTOCOLS == ["http/1.1"]
            assert urllib3_util_ssl.ALPN_PROTOCOLS == ["http/1.1"]

            # Repeated extract after restore must remain a safe no-op.
            urllib3.http2.extract_from_urllib3()
            assert urllib3_connection.HTTPSConnection is orig_conn
            assert HTTPSConnectionPool.ConnectionCls is orig_pool_cls
        finally:
            urllib3_connection.HTTPSConnection = orig_conn  # type: ignore[misc]
            HTTPSConnectionPool.ConnectionCls = orig_pool_cls
            urllib3_util.ALPN_PROTOCOLS = orig_alpn
            urllib3_util_ssl.ALPN_PROTOCOLS = orig_alpn
            urllib3.http2.orig_HTTPSConnection = None

    @mock.patch("urllib3.http2.version", return_value="3.9.9")
    def test_http2_extract_after_failed_inject_preserves_https_connection(
        self, mock_version: mock.MagicMock
    ) -> None:
        from urllib3 import connection as urllib3_connection
        from urllib3.connectionpool import HTTPSConnectionPool

        orig_conn = urllib3_connection.HTTPSConnection
        orig_pool_cls = HTTPSConnectionPool.ConnectionCls
        try:
            with pytest.raises(ImportError):
                urllib3.http2.inject_into_urllib3()
            urllib3.http2.extract_from_urllib3()
            assert urllib3_connection.HTTPSConnection is orig_conn
            assert HTTPSConnectionPool.ConnectionCls is orig_pool_cls
        finally:
            urllib3_connection.HTTPSConnection = orig_conn  # type: ignore[misc]
            HTTPSConnectionPool.ConnectionCls = orig_pool_cls
            urllib3.http2.orig_HTTPSConnection = None
