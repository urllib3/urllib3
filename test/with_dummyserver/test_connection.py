from __future__ import annotations

import contextlib
import sys
import typing
from http.client import CannotSendRequest, ResponseNotReady
from unittest import mock

import pytest

from dummyserver.testcase import HypercornDummyServerTestCase as server
from urllib3 import HTTPConnectionPool
from urllib3.exceptions import ProtocolError
from urllib3.response import HTTPResponse

# See https://github.com/python/cpython/issues/146211
# Xfail only on Python versions where neither the stdlib nor urllib3's
# compatibility _tunnel implementation rejects invalid tunnel input.
_MISSING_TUNNEL_CONTROL_CHAR_FIX = (
    # 3.13 before 3.13.14 missing fix (no ported implementation for this version)
    (sys.version_info[:2] == (3, 13) and sys.version_info[2] < 14)
    # 3.14 before 3.14.5 missing fix (no ported implementation for this version)
    or (sys.version_info[:2] == (3, 14) and sys.version_info[2] < 5)
)


@pytest.fixture(
    params=[
        pytest.param({"http1": True, "http2": False}, id="http1-only"),
        pytest.param({"http1": False, "http2": True}, id="http2-only"),
    ]
)
def pool(request: pytest.FixtureRequest) -> typing.Generator[HTTPConnectionPool]:
    server.setup_class()

    with HTTPConnectionPool(server.host, server.port, **request.param) as pool:
        yield pool

    server.teardown_class()


@pytest.fixture()
def h11_pool(pool: HTTPConnectionPool) -> typing.Generator[HTTPConnectionPool]:
    if pool.conn_kw.get("http2"):
        pytest.skip(reason="HTTP/2 connection pool does not need to be tested")
    yield pool


@pytest.fixture()
def h2_pool(pool: HTTPConnectionPool) -> typing.Generator[HTTPConnectionPool]:
    if pool.conn_kw.get("http1"):
        pytest.skip(reason="HTTP/1.1 connection pool does not need to be tested")
    yield pool


def test_returns_urllib3_HTTPResponse(pool: HTTPConnectionPool) -> None:
    with contextlib.closing(pool._get_conn()) as conn:
        conn.request("GET", "/")
        response = conn.getresponse()
        assert isinstance(response, HTTPResponse)


@mock.patch("urllib3.connection.sys.audit")
def test_audit_event(audit_mock: mock.Mock, pool: HTTPConnectionPool) -> None:
    with contextlib.closing(pool._get_conn()) as conn:
        conn.request("GET", "/")
        audit_mock.assert_any_call("http.client.connect", conn, conn.host, conn.port)
        # Ensure the event is raised only once.
        connect_events = [
            call
            for call in audit_mock.mock_calls
            if call.args[0] == "http.client.connect"
        ]
        assert len(connect_events) == 1


def test_does_not_release_conn(pool: HTTPConnectionPool) -> None:
    with contextlib.closing(pool._get_conn()) as conn:
        conn.request("GET", "/")
        response = conn.getresponse()

        response.release_conn()
        assert pool.pool.qsize() == 0  # type: ignore[union-attr]


def test_releases_conn(pool: HTTPConnectionPool) -> None:
    with contextlib.closing(pool._get_conn()) as conn:
        conn.request("GET", "/")
        response = conn.getresponse()

        # If these variables are set by the pool
        # then the response can release the connection
        # back into the pool.
        response._pool = pool  # type: ignore[attr-defined]
        response._connection = conn  # type: ignore[attr-defined]

        response.release_conn()
        assert pool.pool.qsize() == 1  # type: ignore[union-attr]


def test_double_getresponse(pool: HTTPConnectionPool) -> None:
    with contextlib.closing(pool._get_conn()) as conn:
        conn.request("GET", "/")
        _ = conn.getresponse()

        # Calling getrepsonse() twice should cause an error
        with pytest.raises(ResponseNotReady):
            conn.getresponse()


def test_connection_state_properties(pool: HTTPConnectionPool) -> None:
    conn = pool._get_conn()

    assert conn.is_closed is True
    assert conn.is_connected is False
    assert conn.has_connected_to_proxy is False
    assert conn.is_verified is False
    assert conn.proxy_is_verified is None

    conn.connect()

    assert conn.is_closed is False
    assert conn.is_connected is True
    assert conn.has_connected_to_proxy is False
    assert conn.is_verified is False
    assert conn.proxy_is_verified is None

    conn.request("GET", "/")
    resp = conn.getresponse()
    assert resp.status == 200

    conn.close()

    assert conn.is_closed is True
    assert conn.is_connected is False
    assert conn.has_connected_to_proxy is False
    assert conn.is_verified is False
    assert conn.proxy_is_verified is None


