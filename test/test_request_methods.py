from __future__ import annotations

import typing

import pytest

from urllib3._request_methods import RequestMethods
from urllib3.response import BaseHTTPResponse


class _CapturingRequestMethods(RequestMethods):
    def __init__(self) -> None:
        super().__init__()
        self.url: str | None = None

    def urlopen(  # type: ignore[override]
        self, method: str, url: str, **kw: typing.Any
    ) -> BaseHTTPResponse:
        self.url = url
        return typing.cast(BaseHTTPResponse, None)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://example.com/search",
            "https://example.com/search?page=2",
        ),
        (
            "https://example.com/search?q=python",
            "https://example.com/search?q=python&page=2",
        ),
        (
            "https://example.com/search?",
            "https://example.com/search?page=2",
        ),
        (
            "https://example.com/search?q=python&",
            "https://example.com/search?q=python&page=2",
        ),
        (
            "https://example.com/search#results",
            "https://example.com/search?page=2#results",
        ),
        (
            "https://example.com/search?q=python#results",
            "https://example.com/search?q=python&page=2#results",
        ),
        (
            "https://example.com/search#results?x=1",
            "https://example.com/search?page=2#results?x=1",
        ),
    ],
)
def test_request_encode_url_merges_fields_with_existing_url(
    url: str, expected: str
) -> None:
    request_methods = _CapturingRequestMethods()

    request_methods.request_encode_url("GET", url, fields={"page": "2"})

    assert request_methods.url == expected
