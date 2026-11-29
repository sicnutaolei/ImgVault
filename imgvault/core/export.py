from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from imgvault.core.delta import materialize_delta
from imgvault.core.repository import Repository
from imgvault.core.verify import verify_asset
from imgvault.paths import ensure_dir, extended_path, remove_file


@dataclass(slots=True)
class ExportResult:
    ok: bool
    path: str = ""
    size: int = 0
    reason_code: str = ""
    reason_detail: str = ""


def _fail(code: str, detail: str = "") -> ExportResult:
    return ExportResult(ok=False, reason_code=code, reason_detail=detail)


def export_asset(
    repo: Repository,
    compressed_dir: str | os.PathLike[str],
    asset_id: int,
    dest_path: str | os.PathLike[str],
) -> ExportResult:
    asset = repo.get_asset(asset_id)
    if asset is None:
        return _fail("asset_missing")
    dest = Path(os.path.abspath(os.fspath(dest_path)))
    if dest.suffix.lower() != ".webp":
        dest = dest.with_suffix(".webp")
    ensure_dir(dest.parent)
    root = Path(compressed_dir)

    ok, code = verify_asset(repo, compressed_dir, asset_id)
    if not ok:
        return _fail(f"verify_{code}")

    if asset.kind == "delta":
        if asset.base_asset_id is None:
            return _fail("base_missing")
        base = repo.get_asset(asset.base_asset_id)
        if base is None:
            return _fail("base_missing")
        if not asset.delta_blob:
            return _fail("blob_missing")
        result = materialize_delta(
            str(root / base.rel_path),
            str(root / asset.delta_blob),
            str(dest),
            icc_path=asset.icc_path or "",
            mtime_ns=asset.source_mtime_ns,
            expected_pixel_hash=asset.pixel_hash,
        )
        if not result.ok:
            return _fail(result.reason_code, result.reason_detail)
        return ExportResult(ok=True, path=str(dest), size=result.size)

    source = root / asset.rel_path
    if not source.is_file():
        return _fail("asset_file_missing")
    temp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.part")
    try:
        with open(extended_path(source), "rb") as reader, open(
            extended_path(temp), "wb"
        ) as writer:
            while True:
                chunk = reader.read(1024 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(extended_path(temp), extended_path(dest))
    except OSError as exc:
        return _fail("copy_failed", str(exc))
    finally:
        remove_file(temp)
    try:
        size = os.path.getsize(extended_path(dest))
    except OSError:
        size = 0
    return ExportResult(ok=True, path=str(dest), size=size)


def remove_asset(
    repo: Repository,
    compressed_dir: str | os.PathLike[str],
    asset_id: int,
) -> ExportResult:
    asset = repo.get_asset(asset_id)
    if asset is None:
        return _fail("asset_missing")
    if repo.count_dependents(asset_id) > 0:
        return _fail("has_dependents", "该底图仍被差异条目依赖，请先展开全部依赖")
    root = Path(compressed_dir)
    targets: list[Path] = [root / asset.rel_path]
    if asset.delta_blob:
        targets.append(root / asset.delta_blob)
    if asset.sidecar_rel_path:
        targets.append(root / asset.sidecar_rel_path)
    if asset.thumb_path:
        targets.append(Path(asset.thumb_path))
    if asset.icc_path:
        targets.append(Path(asset.icc_path))
    for marker in repo.alias_markers(asset_id):
        targets.append(root / marker)

    errors: list[str] = []
    for target in targets:
        try:
            remove_file(target)
        except OSError as exc:
            errors.append(f"{target.name}: {exc}")

    repo.detach_asset_sources(asset_id, "asset_removed")
    repo.delete_asset(asset_id)
    repo.flush()
    if errors:
        return _fail("partial_remove", "; ".join(errors[:5]))
    return ExportResult(ok=True, path=asset.rel_path)
