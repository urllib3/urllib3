from __future__ import annotations

import gzip
import io
import time
import typing
from test import LONG_TIMEOUT
from unittest import mock

import pytest

from dummyserver.socketserver import HAS_IPV6
from dummyserver.testcase import (
    DualHypercornDummyServerTestCase,
    IPv6HypercornDummyServerTestCase,
)
from urllib3 import HTTPHeaderDict, HTTPResponse, request
from urllib3.connectionpool import port_by_scheme
from urllib3.exceptions import MaxRetryError, URLSchemeUnknown
from urllib3.poolmanager import PoolManager
from urllib3.util.retry import Retry

from . import PoolManagerFactory, RequestFunction


class TestPoolManager(DualHypercornDummyServerTestCase):
    @pytest.mark.parametrize(
        "pool_manager_kwargs",
        ({}, {"retries": None}, {"retries": 1}, {"retries": Retry(1)}),
    )
    def test_redirect(
        self,
        pool_manager_factory: PoolManagerFactory,
        pool_manager_kwargs: dict[str, typing.Any],
    ) -> None:
        with pool_manager_factory(**pool_manager_kwargs) as http:
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url}/"},
                redirect=False,
            )

            assert r.status == 303

            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url}/"},
            )

            assert r.status == 200
            assert r.data == b"Dummy server!"

    @pytest.mark.parametrize(
        "pool_manager_kwargs",
        ({}, {"retries": None}, {"retries": 2}, {"retries": Retry(2)}),
    )
    def test_redirect_twice(
        self,
        pool_manager_factory: PoolManagerFactory,
        pool_manager_kwargs: dict[str, typing.Any],
    ) -> None:
        with pool_manager_factory(**pool_manager_kwargs) as http:
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url}/redirect"},
                redirect=False,
            )

            assert r.status == 303

            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url}/redirect?target={self.base_url}/"},
            )

            assert r.status == 200
            assert r.data == b"Dummy server!"

    def test_redirect_to_relative_url(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": "/redirect"},
                redirect=False,
            )

            assert r.status == 303

            r = http.request(
                "GET", f"{self.base_url}/redirect", fields={"target": "/redirect"}
            )

            assert r.status == 200
            assert r.data == b"Dummy server!"

    @pytest.mark.parametrize(
        "retries",
        (0, Retry(total=0), Retry(redirect=0), Retry(total=0, redirect=0)),
    )
    def test_redirects_disabled_for_pool_manager_with_0(
        self,
        pool_manager_factory: PoolManagerFactory,
        retries: typing.Literal[0] | Retry,
    ) -> None:
        """
        Check handling redirects when retries is set to 0 on the pool
        manager.
        """
        with pool_manager_factory(retries=retries) as http:
            with pytest.raises(MaxRetryError):
                http.request("GET", f"{self.base_url}/redirect")

            # Setting redirect=True should not change the behavior.
            with pytest.raises(MaxRetryError):
                http.request("GET", f"{self.base_url}/redirect", redirect=True)

            # Setting redirect=False should not make it follow the redirect,
            # but MaxRetryError should not be raised.
            response = http.request("GET", f"{self.base_url}/redirect", redirect=False)
            assert response.status == 303

    @pytest.mark.parametrize(
        "retries",
        (
            False,
            Retry(total=False),
            Retry(redirect=False),
            Retry(total=False, redirect=False),
        ),
    )
    def test_redirects_disabled_for_pool_manager_with_false(
        self,
        pool_manager_factory: PoolManagerFactory,
        retries: typing.Literal[False] | Retry,
    ) -> None:
        """
        Check that setting retries set to False on the pool manager disables
        raising MaxRetryError and redirect=True does not change the
        behavior.
        """
        with pool_manager_factory(retries=retries) as http:
            response = http.request("GET", f"{self.base_url}/redirect")
            assert response.status == 303

            response = http.request("GET", f"{self.base_url}/redirect", redirect=True)
            assert response.status == 303

            response = http.request("GET", f"{self.base_url}/redirect", redirect=False)
            assert response.status == 303

    def test_redirects_disabled_for_individual_request(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        """
        Check handling redirects when they are meant to be disabled
        on the request level.
        """
        with pool_manager_factory() as http:
            # Check when redirect is not passed.
            with pytest.raises(MaxRetryError):
                http.request("GET", f"{self.base_url}/redirect", retries=0)
            response = http.request("GET", f"{self.base_url}/redirect", retries=False)
            assert response.status == 303

            # Check when redirect=True.
            with pytest.raises(MaxRetryError):
                http.request(
                    "GET", f"{self.base_url}/redirect", retries=0, redirect=True
                )
            response = http.request(
                "GET", f"{self.base_url}/redirect", retries=False, redirect=True
            )
            assert response.status == 303

            # Check when redirect=False.
            response = http.request(
                "GET", f"{self.base_url}/redirect", retries=0, redirect=False
            )
            assert response.status == 303
            response = http.request(
                "GET", f"{self.base_url}/redirect", retries=False, redirect=False
            )
            assert response.status == 303

    def test_cross_host_redirect(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            cross_host_location = f"{self.base_url_alt}/echo?a=b"
            with pytest.raises(MaxRetryError):
                http.request(
                    "GET",
                    f"{self.base_url}/redirect",
                    fields={"target": cross_host_location},
                    timeout=LONG_TIMEOUT,
                    retries=0,
                )

            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url_alt}/echo?a=b"},
                timeout=LONG_TIMEOUT,
                retries=1,
            )

            assert isinstance(r, HTTPResponse)
            assert r._pool is not None
            assert r._pool.host == self.host_alt

    def test_too_many_redirects(self, pool_manager_factory: PoolManagerFactory) -> None:
        with pool_manager_factory() as http:
            with pytest.raises(MaxRetryError):
                http.request(
                    "GET",
                    f"{self.base_url}/redirect",
                    fields={
                        "target": f"{self.base_url}/redirect?target={self.base_url}/"
                    },
                    retries=1,
                    preload_content=False,
                )

            with pytest.raises(MaxRetryError):
                http.request(
                    "GET",
                    f"{self.base_url}/redirect",
                    fields={
                        "target": f"{self.base_url}/redirect?target={self.base_url}/"
                    },
                    retries=Retry(total=None, redirect=1),
                    preload_content=False,
                )

            # Even with preload_content=False and raise on redirects, we reused the same
            # connection
            assert len(http.pools) == 1
            pool = http.connection_from_host(self.host, self.port, scheme=self.scheme)
            assert pool.num_connections == 1

        # Check when retries are configured for the pool manager.
        with pool_manager_factory(retries=1) as http:
            with pytest.raises(MaxRetryError):
                http.request(
                    "GET",
                    f"{self.base_url}/redirect",
                    fields={"target": f"/redirect?target={self.base_url}/"},
                )

            # Here we allow more retries for the request.
            response = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"/redirect?target={self.base_url}/"},
                retries=2,
            )
            assert response.status == 200

    def test_redirect_cross_host_remove_headers(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url_alt}/headers"},
                headers={
                    "Authorization": "foo",
                    "Proxy-Authorization": "bar",
                    "Cookie": "foo=bar",
                },
            )

            assert r.status == 200

            data = r.json()

            assert "Authorization" not in data
            assert "Proxy-Authorization" not in data
            assert "Cookie" not in data

            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url_alt}/headers"},
                headers={
                    "authorization": "foo",
                    "proxy-authorization": "baz",
                    "cookie": "foo=bar",
                },
            )

            assert r.status == 200

            data = r.json()

            assert "authorization" not in data
            assert "Authorization" not in data
            assert "proxy-authorization" not in data
            assert "Proxy-Authorization" not in data
            assert "cookie" not in data
            assert "Cookie" not in data

    def test_redirect_cross_host_remove_bytes_headers(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            r = http.urlopen(
                "GET",
                f"{self.base_url}/redirect?target={self.base_url_alt}/headers"
                "&status=302%20Found",
                headers={
                    b"Authorization": b"foo",
                    b"Proxy-Authorization": b"bar",
                    b"Cookie": b"foo=bar",
                },
            )

            assert r.status == 200

            data = r.json()

            assert "Authorization" not in data
            assert "Proxy-Authorization" not in data
            assert "Cookie" not in data

    def test_redirect_cross_host_remove_bytes_headers_set_by_retry(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            r = http.urlopen(
                "GET",
                f"{self.base_url}/redirect?target={self.base_url_alt}/headers"
                "&status=302%20Found",
                headers={b"X-API-Secret": b"foo"},
                retries=Retry(
                    remove_headers_on_redirect=[b"X-API-Secret"]  # type: ignore[list-item]
                ),
            )

            assert r.status == 200
            assert "x-api-secret" not in {name.lower() for name in r.json()}

    def test_redirect_cross_host_headers_none(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            r = http.urlopen(
                "GET",
                f"{self.base_url}/redirect?target={self.base_url_alt}/headers"
                "&status=302%20Found",
                headers=None,
            )

            assert r.status == 200
            assert isinstance(r, HTTPResponse)
            assert r._pool is not None
            assert r._pool.host == self.host_alt

    def test_redirect_cross_host_no_remove_headers(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url_alt}/headers"},
                headers={
                    "Authorization": "foo",
                    "Proxy-Authorization": "bar",
                    "Cookie": "foo=bar",
                },
                retries=Retry(remove_headers_on_redirect=[]),
            )

            assert r.status == 200

            data = r.json()

            assert data["Authorization"] == "foo"
            assert data["Proxy-Authorization"] == "bar"
            assert data["Cookie"] == "foo=bar"

    def test_redirect_cross_host_set_removed_headers(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url_alt}/headers"},
                headers={
                    "X-API-Secret": "foo",
                    "Authorization": "bar",
                    "Proxy-Authorization": "baz",
                    "Cookie": "foo=bar",
                },
                retries=Retry(remove_headers_on_redirect=["X-API-Secret"]),
            )

            assert r.status == 200

            data = r.json()

            assert "X-API-Secret" not in data
            assert data["Authorization"] == "bar"
            assert data["Proxy-Authorization"] == "baz"
            assert data["Cookie"] == "foo=bar"

            headers = {
                "x-api-secret": "foo",
                "authorization": "bar",
                "proxy-authorization": "baz",
                "cookie": "foo=bar",
            }
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url_alt}/headers"},
                headers=headers,
                retries=Retry(remove_headers_on_redirect=["X-API-Secret"]),
            )

            assert r.status == 200

            data = r.json()

            assert "x-api-secret" not in data
            assert "X-API-Secret" not in data
            assert data["Authorization"] == "bar"
            assert data["Proxy-Authorization"] == "baz"
            assert data["Cookie"] == "foo=bar"

            # Ensure the header argument itself is not modified in-place.
            assert headers == {
                "x-api-secret": "foo",
                "authorization": "bar",
                "proxy-authorization": "baz",
                "cookie": "foo=bar",
            }

    def test_redirect_without_preload_releases_connection(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory(block=True, maxsize=2) as http:
            r = http.request("GET", f"{self.base_url}/redirect", preload_content=False)
            assert isinstance(r, HTTPResponse)
            assert r._pool is not None
            assert r._pool.num_requests == 2
            assert r._pool.num_connections == 1
            assert len(http.pools) == 1

    def test_303_redirect_removes_content_digest(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            response = http.request(
                "POST",
                f"{self.base_url}/redirect",
                fields={
                    "target": f"{self.base_url}/headers_and_params",
                    "status": "303 See Other",
                },
                headers={
                    "Content-Digest": "sha-256=:dGVzdA==:",
                },
            )

        assert response.status == 200
        headers = HTTPHeaderDict(response.json()["headers"])
        assert "Content-Digest" not in headers

    @pytest.mark.parametrize(
        "header_name",
        [
            "Repr-Digest",
            "Content-Range",
            "Content-MD5",
            "Trailer",
        ],
    )
    def test_303_redirect_removes_additional_body_headers(
        self, pool_manager_factory: PoolManagerFactory, header_name: str
    ) -> None:
        with pool_manager_factory() as http:
            response = http.request(
                "POST",
                f"{self.base_url}/redirect",
                fields={
                    "target": f"{self.base_url}/headers_and_params",
                    "status": "303 See Other",
                },
                headers={
                    header_name: "test-value",
                    "X-Unrelated": "keep",
                },
            )

        assert response.status == 200
        headers = HTTPHeaderDict(response.json()["headers"])
        assert header_name not in headers
        assert headers["X-Unrelated"] == "keep"

    def test_303_redirect_removes_100_continue(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            response = http.request(
                "POST",
                f"{self.base_url}/redirect",
                fields={
                    "target": f"{self.base_url}/headers_and_params",
                    "status": "303 See Other",
                },
                headers={
                    "Expect": "100-continue",
                    "X-Unrelated": "keep",
                },
            )

        assert response.status == 200
        headers = HTTPHeaderDict(response.json()["headers"])
        assert "Expect" not in headers
        assert headers["X-Unrelated"] == "keep"

    @pytest.mark.parametrize(
        "status",
        ["307 Temporary Redirect", "308 Permanent Redirect"],
    )
    def test_307_308_redirect_preserves_body_headers(
        self, pool_manager_factory: PoolManagerFactory, status: str
    ) -> None:
        with pool_manager_factory() as http:
            response = http.request(
                "POST",
                f"{self.base_url}/redirect",
                fields={
                    "target": f"{self.base_url}/headers",
                    "status": status,
                },
                headers={
                    "Content-Digest": "sha-256=:dGVzdA==:",
                    "Repr-Digest": "sha-256=:dGVzdA==:",
                    "X-Unrelated": "keep",
                },
            )

        assert response.status == 200
        headers = HTTPHeaderDict(response.json())
        assert "Content-Digest" in headers
        assert "Repr-Digest" in headers
        assert headers["X-Unrelated"] == "keep"
        assert int(headers["Content-Length"]) > 0

    def test_303_redirect_makes_request_lose_body(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            response = http.request(
                "POST",
                f"{self.base_url}/redirect",
                fields={
                    "target": f"{self.base_url}/headers_and_params",
                    "status": "303 See Other",
                },
            )
        data = response.json()
        assert data["params"] == {}
        assert "Content-Type" not in HTTPHeaderDict(data["headers"])

    @pytest.mark.parametrize("chunked_via", ["kwarg", "header"])
    def test_303_redirect_makes_request_lose_body_framing(
        self,
        pool_manager_factory: PoolManagerFactory,
        chunked_via: str,
    ) -> None:
        # The body is dropped, so the redirected GET must not keep announcing
        # a chunked body that it is never going to send.
        request_headers: dict[str, str] = {}
        kw: dict[str, typing.Any] = {}
        if chunked_via == "kwarg":
            kw["chunked"] = True
        else:
            request_headers["Transfer-Encoding"] = "chunked"
        with pool_manager_factory() as http:
            response = http.request(
                "POST",
                f"{self.base_url}/redirect?target={self.base_url}/headers_and_params",
                body=iter([b"xxxxxxxx"]),
                headers=request_headers,
                **kw,
            )
        headers = HTTPHeaderDict(response.json()["headers"])
        assert "Transfer-Encoding" not in headers
        assert "Content-Length" not in headers

    def test_303_redirect_with_body_pos(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        # The body is dropped, so the position recorded to rewind it has to go
        # as well, otherwise the redirect tries to rewind a body that is gone.
        with pool_manager_factory() as http:
            response = http.urlopen(
                "POST",
                f"{self.base_url}/redirect?target={self.base_url}/echo",
                body=io.BytesIO(b"the data"),
                headers={"Content-Length": "8"},
                body_pos=0,
            )
        assert response.status == 200
        assert response.data == b""

    def test_unknown_scheme(self, pool_manager_factory: PoolManagerFactory) -> None:
        with pool_manager_factory() as http:
            unknown_scheme = "unknown"
            unknown_scheme_url = f"{unknown_scheme}://host"
            with pytest.raises(URLSchemeUnknown) as e:
                r = http.request("GET", unknown_scheme_url)
            assert e.value.scheme == unknown_scheme
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": unknown_scheme_url},
                redirect=False,
            )
            assert r.status == 303
            assert r.headers.get("Location") == unknown_scheme_url
            with pytest.raises(URLSchemeUnknown) as e:
                r = http.request(
                    "GET",
                    f"{self.base_url}/redirect",
                    fields={"target": unknown_scheme_url},
                )
            assert e.value.scheme == unknown_scheme

    def test_raise_on_redirect(self, pool_manager_factory: PoolManagerFactory) -> None:
        with pool_manager_factory() as http:
            r = http.request(
                "GET",
                f"{self.base_url}/redirect",
                fields={"target": f"{self.base_url}/redirect?target={self.base_url}/"},
                retries=Retry(total=None, redirect=1, raise_on_redirect=False),
            )

            assert r.status == 303

    def test_redirect_honors_retry_after(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory() as http:
            with mock.patch("time.sleep") as sleep_mock:
                r = http.request("GET", f"{self.base_url}/redirect_after")
            assert r.status == 200
            sleep_mock.assert_called_once_with(1)

            # retry_after_max caps the wait, as it does for HTTPConnectionPool.
            timestamp = time.time() + 3600
            with mock.patch("time.sleep") as sleep_mock:
                r = http.request(
                    "GET",
                    f"{self.base_url}/redirect_after",
                    fields={"date": str(timestamp)},
                    retries=Retry(retry_after_max=5),
                )
            assert r.status == 200
            sleep_mock.assert_called_once_with(5)

            # A Retry-After in the past does not cause a wait.
            timestamp = time.time() - 1
            with mock.patch("time.sleep") as sleep_mock:
                r = http.request(
                    "GET",
                    f"{self.base_url}/redirect_after",
                    fields={"date": str(timestamp)},
                )
            assert r.status == 200
            sleep_mock.assert_not_called()

    def test_redirect_retry_after_keeps_pool_retry_after_max(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        # With retries=None the redirect uses the pool's Retry, so its
        # retry_after_max still caps the wait.
        timestamp = time.time() + 3600
        with pool_manager_factory(retries=Retry(retry_after_max=5)) as http:
            with mock.patch("time.sleep") as sleep_mock:
                r = http.request(
                    "GET",
                    f"{self.base_url}/redirect_after",
                    fields={"date": str(timestamp)},
                    retries=None,
                )
            assert r.status == 200
            sleep_mock.assert_called_once_with(5)

    def test_raise_on_status(self, pool_manager_factory: PoolManagerFactory) -> None:
        with pool_manager_factory() as http:
            with pytest.raises(MaxRetryError):
                # the default is to raise
                r = http.request(
                    "GET",
                    f"{self.base_url}/status",
                    fields={"status": "500 Internal Server Error"},
                    retries=Retry(total=1, status_forcelist=range(500, 600)),
                )

            with pytest.raises(MaxRetryError):
                # raise explicitly
                r = http.request(
                    "GET",
                    f"{self.base_url}/status",
                    fields={"status": "500 Internal Server Error"},
                    retries=Retry(
                        total=1, status_forcelist=range(500, 600), raise_on_status=True
                    ),
                )

            # don't raise
            r = http.request(
                "GET",
                f"{self.base_url}/status",
                fields={"status": "500 Internal Server Error"},
                retries=Retry(
                    total=1, status_forcelist=range(500, 600), raise_on_status=False
                ),
            )

            assert r.status == 500

    def test_missing_port(self, pool_manager_factory: PoolManagerFactory) -> None:
        # Can a URL that lacks an explicit port like ':80' succeed, or
        # will all such URLs fail with an error?

        with pool_manager_factory() as http:
            # Use the test server's port as the default for this scheme.
            original_port = port_by_scheme[self.scheme]
            port_by_scheme[self.scheme] = self.port
            try:
                r = http.request("GET", f"{self.scheme}://{self.host}/", retries=0)
            finally:
                port_by_scheme[self.scheme] = original_port

            assert r.status == 200
            assert r.data == b"Dummy server!"

    def test_headers(self, pool_manager_factory: PoolManagerFactory) -> None:
        with pool_manager_factory(headers={"Foo": "bar"}) as http:
            r = http.request("GET", f"{self.base_url}/headers")
            returned_headers = r.json()
            assert returned_headers.get("Foo") == "bar"

            r = http.request("POST", f"{self.base_url}/headers")
            returned_headers = r.json()
            assert returned_headers.get("Foo") == "bar"

            r = http.request_encode_url("GET", f"{self.base_url}/headers")
            returned_headers = r.json()
            assert returned_headers.get("Foo") == "bar"

            r = http.request_encode_body("POST", f"{self.base_url}/headers")
            returned_headers = r.json()
            assert returned_headers.get("Foo") == "bar"

            r = http.request_encode_url(
                "GET", f"{self.base_url}/headers", headers={"Baz": "quux"}
            )
            returned_headers = r.json()
            assert returned_headers.get("Foo") is None
            assert returned_headers.get("Baz") == "quux"

            r = http.request_encode_body(
                "GET", f"{self.base_url}/headers", headers={"Baz": "quux"}
            )
            returned_headers = r.json()
            assert returned_headers.get("Foo") is None
            assert returned_headers.get("Baz") == "quux"

    def test_headers_http_header_dict(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        # Test uses a list of headers to assert the order
        # that headers are sent in the request too.

        headers = HTTPHeaderDict()
        headers.add("Foo", "bar")
        headers.add("Multi", "1")
        headers.add("Baz", "quux")
        headers.add("Multi", "2")

        with pool_manager_factory(headers=headers) as http:
            r = http.request("GET", f"{self.base_url}/multi_headers")
            returned_headers = r.json()["headers"]
            assert returned_headers[-4:] == [
                ["Foo", "bar"],
                ["Multi", "1"],
                ["Multi", "2"],
                ["Baz", "quux"],
            ]

            r = http.request(
                "GET",
                f"{self.base_url}/multi_headers",
                headers={
                    **headers,
                    "Extra": "extra",
                    "Foo": "new",
                },
            )
            returned_headers = r.json()["headers"]
            assert returned_headers[-4:] == [
                ["Foo", "new"],
                ["Multi", "1, 2"],
                ["Baz", "quux"],
                ["Extra", "extra"],
            ]

    def test_merge_headers_with_pool_manager_headers(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        headers = HTTPHeaderDict()
        headers.add("Cookie", "choc-chip")
        headers.add("Cookie", "oatmeal-raisin")
        orig = headers.copy()
        added_headers = {"Cookie": "tim-tam"}

        with pool_manager_factory(headers=headers) as http:
            r = http.request(
                "GET",
                f"{self.base_url}/multi_headers",
                headers=typing.cast(HTTPHeaderDict, http.headers) | added_headers,
            )
            returned_headers = r.json()["headers"]
            assert returned_headers[-3:] == [
                ["Cookie", "choc-chip"],
                ["Cookie", "oatmeal-raisin"],
                ["Cookie", "tim-tam"],
            ]
            # make sure the pool headers weren't modified
            assert http.headers == orig

    def test_headers_http_multi_header_multipart(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        headers = HTTPHeaderDict()
        headers.add("Multi", "1")
        headers.add("Multi", "2")
        old_headers = headers.copy()

        with pool_manager_factory(headers=headers) as http:
            r = http.request(
                "POST",
                f"{self.base_url}/multi_headers",
                fields={"k": "v"},
                multipart_boundary="b",
                encode_multipart=True,
            )
            returned_headers = r.json()["headers"]
            assert returned_headers[5:] == [
                ["Multi", "1"],
                ["Multi", "2"],
                ["Content-Type", "multipart/form-data; boundary=b"],
            ]
            # Assert that the previous headers weren't modified.
            assert headers == old_headers

            # Set a default value for the Content-Type
            headers["Content-Type"] = "multipart/form-data; boundary=b; field=value"
            r = http.request(
                "POST",
                f"{self.base_url}/multi_headers",
                fields={"k": "v"},
                multipart_boundary="b",
                encode_multipart=True,
            )
            returned_headers = r.json()["headers"]
            assert returned_headers[5:] == [
                ["Multi", "1"],
                ["Multi", "2"],
                # Uses the set value, not the one that would be generated.
                ["Content-Type", "multipart/form-data; boundary=b; field=value"],
            ]

    def test_body(self, pool_manager_factory: PoolManagerFactory) -> None:
        with pool_manager_factory() as http:
            r = http.request("POST", f"{self.base_url}/echo", body=b"test")
            assert r.data == b"test"

    @pytest.mark.parametrize("server_scheme", ["http"], indirect=True)
    def test_http_with_ssl_keywords(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory(ca_certs="REQUIRED") as http:
            r = http.request("GET", f"http://{self.host}:{self.port}/")
            assert r.status == 200

    @pytest.mark.parametrize("server_scheme", ["http"], indirect=True)
    def test_http_with_server_hostname(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory(server_hostname="example.com") as http:
            r = http.request("GET", f"http://{self.host}:{self.port}/")
            assert r.status == 200

    @pytest.mark.parametrize("server_scheme", ["http"], indirect=True)
    def test_http_with_ca_cert_dir(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        with pool_manager_factory(
            ca_certs="REQUIRED", ca_cert_dir="/nosuchdir"
        ) as http:
            r = http.request("GET", f"http://{self.host}:{self.port}/")
            assert r.status == 200

    @pytest.mark.parametrize(
        ["target", "expected_target"],
        [
            # annoyingly quart.request.full_path adds a stray `?`
            ("/echo_uri", b"/echo_uri?"),
            ("/echo_uri?q=1#fragment", b"/echo_uri?q=1"),
            ("/echo_uri?#", b"/echo_uri?"),
            ("/echo_uri#!", b"/echo_uri?"),
            ("/echo_uri#!#", b"/echo_uri?"),
            ("/echo_uri??#", b"/echo_uri??"),
            ("/echo_uri?%3f#", b"/echo_uri?%3F"),
            ("/echo_uri?%3F#", b"/echo_uri?%3F"),
            ("/echo_uri?[]", b"/echo_uri?%5B%5D"),
        ],
    )
    def test_encode_http_target(
        self,
        pool_manager_factory: PoolManagerFactory,
        target: str,
        expected_target: bytes,
    ) -> None:
        with pool_manager_factory() as http:
            url = f"{self.scheme}://{self.host}:{self.port}{target}"
            r = http.request("GET", url)
            assert r.data == expected_target

    def test_top_level_request(self, http_request: RequestFunction) -> None:
        r = http_request("GET", f"{self.base_url}/")
        assert r.status == 200
        assert r.data == b"Dummy server!"

    @pytest.mark.parametrize("server_scheme", ["http"], indirect=True)
    def test_top_level_request_without_keyword_args(self) -> None:
        body = ""
        with pytest.raises(TypeError):
            request(  # type: ignore[misc]
                "GET",
                f"{self.base_url}/",
                body,
            )

    def test_top_level_request_with_body(self, http_request: RequestFunction) -> None:
        r = http_request("POST", f"{self.base_url}/echo", body=b"test")
        assert r.status == 200
        assert r.data == b"test"

    def test_top_level_request_with_preload_content(
        self, http_request: RequestFunction
    ) -> None:
        r = http_request("GET", f"{self.base_url}/echo", preload_content=False)
        assert r.status == 200
        assert r.connection is not None
        r.data
        assert r.connection is None

    def test_top_level_request_with_decode_content(
        self, http_request: RequestFunction
    ) -> None:
        r = http_request(
            "GET",
            f"{self.base_url}/encodingrequest",
            headers={"accept-encoding": "gzip"},
            decode_content=False,
        )
        assert r.status == 200
        assert gzip.decompress(r.data) == b"hello, world!"

        r = http_request(
            "GET",
            f"{self.base_url}/encodingrequest",
            headers={"accept-encoding": "gzip"},
            decode_content=True,
        )
        assert r.status == 200
        assert r.data == b"hello, world!"

    def test_top_level_request_with_redirect(
        self, http_request: RequestFunction
    ) -> None:
        r = http_request(
            "GET",
            f"{self.base_url}/redirect",
            fields={"target": f"{self.base_url}/"},
            redirect=False,
        )

        assert r.status == 303

        r = http_request(
            "GET",
            f"{self.base_url}/redirect",
            fields={"target": f"{self.base_url}/"},
            redirect=True,
        )

        assert r.status == 200
        assert r.data == b"Dummy server!"

    def test_top_level_request_with_retries(
        self, http_request: RequestFunction
    ) -> None:
        r = http_request("GET", f"{self.base_url}/redirect", retries=False)
        assert r.status == 303

        r = http_request("GET", f"{self.base_url}/redirect", retries=3)
        assert r.status == 200

    @pytest.mark.parametrize("server_scheme", ["http"], indirect=True)
    def test_top_level_request_with_timeout(self) -> None:
        with mock.patch("urllib3.poolmanager.RequestMethods.request") as mockRequest:
            mockRequest.return_value = HTTPResponse(status=200)

            r = request("GET", f"{self.base_url}/redirect", timeout=2.5)

            assert r.status == 200

            mockRequest.assert_called_with(
                "GET",
                f"{self.base_url}/redirect",
                body=None,
                fields=None,
                headers=None,
                preload_content=True,
                decode_content=True,
                redirect=True,
                retries=None,
                timeout=2.5,
                json=None,
            )

    @pytest.mark.parametrize(
        "headers",
        [
            None,
            {"content-Type": "application/json"},
            {"content-Type": "text/plain"},
            {"attribute": "value", "CONTENT-TYPE": "application/json"},
            HTTPHeaderDict(cookie="foo, bar"),
        ],
    )
    def test_request_with_json(
        self, headers: HTTPHeaderDict, http_request: RequestFunction
    ) -> None:
        old_headers = None if headers is None else headers.copy()
        body = {"attribute": "value"}
        r = http_request(
            method="POST", url=f"{self.base_url}/echo_json", headers=headers, json=body
        )
        assert r.status == 200
        assert r.json() == body
        content_type = HTTPHeaderDict(old_headers).get(
            "Content-Type", "application/json"
        )
        assert content_type in r.headers["Content-Type"].replace(" ", "").split(",")

        # Ensure the header argument itself is not modified in-place.
        assert headers == old_headers

    def test_top_level_request_with_json_with_httpheaderdict(
        self, pool_manager_factory: PoolManagerFactory
    ) -> None:
        body = {"attribute": "value"}
        header = HTTPHeaderDict(cookie="foo, bar")
        with pool_manager_factory(headers=header) as http:
            r = http.request(method="POST", url=f"{self.base_url}/echo_json", json=body)
            assert r.status == 200
            assert r.json() == body
            assert "application/json" in r.headers["Content-Type"].replace(
                " ", ""
            ).split(",")

    @pytest.mark.parametrize("server_scheme", ["http"], indirect=True)
    def test_top_level_request_with_body_and_json(self) -> None:
        match = "request got values for both 'body' and 'json' parameters which are mutually exclusive"
        with pytest.raises(TypeError, match=match):
            body = {"attribute": "value"}
            request(method="POST", url=f"{self.base_url}/echo", body="", json=body)

    @pytest.mark.parametrize("server_scheme", ["http"], indirect=True)
    def test_top_level_request_with_invalid_body(self) -> None:
        class BadBody:
            def __repr__(self) -> str:
                return "<BadBody>"

        with pytest.raises(TypeError) as e:
            request(
                method="POST",
                url=f"{self.base_url}/echo",
                body=BadBody(),  # type: ignore[arg-type]
            )
        assert str(e.value) == (
            "'body' must be a bytes-like object, file-like "
            "object, or iterable. Instead was <BadBody>"
        )


@pytest.mark.skipif(not HAS_IPV6, reason="IPv6 is not supported on this system")
class TestIPv6PoolManager(IPv6HypercornDummyServerTestCase):
    @classmethod
    def setup_class(cls) -> None:
        super().setup_class()
        cls.base_url = f"http://[{cls.host}]:{cls.port}"

    def test_ipv6(self) -> None:
        with PoolManager() as http:
            http.request("GET", self.base_url)
