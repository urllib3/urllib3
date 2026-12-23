from __future__ import annotations

import pytest

pytest.importorskip("js")

from urllib3.contrib.emscripten.request import filter_headers  # noqa: E402


def test_filter_headers_ignores_user_agent_case_insensitively() -> None:
    headers = {
        "User-Agent": "pip/26.3.1",
        "user-agent": "urllib3/2.8.0",
        "Content-Type": "application/json",
    }

    assert filter_headers(headers) == {"Content-Type": "application/json"}


def test_filter_headers_preserves_other_headers() -> None:
    headers = {"Accept": "application/json", "X-Request-ID": "abc"}

    assert filter_headers(headers) == headers
