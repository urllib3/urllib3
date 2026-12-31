from __future__ import annotations

from unittest.mock import patch

import pytest

from urllib3.connection import HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import (
    LocationParseError,
    MaxRetryError,
    NewConnectionError,
    ProxyError,
)
from urllib3.poolmanager import ProxyManager
from urllib3.response import HTTPResponse
from urllib3.util.retry import Retry
from urllib3.util.url import Url, parse_url

from .port_helpers import find_unused_port


class TestProxyManager:
    @pytest.mark.parametrize(
        "proxy_scheme, scheme",
        [("http", "http"), ("https", "http"), ("https", "https")],
    )
    @pytest.mark.parametrize("zone", ["1", "25", "251", "25ethA", "et%61"])
    @pytest.mark.parametrize("retry_kind", [None, "status", "connection"])
    def test_scoped_ipv6_request_target_matches_host(
        self, proxy_scheme: str, scheme: str, zone: str, retry_kind: str | None
    ) -> None:
        responses: list[HTTPResponse | Exception] = []
        if retry_kind == "status":
            responses.extend([HTTPResponse(status=503), HTTPResponse(status=503)])
        elif retry_kind == "connection":
            responses.extend([OSError("connection reset"), OSError("connection reset")])
        responses.append(HTTPResponse(status=200))

        with ProxyManager(
            f"{proxy_scheme}://proxy:8080", use_forwarding_for_https=True
        ) as manager:
            with patch.object(
                HTTPConnectionPool,
                "_make_request",
                side_effect=responses,
            ) as request:
                response = manager.urlopen(
                    "GET",
                    f"{scheme}://[FE80::1%25{zone}]:8080/path?x=%23#fragment",
                    retries=Retry(total=2, status_forcelist=[503]),
                )

        assert response.status == 200
        assert request.call_count == len(responses)
        for call in request.call_args_list:
            assert call.args[2] == f"{scheme}://[fe80::1%{zone}]:8080/path?x=%23"
            assert call.kwargs["headers"]["Host"] == f"[fe80::1%{zone}]:8080"

    @pytest.mark.parametrize("proxy_scheme", ["http", "https"])
    def test_proxy_headers(self, proxy_scheme: str) -> None:
        url = "http://pypi.org/project/urllib3/"
        proxy_url = f"{proxy_scheme}://something:1234"
        with ProxyManager(proxy_url) as p:
            # Verify default headers
            default_headers = {"Accept": "*/*", "Host": "pypi.org"}
            headers = p._set_proxy_headers(url)

            assert headers == default_headers

            # Verify default headers don't overwrite provided headers
            provided_headers = {
                "Accept": "application/json",
                "custom": "header",
                "Host": "test.python.org",
            }
            headers = p._set_proxy_headers(url, provided_headers)

            assert headers == provided_headers

            # Verify proxy with nonstandard port
            provided_headers = {"Accept": "application/json"}
            expected_headers = provided_headers.copy()
            expected_headers.update({"Host": "pypi.org:8080"})
            url_with_port = "http://pypi.org:8080/project/urllib3/"
            headers = p._set_proxy_headers(url_with_port, provided_headers)

            assert headers == expected_headers

    def test_default_port(self) -> None:
        with ProxyManager("http://something") as p:
            assert p.proxy is not None
            assert p.proxy.port == 80
        with ProxyManager("https://something") as p:
            assert p.proxy is not None
            assert p.proxy.port == 443

    def test_proxy_port_zero(self) -> None:
        with ProxyManager("http://proxy:0") as p:
            assert p.proxy is not None
            assert p.proxy.port == 0

    @pytest.mark.parametrize(
        "pool_cls, host, port, expected",
        [
            (
                HTTPConnectionPool,
                "localhost",
                3128,
                Url(scheme="http", host="localhost", port=3128),
            ),
            (
                HTTPConnectionPool,
                "localhost",
                None,
                Url(scheme="http", host="localhost", port=80),
            ),
            (
                HTTPSConnectionPool,
                "localhost",
                None,
                Url(scheme="https", host="localhost", port=443),
            ),
            (
                HTTPConnectionPool,
                "localhost",
                0,
                Url(scheme="http", host="localhost", port=0),
            ),
            (
                HTTPConnectionPool,
                "[::1]",
                3128,
                Url(scheme="http", host="[::1]", port=3128),
            ),
            (
                HTTPConnectionPool,
                "::1",
                3128,
                Url(scheme="http", host="[::1]", port=3128),
            ),
            (
                HTTPConnectionPool,
                "[::1]",
                None,
                Url(scheme="http", host="[::1]", port=80),
            ),
            (
                HTTPConnectionPool,
                "[FE80::1%25eth0]",
                3128,
                Url(scheme="http", host="[fe80::1%eth0]", port=3128),
            ),
            (
                HTTPConnectionPool,
                "[fe80::1%2525eth0]",
                3128,
                Url(scheme="http", host="[fe80::1%25eth0]", port=3128),
            ),
        ],
    )
    def test_proxy_url_from_connection_pool(
        self,
        pool_cls: type[HTTPConnectionPool],
        host: str,
        port: int | None,
        expected: Url,
    ) -> None:
        with pool_cls(host, port=port) as pool:
            with ProxyManager(pool) as p:  # type: ignore[arg-type]
                assert p.proxy == expected

    def test_invalid_scheme(self) -> None:
        with pytest.raises(AssertionError):
            ProxyManager("invalid://host/p")
        with pytest.raises(ValueError):
            ProxyManager("invalid://host/p")

    def test_proxy_tunnel(self) -> None:
        http_url = parse_url("http://example.com")
        https_url = parse_url("https://example.com")
        with ProxyManager("http://proxy:8080") as p:
            assert p._proxy_requires_url_absolute_form(http_url)
            assert p._proxy_requires_url_absolute_form(https_url) is False

        with ProxyManager("https://proxy:8080") as p:
            assert p._proxy_requires_url_absolute_form(http_url)
            assert p._proxy_requires_url_absolute_form(https_url) is False

        with ProxyManager("https://proxy:8080", use_forwarding_for_https=True) as p:
            assert p._proxy_requires_url_absolute_form(http_url)
            assert p._proxy_requires_url_absolute_form(https_url)

    @pytest.mark.parametrize("remove_headers", [True, False])
    def test_pool_redirect_keeps_proxy_headers_out_of_tunnel(
        self, remove_headers: bool
    ) -> None:
        proxy_headers = {
            "Proxy-Authorization": "Basic proxy-secret",
            "X-Proxy-Secret": "proxy-secret",
        }
        headers = {"X-Application": "keep"}
        retries = Retry(
            total=1,
            remove_headers_on_redirect=(
                Retry.DEFAULT_REMOVE_HEADERS_ON_REDIRECT if remove_headers else []
            ),
        )
        with ProxyManager("https://proxy:8080", proxy_headers=proxy_headers) as manager:
            pool = manager.connection_from_url("http://origin:443/start")
            with (
                patch.object(HTTPSConnection, "connect"),
                patch.object(
                    pool,
                    "_make_request",
                    side_effect=[
                        HTTPResponse(
                            status=302, headers={"Location": "https://origin:443/end"}
                        ),
                        HTTPResponse(status=200),
                    ],
                ) as request,
            ):
                # Since the mocked request never opens the connection, the pool
                # sets up a CONNECT tunnel when it follows the HTTPS redirect.
                response = pool.urlopen(
                    "GET",
                    "http://origin:443/start",
                    headers=headers,
                    assert_same_host=False,
                    retries=retries,
                )

            assert response.status == 200
            assert request.call_count == 2
            assert request.call_args_list[0].kwargs["headers"] == {
                **headers,
                **proxy_headers,
            }
            assert request.call_args_list[1].kwargs["headers"] == headers
            assert headers == {"X-Application": "keep"}

    @pytest.mark.parametrize("proxy_scheme", ["http", "https"])
    def test_absolute_form_request_target_strips_fragment_for_custom_pool(
        self, proxy_scheme: str
    ) -> None:
        class CustomConnectionPool:
            requested_urls: list[str] = []

            def __init__(self, host: str, port: int | None = None, **kw: object):
                pass

            def urlopen(self, method: str, url: str, **kw: object) -> HTTPResponse:
                self.requested_urls.append(url)
                return HTTPResponse(status=200)

        with ProxyManager(f"{proxy_scheme}://proxy:8080") as p:
            p.pool_classes_by_scheme = p.pool_classes_by_scheme.copy()
            p.pool_classes_by_scheme[proxy_scheme] = CustomConnectionPool
            response = p.urlopen(
                "GET",
                "http://example.com/path?x=1#marker=value",
            )

        assert response.status == 200
        assert CustomConnectionPool.requested_urls == ["http://example.com/path?x=1"]

    @pytest.mark.parametrize(
        "url",
        [
            "https://victim.example\r\nInjected/path",
            "https://[::1%25%0d%0a]/",
        ],
    )
    def test_proxy_connect_rejects_control_characters_in_tunnel_host(
        self, url: str
    ) -> None:
        with ProxyManager("http://proxy:8080") as p:
            with pytest.raises(LocationParseError):
                p.connection_from_url(url)

    @pytest.mark.parametrize("host", ["foo%.example", "foo%zz.example"])
    def test_proxy_connect_rejects_malformed_percent_escapes_in_tunnel_host(
        self, host: str
    ) -> None:
        with ProxyManager("http://proxy:8080") as p:
            with pytest.raises(LocationParseError):
                p.connection_from_host(host, scheme="https")

    def test_proxy_connect_retry(self) -> None:
        retry = Retry(total=None, connect=False)
        port = find_unused_port()
        with ProxyManager(f"http://localhost:{port}") as p:
            with pytest.raises(ProxyError) as ei:
                p.urlopen("HEAD", url="http://localhost/", retries=retry)
            assert isinstance(ei.value.original_error, NewConnectionError)

        retry = Retry(total=None, connect=2)
        with ProxyManager(f"http://localhost:{port}") as p:
            with pytest.raises(MaxRetryError) as ei1:
                p.urlopen("HEAD", url="http://localhost/", retries=retry)
            assert ei1.value.reason is not None
            assert isinstance(ei1.value.reason, ProxyError)
            assert isinstance(ei1.value.reason.original_error, NewConnectionError)
