from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..._base_connection import _TYPE_BODY

if TYPE_CHECKING:
    from collections.abc import Mapping


"""
There are some headers that trigger unintended CORS preflight requests.
See also https://github.com/koenvo/pyodide-http/issues/22
"""
HEADERS_TO_IGNORE = ("user-agent",)


def filter_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Drop headers that would trigger a CORS preflight, case-insensitively."""
    return {
        name: value
        for name, value in headers.items()
        if name.lower() not in HEADERS_TO_IGNORE
    }


@dataclass
class EmscriptenRequest:
    method: str
    url: str
    params: dict[str, str] | None = None
    body: _TYPE_BODY | None = None
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float = 0
    decode_content: bool = True

    def set_header(self, name: str, value: str) -> None:
        self.headers[name.capitalize()] = value

    def set_body(self, body: _TYPE_BODY | None) -> None:
        self.body = body
