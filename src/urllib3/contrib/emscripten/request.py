from __future__ import annotations

from dataclasses import dataclass, field

from ..._base_connection import _TYPE_BODY
from ...util.request import body_to_chunks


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
        # JavaScript can't read Python files and iterables, it would send
        # their string representation instead. Read them into memory first.
        if body is not None and not isinstance(body, (str, bytes)):
            chunks, _ = body_to_chunks(body, self.method, blocksize=16384)
            assert chunks is not None
            body = b"".join(
                chunk.encode("utf-8") if isinstance(chunk, str) else chunk
                for chunk in chunks
            )
        self.body = body
