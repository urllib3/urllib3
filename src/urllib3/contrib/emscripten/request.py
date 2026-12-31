from __future__ import annotations

from dataclasses import dataclass, field

from ..._base_connection import _TYPE_BODY


@dataclass
class EmscriptenRequest:
    method: str
    url: str
    params: dict[str, str] | None = None
    body: _TYPE_BODY | None = None
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float = 0
    decode_content: bool = True

    def add_header(self, name: str, value: str) -> None:
        name = name.capitalize()
        if name in self.headers:
            # JavaScript gets one value per name, so join repeated headers.
            value = f"{self.headers[name]}, {value}"
        self.headers[name] = value

    def set_body(self, body: _TYPE_BODY | None) -> None:
        self.body = body
