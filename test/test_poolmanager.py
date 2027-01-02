from __future__ import annotations

import gc
import socket
import typing
from test import resolvesLocalhostFQDN
from unittest import mock
from unittest.mock import MagicMock, patch

import pytest

from urllib3 import connection_from_url
from urllib3._collections import RecentlyUsedContainer
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import LocationValueError
from urllib3.poolmanager import (
    _DEFAULT_BLOCKSIZE,
    PoolKey,
    PoolManager,
    _default_key_normalizer,
    key_fn_by_scheme,
)
from urllib3.util import retry, timeout
from urllib3.util.url import Url


class TestPoolManager:
    @pytest.mark.parametrize("scheme", ["http", "https"])
    def test_scoped_ipv6_zone_case_separates_pools(self, scheme: str) -> None:
        with PoolManager(2) as manager:
            upper = manager.connection_from_host("FE80::1%ethA", scheme=scheme)
            lower = manager.connection_from_host("fe80::1%etha", scheme=scheme)

            assert upper is not lower
            assert manager.connection_from_host("fe80::1%ethA", scheme=scheme) is upper
            assert upper.host == "fe80::1%ethA"
            assert lower.host == "fe80::1%etha"
            assert {key.key_host for key in manager.pools.keys()} == {
                "fe80::1%ethA",
                "fe80::1%etha",
            }

    @pytest.mark.parametrize("scheme", ["http", "https"])
    def test_scoped_ipv6_url_zone_case_separates_pools(self, scheme: str) -> None:
        with PoolManager(2) as manager:
            upper = manager.connection_from_url(f"{scheme}://[FE80::1%25ethA]/")
            lower = manager.connection_from_url(f"{scheme}://[fe80::1%25etha]/")

            assert upper is not lower
            assert upper.host == "fe80::1%ethA"
            assert lower.host == "fe80::1%etha"
            assert manager.connection_from_url(f"{scheme}://[fe80::1%25ethA]/") is upper

    @resolvesLocalhostFQDN()
    def test_same_url(self) -> None:
        # Convince ourselves that normally we don't get the same object
        conn1 = connection_from_url("http://localhost:8081/foo")
        conn2 = connection_from_url("http://localhost:8081/bar")

        assert conn1 != conn2

        # Now try again using the PoolManager
        p = PoolManager(1)

        conn1 = p.connection_from_url("http://localhost:8081/foo")
        conn2 = p.connection_from_url("http://localhost:8081/bar")

        assert conn1 == conn2

        # Ensure that FQDNs are handled separately from relative domains
        p = PoolManager(2)

        conn1 = p.connection_from_url("http://localhost.:8081/foo")
        conn2 = p.connection_from_url("http://localhost:8081/bar")

        assert conn1 != conn2

    def test_many_urls(self) -> None:
        urls = [
            "http://localhost:8081/foo",
            "http://www.google.com/mail",
            "http://localhost:8081/bar",
            "https://www.google.com/",
            "https://www.google.com/mail",
            "http://yahoo.com",
            "http://bing.com",
            "http://yahoo.com/",
        ]

        connections = set()

        p = PoolManager(10)

        for url in urls:
            conn = p.connection_from_url(url)
            connections.add(conn)

        assert len(connections) == 5

    def test_manager_clear(self) -> None:
        p = PoolManager(5)

        p.connection_from_url("http://google.com")
        assert len(p.pools) == 1

        p.clear()
        assert len(p.pools) == 0

    @pytest.mark.parametrize("url", ["http://@", None])
    def test_nohost(self, url: str | None) -> None:
        p = PoolManager(5)
        with pytest.raises(LocationValueError):
            p.connection_from_url(url=url)  # type: ignore[arg-type]

    def test_contextmanager(self) -> None:
        with PoolManager(1) as p:
            p.connection_from_url("http://google.com")
            assert len(p.pools) == 1

        assert len(p.pools) == 0

    def test_http_pool_key_fields(self) -> None:
        """Assert the HTTPPoolKey fields are honored when selecting a pool."""
        connection_pool_kw = {
            "timeout": timeout.Timeout(3.14),
            "retries": retry.Retry(total=6, connect=2),
            "block": True,
            "source_address": "127.0.0.1",
            "blocksize": _DEFAULT_BLOCKSIZE + 1,
        }
        p = PoolManager()
        conn_pools = [
            p.connection_from_url("http://example.com/"),
            p.connection_from_url("http://example.com:8000/"),
            p.connection_from_url("http://other.example.com/"),
        ]

        for key, value in connection_pool_kw.items():
            p.connection_pool_kw[key] = value
            conn_pools.append(p.connection_from_url("http://example.com/"))

        assert all(
            x is not y
            for i, x in enumerate(conn_pools)
            for j, y in enumerate(conn_pools)
            if i != j
        )
        assert all(isinstance(key, PoolKey) for key in p.pools.keys())

    def test_https_pool_key_fields(self) -> None:
        """Assert the HTTPSPoolKey fields are honored when selecting a pool."""
        connection_pool_kw = {
            "timeout": timeout.Timeout(3.14),
            "retries": retry.Retry(total=6, connect=2),
            "block": True,
            "source_address": "127.0.0.1",
            "key_file": "/root/totally_legit.key",
            "cert_file": "/root/totally_legit.crt",
            "cert_reqs": "CERT_REQUIRED",
            "ca_certs": "/root/path_to_pem",
            "ssl_version": "SSLv23_METHOD",
            "blocksize": _DEFAULT_BLOCKSIZE + 1,
        }
        p = PoolManager()
        conn_pools = [
            p.connection_from_url("https://example.com/"),
            p.connection_from_url("https://example.com:4333/"),
            p.connection_from_url("https://other.example.com/"),
        ]
        # Asking for a connection pool with the same key should give us an
        # existing pool.
        dup_pools = []

        for key, value in connection_pool_kw.items():
            p.connection_pool_kw[key] = value
            conn_pools.append(p.connection_from_url("https://example.com/"))
            dup_pools.append(p.connection_from_url("https://example.com/"))

        assert all(
            x is not y
            for i, x in enumerate(conn_pools)
            for j, y in enumerate(conn_pools)
            if i != j
        )
        assert all(pool in conn_pools for pool in dup_pools)
        assert all(isinstance(key, PoolKey) for key in p.pools.keys())

    def test_default_pool_key_funcs_copy(self) -> None:
        """Assert each PoolManager gets a copy of ``pool_keys_by_scheme``."""
        p = PoolManager()
        assert p.key_fn_by_scheme == key_fn_by_scheme
        assert p.key_fn_by_scheme is not key_fn_by_scheme

    def test_pools_keyed_with_from_host(self) -> None:
        """Assert pools are still keyed correctly with connection_from_host."""
        ssl_kw = {
            "key_file": "/root/totally_legit.key",
            "cert_file": "/root/totally_legit.crt",
            "cert_reqs": "CERT_REQUIRED",
            "ca_certs": "/root/path_to_pem",
            "ssl_version": "SSLv23_METHOD",
        }
        p = PoolManager(5, **ssl_kw)  # type: ignore[arg-type]
        conns = [p.connection_from_host("example.com", 443, scheme="https")]

        for k in ssl_kw:
            p.connection_pool_kw[k] = "newval"
            conns.append(p.connection_from_host("example.com", 443, scheme="https"))

        assert all(
            x is not y
            for i, x in enumerate(conns)
            for j, y in enumerate(conns)
            if i != j
        )

    def test_https_connection_from_url_case_insensitive(self) -> None:
        """Assert scheme case is ignored when pooling HTTPS connections."""
        p = PoolManager()
        pool = p.connection_from_url("https://example.com/")
        other_pool = p.connection_from_url("HTTPS://EXAMPLE.COM/")

        assert 1 == len(p.pools)
        assert pool is other_pool
        assert all(isinstance(key, PoolKey) for key in p.pools.keys())

    def test_https_connection_from_host_case_insensitive(self) -> None:
        """Assert scheme case is ignored when getting the https key class."""
        p = PoolManager()
        pool = p.connection_from_host("example.com", scheme="https")
        other_pool = p.connection_from_host("EXAMPLE.COM", scheme="HTTPS")

        assert 1 == len(p.pools)
        assert pool is other_pool
        assert all(isinstance(key, PoolKey) for key in p.pools.keys())

    def test_https_connection_from_context_case_insensitive(self) -> None:
        """Assert scheme case is ignored when getting the https key class."""
        p = PoolManager()
        context = {"scheme": "https", "host": "example.com", "port": "443"}
        other_context = {"scheme": "HTTPS", "host": "EXAMPLE.COM", "port": "443"}
        pool = p.connection_from_context(context)
        other_pool = p.connection_from_context(other_context)

        assert 1 == len(p.pools)
        assert pool is other_pool
        assert all(isinstance(key, PoolKey) for key in p.pools.keys())

    def test_http_connection_from_url_case_insensitive(self) -> None:
        """Assert scheme case is ignored when pooling HTTP connections."""
        p = PoolManager()
        pool = p.connection_from_url("http://example.com/")
        other_pool = p.connection_from_url("HTTP://EXAMPLE.COM/")

        assert 1 == len(p.pools)
        assert pool is other_pool
        assert all(isinstance(key, PoolKey) for key in p.pools.keys())

    def test_http_connection_from_host_case_insensitive(self) -> None:
        """Assert scheme case is ignored when getting the https key class."""
        p = PoolManager()
        pool = p.connection_from_host("example.com", scheme="http")
        other_pool = p.connection_from_host("EXAMPLE.COM", scheme="HTTP")

        assert 1 == len(p.pools)
        assert pool is other_pool
        assert all(isinstance(key, PoolKey) for key in p.pools.keys())

    def test_assert_hostname_and_fingerprint_flag(self) -> None:
        """Assert that pool manager can accept hostname and fingerprint flags."""
        fingerprint = "92:81:FE:85:F7:0C:26:60:EC:D6:B3:BF:93:CF:F9:71:CC:07:7D:0A"
        p = PoolManager(assert_hostname=True, assert_fingerprint=fingerprint)
        pool = p.connection_from_url("https://example.com/")
        assert 1 == len(p.pools)
        assert isinstance(pool, HTTPSConnectionPool)
        assert pool.assert_hostname
        assert fingerprint == pool.assert_fingerprint

    def test_ssl_keywords_filtered_on_http(self) -> None:
        """Assert SSL-specific kwargs are filtered when creating HTTP pools."""
        fingerprint = "92:81:FE:85:F7:0C:26:60:EC:D6:B3:BF:93:CF:F9:71:CC:07:7D:0A"
        p = PoolManager(assert_hostname=True, assert_fingerprint=fingerprint)
        pool = p.connection_from_url("http://example.com/")
        assert 1 == len(p.pools)
        assert not isinstance(pool, HTTPSConnectionPool)
        # HTTP pool should not receive SSL_KEYWORDS kwargs
        with pytest.raises(AttributeError):
            _ = pool.assert_hostname  # type: ignore[attr-defined]
        with pytest.raises(AttributeError):
            _ = pool.assert_fingerprint  # type: ignore[attr-defined]

    def test_http_connection_from_context_case_insensitive(self) -> None:
        """Assert scheme case is ignored when getting the https key class."""
        p = PoolManager()
        context = {"scheme": "http", "host": "example.com", "port": "8080"}
        other_context = {"scheme": "HTTP", "host": "EXAMPLE.COM", "port": "8080"}
        pool = p.connection_from_context(context)
        other_pool = p.connection_from_context(other_context)

        assert 1 == len(p.pools)
        assert pool is other_pool
        assert all(isinstance(key, PoolKey) for key in p.pools.keys())

    @patch("urllib3.poolmanager.PoolManager.connection_from_host")
    def test_deprecated_no_scheme(self, connection_from_host: mock.MagicMock) -> None:
        # Don't actually make a network connection, just verify the FutureWarning
        connection_from_host.side_effect = ConnectionError("Not attempting connection")
        p = PoolManager()

        with pytest.warns(FutureWarning) as records:
            with pytest.raises(ConnectionError):
                p.request(method="GET", url="evil.com://good.com")

        msg = (
            "URLs without a scheme (ie 'https://') are deprecated and will raise an error "
            "in urllib3 v3.0. To avoid this FutureWarning ensure all URLs "
            "start with 'https://' or 'http://'. Read more in this issue: "
            "https://github.com/urllib3/urllib3/issues/2920"
        )

        assert len(records) == 1
        assert isinstance(records[0].message, FutureWarning)
        assert records[0].message.args[0] == msg

    @patch("urllib3.poolmanager.PoolManager.connection_from_pool_key")
    def test_connection_from_context_strict_param(
        self, connection_from_pool_key: mock.MagicMock
    ) -> None:
        p = PoolManager()
        context = {
            "scheme": "http",
            "host": "example.com",
            "port": 8080,
            "strict": True,
        }
        with pytest.warns(FutureWarning) as records:
            p.connection_from_context(context)

        msg = (
            "The 'strict' parameter is no longer needed on Python 3+. "
            "This will raise an error in urllib3 v3.0."
        )
        record = records[0]
        assert isinstance(record.message, Warning)
        assert record.message.args[0] == msg

        _, kwargs = connection_from_pool_key.call_args
        assert kwargs["request_context"] == {
            "scheme": "http",
            "host": "example.com",
            "port": 8080,
        }

    def test_custom_pool_key(self) -> None:
        """Assert it is possible to define a custom key function."""
        p = PoolManager(10)

        p.key_fn_by_scheme["http"] = lambda x: tuple(x["key"])  # type: ignore[assignment]
        pool1 = p.connection_from_url(
            "http://example.com", pool_kwargs={"key": "value"}
        )
        pool2 = p.connection_from_url(
            "http://example.com", pool_kwargs={"key": "other"}
        )
        pool3 = p.connection_from_url(
            "http://example.com", pool_kwargs={"key": "value", "x": "y"}
        )

        assert 2 == len(p.pools)
        assert pool1 is pool3
        assert pool1 is not pool2

    def test_override_pool_kwargs_url(self) -> None:
        """Assert overriding pool kwargs works with connection_from_url."""
        p = PoolManager()
        pool_kwargs = {"retries": 100, "block": True}

        default_pool = p.connection_from_url("http://example.com/")
        override_pool = p.connection_from_url(
            "http://example.com/", pool_kwargs=pool_kwargs
        )

        assert retry.Retry.DEFAULT == default_pool.retries
        assert not default_pool.block

        assert 100 == override_pool.retries
        assert override_pool.block

    def test_override_pool_kwargs_host(self) -> None:
        """Assert overriding pool kwargs works with connection_from_host"""
        p = PoolManager()
        pool_kwargs = {"retries": 100, "block": True}

        default_pool = p.connection_from_host("example.com", scheme="http")
        override_pool = p.connection_from_host(
            "example.com", scheme="http", pool_kwargs=pool_kwargs
        )

        assert retry.Retry.DEFAULT == default_pool.retries
        assert not default_pool.block

        assert 100 == override_pool.retries
        assert override_pool.block

    def test_pool_kwargs_socket_options(self) -> None:
        """Assert passing socket options works with connection_from_host"""
        p = PoolManager(socket_options=[])
        override_opts = [
            (socket.SOL_SOCKET, socket.SO_REUSEADDR, 1),
            (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1),
        ]
        pool_kwargs = {"socket_options": override_opts}

        default_pool = p.connection_from_host("example.com", scheme="http")
        override_pool = p.connection_from_host(
            "example.com", scheme="http", pool_kwargs=pool_kwargs
        )

        assert default_pool.conn_kw["socket_options"] == []
        assert override_pool.conn_kw["socket_options"] == override_opts

    def test_merge_pool_kwargs(self) -> None:
        """Assert _merge_pool_kwargs works in the happy case"""
        retries = retry.Retry(total=100)
        p = PoolManager(retries=retries)
        merged = p._merge_pool_kwargs({"new_key": "value"})
        assert {"retries": retries, "new_key": "value"} == merged

    def test_merge_pool_kwargs_none(self) -> None:
        """Assert false-y values to _merge_pool_kwargs result in defaults"""
        p = PoolManager(retries=100)
        merged = p._merge_pool_kwargs({})
        assert p.connection_pool_kw == merged
        merged = p._merge_pool_kwargs(None)
        assert p.connection_pool_kw == merged

    def test_merge_pool_kwargs_remove_key(self) -> None:
        """Assert keys can be removed with _merge_pool_kwargs"""
        p = PoolManager(retries=100)
        merged = p._merge_pool_kwargs({"retries": None})
        assert "retries" not in merged

    def test_merge_pool_kwargs_invalid_key(self) -> None:
        """Assert removing invalid keys with _merge_pool_kwargs doesn't break"""
        p = PoolManager(retries=100)
        merged = p._merge_pool_kwargs({"invalid_key": None})
        assert p.connection_pool_kw == merged

    def test_pool_manager_no_url_absolute_form(self) -> None:
        """Valides we won't send a request with absolute form without a proxy"""
        p = PoolManager()
        assert p._proxy_requires_url_absolute_form(Url("http://example.com")) is False
        assert p._proxy_requires_url_absolute_form(Url("https://example.com")) is False

    @pytest.mark.parametrize(
        "input_blocksize,expected_blocksize",
        [
            (_DEFAULT_BLOCKSIZE, _DEFAULT_BLOCKSIZE),
            (None, _DEFAULT_BLOCKSIZE),
            (8192, 8192),
        ],
    )
    def test_poolmanager_blocksize(
        self, input_blocksize: int, expected_blocksize: int
    ) -> None:
        """Assert PoolManager sets blocksize properly"""
        p = PoolManager()

        pool_blocksize = p.connection_from_url(
            "http://example.com", {"blocksize": input_blocksize}
        )
        assert pool_blocksize.conn_kw["blocksize"] == expected_blocksize
        assert pool_blocksize._get_conn().blocksize == expected_blocksize

    @pytest.mark.parametrize(
        "url",
        [
            "[a::b%zone]",
            "[a::b%25zone]",
            "http://[a::b%zone]",
            "http://[a::b%25zone]",
        ],
    )
    @patch("urllib3.util.connection.create_connection")
    def test_e2e_connect_to_ipv6_scoped(
        self, create_connection: MagicMock, url: str
    ) -> None:
        """Checks that IPv6 scoped addresses are properly handled end-to-end.

        This is not strictly speaking a pool manager unit test - this test
        lives here in absence of a better code location for e2e/integration
        tests.
        """
        p = PoolManager()
        conn_pool = p.connection_from_url(url)
        conn = conn_pool._get_conn()
        conn.connect()

        assert create_connection.call_args[0][0] == ("a::b%zone", 80)

    @patch("urllib3.connection.ssl_wrap_socket")
    @patch("urllib3.util.connection.create_connection")
    def test_e2e_connect_to_ipv6_scoped_tls(
        self, create_connection: MagicMock, ssl_wrap_socket: MagicMock
    ) -> None:
        ssl_wrap_socket.return_value.selected_alpn_protocol.return_value = "http/1.1"
        p = PoolManager()
        conn_pool = p.connection_from_url(
            "https://[a::b%zone]", pool_kwargs={"assert_hostname": False}
        )
        conn = conn_pool._get_conn()
        conn.connect()

        assert ssl_wrap_socket.call_args[1]["server_hostname"] == "a::b"

    def test_connection_from_host_port_zero(self) -> None:
        p = PoolManager()
        pool = p.connection_from_host("example.com", port=0, scheme="http")
        assert pool.port == 0

    def test_thread_safety(self) -> None:
        pool_manager = PoolManager(num_pools=2)

        # thread 1 gets a pool for host x
        pool_1 = pool_manager.connection_from_url("http://host_x:80/")

        # thread 2 gets a pool for host y
        pool_2 = pool_manager.connection_from_url("http://host_y:80/")

        # thread 3 gets a pool for host z
        pool_3 = pool_manager.connection_from_url("http://host_z:80")

        # None of the pools should be closed, since all of them are referenced.
        assert pool_1.pool is not None
        assert pool_2.pool is not None
        assert pool_3.pool is not None

        conn_queue = pool_1.pool
        assert conn_queue.qsize() > 0

        # thread 1 stops.
        del pool_1
        gc.collect()

        # Connection should be closed, because reference to pool_1 is gone.
        assert conn_queue.qsize() == 0

    def test_default_key_normalizer_avoids_copying_request_context(self) -> None:
        class TrackingContext(dict[str, typing.Any]):
            def __init__(self, initial: dict[str, typing.Any]) -> None:
                super().__init__(initial)
                self.copy_calls = 0
                self.keys_calls = 0

            def copy(self) -> dict[str, typing.Any]:
                self.copy_calls += 1
                return super().copy()

            def keys(self) -> typing.Any:
                self.keys_calls += 1
                return super().keys()

        minimal_context = TrackingContext(
            {"scheme": "HTTPS", "host": "API.EXAMPLE.COM", "port": 443}
        )
        rich_context = TrackingContext(
            {
                "scheme": "HTTPS",
                "host": "FE80::1%ethA",
                "port": 443,
                "headers": {"User-Agent": "agent/1"},
                "_proxy_headers": {"Proxy-Authorization": "Basic abc"},
                "_socks_options": {"socks_version": "5"},
                "socket_options": [(1, 2, 3)],
                "blocksize": None,
            }
        )
        rich_snapshot = dict(rich_context)

        minimal_key = _default_key_normalizer(PoolKey, minimal_context)
        rich_key = _default_key_normalizer(PoolKey, rich_context)

        assert minimal_key.key_scheme == "https", "expected lowercased scheme"
        assert minimal_key.key_host == "api.example.com", "expected lowercased host"
        assert minimal_key.key_port == 443, "expected preserved port"
        assert (
            minimal_key.key_blocksize == _DEFAULT_BLOCKSIZE
        ), "expected default blocksize"
        assert (
            minimal_context.copy_calls == 0
        ), "expected 0 dict copies on 3-key fast path"
        assert (
            minimal_context.keys_calls == 0
        ), "expected 0 keys() calls on 3-key fast path"
        assert rich_key.key_host == "fe80::1%ethA", "expected preserved IPv6 zone case"
        assert rich_key.key_headers == frozenset({("User-Agent", "agent/1")})
        assert rich_key.key__proxy_headers == frozenset(
            {("Proxy-Authorization", "Basic abc")}
        )
        assert rich_key.key__socks_options == frozenset({("socks_version", "5")})
        assert isinstance(rich_key.key_socket_options, tuple)
        assert list(rich_key.key_socket_options) == [(1, 2, 3)]
        assert rich_key.key_blocksize == _DEFAULT_BLOCKSIZE
        assert dict(rich_context) == rich_snapshot, "expected caller context unmutated"
        assert (
            rich_context.copy_calls == 0
        ), "expected 0 dict copies on PoolKey fast path"
        assert (
            rich_context.keys_calls == 0
        ), "expected 0 keys() calls on PoolKey fast path"

    def test_default_key_normalizer_handles_edge_cases_and_fallbacks(self) -> None:
        class CustomPoolKey(typing.NamedTuple):
            key_scheme: str
            key_host: str
            key_port: int | None
            key_headers: frozenset[tuple[str, str]] | None
            key__proxy_headers: frozenset[tuple[str, str]] | None
            key__socks_options: frozenset[tuple[str, str]] | None
            key_socket_options: tuple[typing.Any, ...] | None
            key_blocksize: int | None

        two_key = _default_key_normalizer(
            PoolKey, {"scheme": "HTTP", "host": "Host%Foo"}
        )
        three_no_port = _default_key_normalizer(
            PoolKey,
            {"scheme": "http", "host": "example.com", "blocksize": 0},
        )
        custom_default_bs = _default_key_normalizer(
            typing.cast(type[PoolKey], CustomPoolKey),
            {
                "scheme": "HTTPS",
                "host": "FE80::1%ethB",
                "headers": {"A": "1"},
                "_proxy_headers": None,
                "socket_options": [(1, 2, 3)],
            },
        )
        custom_explicit_bs = _default_key_normalizer(
            typing.cast(type[PoolKey], CustomPoolKey),
            {
                "scheme": "http",
                "host": "example.com",
                "port": 8080,
                "blocksize": 8192,
            },
        )

        assert (
            two_key.key_host == "host%foo"
        ), "expected non-IPv6 percent host lowercased"
        assert two_key.key_port is None, "expected omitted port to default to None"
        assert (
            three_no_port.key_port is None
        ), "expected 3-key context without port handled"
        assert (
            three_no_port.key_blocksize == 0
        ), "expected explicit 0 blocksize preserved"
        assert isinstance(custom_default_bs, CustomPoolKey)
        assert custom_default_bs.key_host == "fe80::1%ethB"
        assert custom_default_bs.key_headers == frozenset({("A", "1")})
        assert custom_default_bs.key_socket_options == ((1, 2, 3),)
        assert custom_default_bs.key_blocksize == _DEFAULT_BLOCKSIZE
        assert custom_explicit_bs.key_blocksize == 8192

        with pytest.raises(TypeError, match="unexpected keyword argument"):
            _default_key_normalizer(
                PoolKey,
                {"scheme": "http", "host": "example.com", "unknown_option": True},
            )

    def test_connection_from_pool_key_bypasses_pools_get(self) -> None:
        class TrackingPools(RecentlyUsedContainer[PoolKey, HTTPConnectionPool]):
            def __init__(self, maxsize: int) -> None:
                super().__init__(maxsize)
                self.get_calls = 0

            def get(self, key: PoolKey, default: typing.Any = None) -> typing.Any:
                self.get_calls += 1
                return super().get(key, default)

        manager = PoolManager(num_pools=4)
        tracking_pools = TrackingPools(maxsize=4)
        manager.pools = tracking_pools

        first_pool = manager.connection_from_host("example.com", 443, scheme="https")
        second_pool = manager.connection_from_host("example.com", 443, scheme="https")

        assert first_pool is second_pool, "expected cached connection pool reuse"
        assert (
            tracking_pools.get_calls == 0
        ), f"expected 0 pools.get() calls, got {tracking_pools.get_calls}"