def test_serial_streams(pool: HTTPConnectionPool) -> None:
    conn = pool._get_conn()
    assert conn.num_streams() == 0
    stream = conn.request("GET", "/")
    assert conn.num_streams() == 1
    assert not stream.is_closed()
    resp = conn.getresponse()
    assert conn.num_streams() == 0
    assert stream.is_closed()
    stream = conn.request("GET", "/", preload_content=False)
    assert conn.num_streams() == 1
    assert not stream.is_closed()
    resp = stream.getresponse()
    if stream.is_closed():
        assert conn.num_streams() == 0
    else:
        assert conn.num_streams() == 1
    resp.read()
    assert conn.num_streams() == 0
    assert stream.is_closed()
    conn.close()


def test_http1_stream_ownership(h11_pool: HTTPConnectionPool) -> None:
    with contextlib.closing(h11_pool._get_conn()) as conn:
        first = conn.request("GET", "/echo_uri/one")
        assert first.getresponse().data == b"/echo_uri/one?"

        second = conn.request("GET", "/echo_uri/two")
        assert not conn.is_stream_closed()
        # Both handles share ID 1. The first must stay closed.
        assert first.is_closed()
        first.close()

        # The second response is still unread. Rejecting a third
        # request must leave it available.
        with pytest.raises(CannotSendRequest):
            conn.request("GET", "/")
        assert second.getresponse().data == b"/echo_uri/two?"

        # Closing the active handle discards its unread response.
        active = conn.request("GET", "/")
        active.close()
        assert active.is_closed()
        assert conn.is_closed
        with pytest.raises(ResponseNotReady):
            conn.getresponse()


def test_putrequest_failure_preserves_pending_previous_response(
    pool: HTTPConnectionPool,
) -> None:
    with contextlib.closing(pool._get_conn()) as conn:
        conn.request("GET", "/echo_uri/first")
        with pytest.raises(ValueError, match="Method cannot contain"):
            conn.request("BAD METHOD", "/echo_uri/second")
        response = conn.getresponse()
        assert response.status == 200
        assert response.data == b"/echo_uri/first?"


def test_putheader_failure_leaves_no_pending_response(
    h11_pool: HTTPConnectionPool,
) -> None:
    with contextlib.closing(h11_pool._get_conn()) as conn:
        with (
            mock.patch.object(
                conn, "putheader", side_effect=ValueError("header error")
            ),
            pytest.raises(ValueError, match="header error"),
        ):
            conn.request("GET", "/")

        assert conn.num_streams() == 0
        with pytest.raises(ResponseNotReady):
            conn.getresponse()


def test_parallel_streams(h2_pool: HTTPConnectionPool) -> None:
    conn = h2_pool._get_conn()
    assert conn.num_streams() == 0
    stream1 = conn.request("GET", "/")
    assert conn.num_streams() == 1
    assert not stream1.is_closed()
    resp1 = conn.getresponse()
    assert resp1.status == 200
    assert conn.num_streams() == 0
    assert stream1.is_closed()
    stream2 = conn.request("GET", "/")
    assert conn.num_streams() == 1
    stream3 = conn.request("GET", "/", preload_content=False)
    assert conn.num_streams() == 2
    resp2 = stream2.getresponse()
    assert resp2.status == 200
    assert conn.num_streams() == 1
    assert conn.is_stream_closed(stream2)
    assert not conn.is_stream_closed(stream3)
    stream3.close()
    assert conn.num_streams() == 0
    assert stream2.is_closed()
    assert stream3.is_closed()
    stream4 = conn.request("GET", "/", preload_content=False)
    assert conn.num_streams() == 1
    assert not stream4.is_closed()
    resp4 = conn.getresponse(stream4)
    assert conn.num_streams() == 1
    assert not stream4.is_closed()
    resp4.read()
    assert conn.num_streams() == 0
    assert stream4.is_closed()
    conn.close()


def test_response_closes_after_eof(h2_pool: HTTPConnectionPool) -> None:
    conn = h2_pool._get_conn()
    stream = conn.request("GET", "/")
    resp = stream.getresponse()
    assert resp.closed
    assert stream.is_closed()
    assert stream.stream_id is None
    conn.close()


