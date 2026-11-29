from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from imgvault.core.delta import read_sidecar, verify_delta
from imgvault.core.hashing import pixel_hash_image, sha256_file
from imgvault.core.models import AssetRow, SourceRow
from imgvault.core.repository import Repository
from imgvault.paths import extended_path


def verify_asset(
    repo: Repository,
    compressed_dir: str | os.PathLike[str],
    asset_id: int,
    memo: dict[int, tuple[bool, str]] | None = None,
    visiting: set[int] | None = None,
) -> tuple[bool, str]:
    memo = memo if memo is not None else {}
    if asset_id in memo:
        return memo[asset_id]
    visiting = visiting if visiting is not None else set()
    if asset_id in visiting:
        return False, "dependency_cycle"
    visiting.add(asset_id)
    try:
        result = _verify_asset_inner(repo, compressed_dir, asset_id, memo, visiting)
    finally:
        visiting.discard(asset_id)
    memo[asset_id] = result
    return result


def _verify_asset_inner(
    repo: Repository,
    compressed_dir: str | os.PathLike[str],
    asset_id: int,
    memo: dict[int, tuple[bool, str]],
    visiting: set[int],
) -> tuple[bool, str]:
    asset = repo.get_asset(asset_id)
    if asset is None:
        return False, "asset_missing"
    if asset.kind == "delta":
        return _verify_delta_asset(repo, compressed_dir, asset, memo, visiting)
    return _verify_full_asset(compressed_dir, asset)


def _verify_full_asset(
    compressed_dir: str | os.PathLike[str], asset: AssetRow
) -> tuple[bool, str]:
    path = Path(compressed_dir) / asset.rel_path
    if not path.is_file():
        return False, "asset_file_missing"
    try:
        if asset.file_sha256 and sha256_file(path) != asset.file_sha256:
            return False, "asset_sha_mismatch"
        with Image.open(extended_path(path)) as image:
            image.load()
            if (image.width, image.height) != (asset.width, asset.height):
                return False, "asset_dimensions"
            if asset.pixel_hash and pixel_hash_image(image) != asset.pixel_hash:
                return False, "asset_pixel_mismatch"
    except (OSError, UnidentifiedImageError) as exc:
        return False, f"asset_decode_failed: {exc}"
    return True, ""


def _verify_delta_asset(
    repo: Repository,
    compressed_dir: str | os.PathLike[str],
    asset: AssetRow,
    memo: dict[int, tuple[bool, str]],
    visiting: set[int],
) -> tuple[bool, str]:
    if not asset.delta_blob or not asset.sidecar_rel_path:
        return False, "delta_metadata_missing"
    if asset.base_asset_id is None:
        return False, "delta_base_missing"
    base = repo.get_asset(asset.base_asset_id)
    if base is None:
        return False, "delta_base_missing"
    base_ok, base_code = verify_asset(repo, compressed_dir, base.id, memo, visiting)
    if not base_ok:
        return False, f"base_{base_code}"

    root = Path(compressed_dir)
    sidecar_path = root / asset.sidecar_rel_path
    blob_path = root / asset.delta_blob
    if not sidecar_path.is_file():
        return False, "sidecar_missing"
    try:
        sidecar = read_sidecar(str(sidecar_path))
    except (OSError, ValueError) as exc:
        return False, f"sidecar_unreadable: {exc}"
    if sidecar.get("blob") != asset.delta_blob:
        return False, "sidecar_blob_mismatch"
    if sidecar.get("target_pixel_hash") != asset.pixel_hash:
        return False, "sidecar_hash_mismatch"

    ok, code = verify_delta(
        str(root / base.rel_path),
        str(blob_path),
        expected_target_hash=asset.pixel_hash,
        expected_blob_sha256=asset.delta_sha256,
        verify_blob_hash=True,
    )
    if not ok:
        return False, code
    return True, ""


def verify_source(source: SourceRow, require_hash: bool = True) -> tuple[bool, str]:
    path = Path(source.abs_path)
    if not path.is_file():
        return False, "source_missing"
    try:
        if os.path.getsize(extended_path(path)) != source.size:
            return False, "source_size_changed"
    except OSError as exc:
        return False, f"source_unreadable: {exc}"
    if require_hash:
        if not source.sha256:
            return False, "source_hash_missing"
        try:
            if sha256_file(path) != source.sha256:
                return False, "source_sha_changed"
        except OSError as exc:
            return False, f"source_unreadable: {exc}"
    return True, ""
