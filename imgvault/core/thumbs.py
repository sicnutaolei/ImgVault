from __future__ import annotations

from pathlib import Path

from imgvault.paths import atomic_write_bytes


def write_thumbnail(path: str | Path, data: bytes | None) -> str | None:
    if not data:
        return None
    atomic_write_bytes(path, data)
    return str(path)