def test_response_after_connection_closed(pool: HTTPConnectionPool) -> None:
    conn = pool._get_conn()
    conn.request("GET", "/", preload_content=False)
    resp1 = conn.getresponse()
    conn.close()
    conn.request("POST", "/echo", body=b"foo", preload_content=False)
    resp2 = conn.getresponse()
    assert resp1.closed
    resp1.close()  # close anyway to make sure resp2 isn't affected
    with pytest.raises(
        ProtocolError, match="IncompleteRead.*0 bytes read, 13 more expected"
    ):
        resp1.read(1)
    assert not resp2.closed
    assert resp2.data == b"foo"
    resp2.close()
    conn.close()


def test_set_tunnel_is_reset(h11_pool: HTTPConnectionPool) -> None:
    conn = h11_pool._get_conn()

    assert conn.is_closed is True
    assert conn.is_connected is False
    assert conn.has_connected_to_proxy is False
    assert conn.is_verified is False
    assert conn.proxy_is_verified is None

    conn.set_tunnel(host="host", port=8080, scheme="http")

    assert conn._tunnel_host == "host"  # type: ignore[attr-defined]
    assert conn._tunnel_port == 8080  # type: ignore[attr-defined]
    assert conn._tunnel_scheme == "http"  # type: ignore[attr-defined]

    conn.close()

    assert conn._tunnel_host is None  # type: ignore[attr-defined]
    assert conn._tunnel_port is None  # type: ignore[attr-defined]
    assert conn._tunnel_scheme is None  # type: ignore[attr-defined]


def test_invalid_tunnel_scheme(h11_pool: HTTPConnectionPool) -> None:
    conn = h11_pool._get_conn()

    with pytest.raises(ValueError) as e:
        conn.set_tunnel(host="host", port=8080, scheme="socks")
    assert (
        str(e.value)
        == "Invalid proxy scheme for tunneling: 'socks', must be either 'http' or 'https'"
    )


@pytest.mark.parametrize(
    "name,value",
    [
        ("Invalid\r\nName", "ValidValue"),
        ("Invalid\rName", "ValidValue"),
        ("Invalid\nName", "ValidValue"),
        ("\r\nInvalidName", "ValidValue"),
        ("\rInvalidName", "ValidValue"),
        ("\nInvalidName", "ValidValue"),
        (" InvalidName", "ValidValue"),
        ("\tInvalidName", "ValidValue"),
        ("Invalid:Name", "ValidValue"),
        (":InvalidName", "ValidValue"),
        ("ValidName", "Invalid\r\nValue"),
        ("ValidName", "Invalid\rValue"),
        ("ValidName", "Invalid\nValue"),
        ("ValidName", "InvalidValue\r\n"),
        ("ValidName", "InvalidValue\r"),
        ("ValidName", "InvalidValue\n"),
    ],
)
@pytest.mark.xfail(
    _MISSING_TUNNEL_CONTROL_CHAR_FIX,
    reason="Control characters in tunnel headers not rejected in older Python versions",
)
def test_invalid_tunnel_headers(
    h11_pool: HTTPConnectionPool, name: str, value: str
) -> None:
    conn = h11_pool._get_conn()
    conn.set_tunnel("tunnel", headers={name: value})
    with pytest.raises(ValueError, match="Invalid header"):
        conn.connect()
    conn.close()


@pytest.mark.parametrize(
    "tunnel_host",
    [
        "invalid\r.host",
        "\ninvalid.host",
        "invalid.host\r\n",
        "invalid.host\x00",
        "invalid host",
    ],
)
@pytest.mark.xfail(
    _MISSING_TUNNEL_CONTROL_CHAR_FIX,
    reason="Control characters in tunnel host not rejected in older Python versions",
)
def test_invalid_tunnel_host(h11_pool: HTTPConnectionPool, tunnel_host: str) -> None:
    conn = h11_pool._get_conn()
    conn.set_tunnel(tunnel_host)
    with pytest.raises(
        ValueError, match="Tunnel host can't contain control characters"
    ):
        conn.connect()
    conn.close()


def test_response_after_drain_conn(pool: HTTPConnectionPool) -> None:
    """
    Test that a connection can be reused after calling `drain_conn` on
    an unread response.
    """
    conn = pool._get_conn()

    conn.request("GET", "/", preload_content=False)
    response = conn.getresponse()
    assert response.status == 200
    response.drain_conn()

    conn.request("GET", "/", preload_content=False)
    response = conn.getresponse()
    assert response.status == 200

    conn.close()
