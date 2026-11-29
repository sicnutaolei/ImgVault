from __future__ import annotations

import os

from imgvault.core.delta import materialize_delta, read_sidecar
from imgvault.core.models import AssetRow, MaterializeResult
from imgvault.core.repository import Repository
from imgvault.paths import ensure_dir, remove_file

from pathlib import Path


def _fail(code: str, detail: str = "") -> MaterializeResult:
    return MaterializeResult(ok=False, reason_code=code, reason_detail=detail)


def materialize_asset(
    repo: Repository,
    compressed_dir: str | os.PathLike[str],
    asset_id: int,
) -> MaterializeResult:
    asset = repo.get_asset(asset_id)
    if asset is None:
        return _fail("asset_missing")
    if asset.kind != "delta":
        return _fail("not_delta")
    if repo.count_dependents(asset_id) > 0:
        return _fail("has_dependents", "该图片仍被其他差异条目依赖")
    if asset.base_asset_id is None:
        return _fail("base_missing")
    base = repo.get_asset(asset.base_asset_id)
    if base is None:
        return _fail("base_missing")
    if not asset.delta_blob or not asset.sidecar_rel_path:
        return _fail("delta_metadata_missing")

    root = Path(compressed_dir)
    base_path = root / base.rel_path
    blob_path = root / asset.delta_blob
    sidecar_path = root / asset.sidecar_rel_path
    dest_path = root / asset.rel_path
    if not blob_path.is_file():
        return _fail("blob_missing")
    if not sidecar_path.is_file():
        return _fail("sidecar_missing")
    try:
        sidecar = read_sidecar(str(sidecar_path))
    except (OSError, ValueError) as exc:
        return _fail("sidecar_unreadable", str(exc))
    if sidecar.get("target_pixel_hash") != asset.pixel_hash:
        return _fail("sidecar_hash_mismatch")

    ensure_dir(dest_path.parent)
    result = materialize_delta(
        str(base_path),
        str(blob_path),
        str(dest_path),
        icc_path=asset.icc_path or "",
        mtime_ns=asset.source_mtime_ns,
        expected_pixel_hash=asset.pixel_hash,
    )
    if not result.ok:
        return result

    repo.materialize_asset(
        asset.id,
        file_sha256=result.file_sha256,
        size=result.size,
        pixel_hash=result.pixel_hash,
    )
    repo.flush()
    remove_file(blob_path)
    remove_file(sidecar_path)
    return result


def materialize_group(
    repo: Repository,
    compressed_dir: str | os.PathLike[str],
    group_id: int,
) -> list[MaterializeResult]:
    results: list[MaterializeResult] = []
    for asset in repo.get_group_members(group_id):
        if asset.kind == "delta":
            results.append(materialize_asset(repo, compressed_dir, asset.id))
    return results


def materializable(asset: AssetRow) -> bool:
    return asset.kind == "delta"
