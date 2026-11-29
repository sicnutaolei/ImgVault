from __future__ import annotations

import os
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from imgvault.core.hashing import thumbnail_bytes
from imgvault.core.repository import Repository
from imgvault.paths import (
    atomic_write_bytes,
    compressed_root,
    extended_path,
    vault_subdir,
)


def write_thumbnail(path: str | Path, data: bytes | None) -> str | None:
    if not data:
        return None
    atomic_write_bytes(path, data)
    return str(path)


@dataclass(slots=True)
class ThumbBackfillResult:
    scanned: int = 0
    repaired: int = 0
    skipped_delta: int = 0
    missing_file: int = 0
    failed: int = 0
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)


def backfill_thumbnails(
    repo: Repository,
    source_root: str | os.PathLike[str],
    *,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: threading.Event | None = None,
) -> ThumbBackfillResult:
    result = ThumbBackfillResult()
    assets = repo.get_all_assets()
    total = len(assets)
    root = Path(source_root)
    compressed = compressed_root(root)
    thumb_root = vault_subdir(root, "thumbs")

    for index, asset in enumerate(assets, 1):
        if cancel is not None and cancel.is_set():
            result.cancelled = True
            break
        result.scanned += 1

        existing = asset.thumb_path or ""
        if existing and os.path.isfile(extended_path(existing)):
            try:
                if os.path.getsize(extended_path(existing)) > 0:
                    continue
            except OSError:
                pass

        if asset.kind == "delta":
            result.skipped_delta += 1
            if progress is not None:
                progress(index, total, asset.rel_path)
            continue

        source = compressed / asset.rel_path
        if not source.is_file():
            result.missing_file += 1
            if progress is not None:
                progress(index, total, asset.rel_path)
            continue

        try:
            with Image.open(extended_path(source)) as image:
                image.load()
                data = thumbnail_bytes(image)
            token = uuid.uuid4().hex
            destination = thumb_root / token[:2] / f"{token}.jpg"
            atomic_write_bytes(destination, data)
            repo.set_asset_thumb(asset.id, str(destination))
            result.repaired += 1
        except Exception as exc:
            result.failed += 1
            if len(result.errors) < 20:
                result.errors.append(f"{asset.rel_path}: {exc}")

        if progress is not None:
            progress(index, total, asset.rel_path)

    repo.flush()
    return result