from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image

from imgvault.config import DeltaLimits
from imgvault.core.container import (
    HEADER_SIZE,
    DeltaError,
    build_container,
    container_bytes,
    parse_header,
    pixel_digest,
    read_container,
    reconstruct,
)
from imgvault.core.hashing import decode_pixels, sha256_file, thumbnail_bytes
from imgvault.core.models import DeltaResult, MaterializeResult
from imgvault.paths import (
    atomic_move,
    atomic_write_bytes,
    ensure_dir,
    extended_path,
    make_temp_file,
    remove_file,
    set_mtime,
)

DELTA_SUFFIX = ".delta.json"
ALIAS_SUFFIX = ".alias.json"
BLOB_DIR = ".imgvault/blobs"
SIDECAR_ESTIMATE = 1024


def new_token() -> str:
    return uuid.uuid4().hex


def blob_rel_path(token: str) -> str:
    return f"{BLOB_DIR}/{token[:2]}/{token}.ivd"


def sidecar_rel_path_for(asset_rel_path: str) -> str:
    return f"{asset_rel_path}{DELTA_SUFFIX}"


def alias_rel_path_for(asset_rel_path: str) -> str:
    return f"{asset_rel_path}{ALIAS_SUFFIX}"


def _probe_webp(path: str) -> tuple[str, tuple[int, int]]:
    with Image.open(extended_path(path)) as image:
        mode = "RGBA" if "A" in image.getbands() else "RGB"
        return mode, image.size


def _fail(code: str, detail: str = "") -> DeltaResult:
    return DeltaResult(ok=False, reason_code=code, reason_detail=detail)


def build_delta(
    base_webp: str,
    target_webp: str,
    target_webp_size: int,
    blob_path: str,
    *,
    limits: DeltaLimits | None = None,
    ratio: float = 0.90,
    min_saving: int = 4096,
    sidecar_bytes: int = SIDECAR_ESTIMATE,
    level: int = 9,
) -> DeltaResult:
    limits = limits or DeltaLimits()
    wrote = False
    try:
        target_mode, target_size = _probe_webp(target_webp)
        base_mode, base_size = _probe_webp(base_webp)
        if base_mode != target_mode or base_size != target_size:
            return _fail(
                "different_geometry",
                f"{base_mode}:{base_size} != {target_mode}:{target_size}",
            )
        width, height = target_size
        if width * height > limits.max_pixels:
            return _fail("too_many_pixels", f"{width}x{height} > {limits.max_pixels}")

        base_array = np.asarray(decode_pixels(base_webp, target_mode))
        target_array = np.asarray(decode_pixels(target_webp, target_mode))
        if base_array.shape != target_array.shape:
            return _fail("shape_mismatch", f"{base_array.shape} != {target_array.shape}")

        header, payload = build_container(base_array, target_array, level=level)
        data = container_bytes(header, payload)
        container_size = len(data)
        effective = container_size + max(0, int(sidecar_bytes))
        saving = int(target_webp_size) - effective
        if effective > int(target_webp_size * ratio) or saving < min_saving:
            return _fail(
                "not_beneficial",
                f"container={container_size} sidecar={sidecar_bytes} target={target_webp_size}",
            )

        ensure_dir(Path(blob_path).parent)
        atomic_write_bytes(blob_path, data)
        wrote = True

        stored_header, stored_payload = read_container(blob_path)
        if stored_header.target_pixel_digest != header.target_pixel_digest:
            raise DeltaError("header_mismatch", "stored header differs")
        restored = reconstruct(base_array, stored_header, stored_payload)
        if pixel_digest(restored) != stored_header.target_pixel_digest:
            raise DeltaError("verify_failed", "reconstructed pixels differ")

        preview = thumbnail_bytes(Image.fromarray(target_array))
        return DeltaResult(
            ok=True,
            blob_path=blob_path,
            container_size=container_size,
            header_size=HEADER_SIZE,
            payload_size=len(payload),
            width=width,
            height=height,
            channels=header.channels,
            base_pixel_hash=header.base_pixel_hash,
            target_pixel_hash=header.target_pixel_hash,
            blob_sha256=sha256_file(blob_path),
            thumb_bytes=preview,
        )
    except DeltaError as exc:
        if wrote:
            remove_file(blob_path)
        return _fail(exc.code, exc.detail)
    except (OSError, MemoryError, ValueError) as exc:
        if wrote:
            remove_file(blob_path)
        return _fail("delta_failed", str(exc))


def verify_delta(
    base_webp: str,
    blob_path: str,
    expected_target_hash: str = "",
    expected_blob_sha256: str = "",
    verify_blob_hash: bool = False,
) -> tuple[bool, str]:
    try:
        header, payload = read_container(blob_path)
    except FileNotFoundError:
        return False, "blob_missing"
    except DeltaError as exc:
        return False, exc.code
    except OSError as exc:
        return False, f"blob_unreadable: {exc}"

    if expected_target_hash and header.target_pixel_hash != expected_target_hash:
        return False, "target_hash_mismatch"
    if verify_blob_hash and expected_blob_sha256:
        try:
            if sha256_file(blob_path) != expected_blob_sha256:
                return False, "blob_sha_mismatch"
        except OSError as exc:
            return False, f"blob_unreadable: {exc}"

    try:
        base_mode, base_size = _probe_webp(base_webp)
        if base_mode != header.mode or base_size != (header.width, header.height):
            return False, "base_mismatch"
        base_array = np.asarray(decode_pixels(base_webp, header.mode))
        restored = reconstruct(base_array, header, payload)
    except (OSError, DeltaError, ValueError) as exc:
        return False, f"reconstruct_failed: {exc}"

    if pixel_digest(restored) != header.target_pixel_digest:
        return False, "pixel_hash_mismatch"
    return True, ""


def _materialize_fail(code: str, detail: str = "") -> MaterializeResult:
    return MaterializeResult(ok=False, reason_code=code, reason_detail=detail)


def materialize_delta(
    base_webp: str,
    blob_path: str,
    dest_webp: str,
    *,
    icc_path: str = "",
    mtime_ns: int = 0,
    expected_pixel_hash: str = "",
) -> MaterializeResult:
    try:
        header, payload = read_container(blob_path)
    except FileNotFoundError:
        return _materialize_fail("blob_missing")
    except DeltaError as exc:
        return _materialize_fail(exc.code, exc.detail)
    except OSError as exc:
        return _materialize_fail("blob_unreadable", str(exc))

    try:
        base_mode, base_size = _probe_webp(base_webp)
        if base_mode != header.mode or base_size != (header.width, header.height):
            return _materialize_fail("base_mismatch")
        base_array = np.asarray(decode_pixels(base_webp, header.mode))
        restored = reconstruct(base_array, header, payload)
    except (OSError, DeltaError, ValueError) as exc:
        return _materialize_fail("reconstruct_failed", str(exc))

    digest = pixel_digest(restored)
    if digest != header.target_pixel_digest:
        return _materialize_fail("pixel_hash_mismatch")
    if expected_pixel_hash and digest.hex() != expected_pixel_hash:
        return _materialize_fail("expected_hash_mismatch")

    image = Image.fromarray(restored)
    temp_path = str(make_temp_file(Path(dest_webp).parent, ".materialize.webp"))
    try:
        save_kwargs: dict = {
            "format": "WEBP",
            "lossless": True,
            "quality": 100,
            "method": 4,
            "exact": True,
        }
        if icc_path and os.path.exists(extended_path(icc_path)):
            with open(extended_path(icc_path), "rb") as handle:
                save_kwargs["icc_profile"] = handle.read()
        image.save(extended_path(temp_path), **save_kwargs)

        with Image.open(extended_path(temp_path)) as check:
            check.load()
            if check.size != (header.width, header.height):
                return _materialize_fail(
                    "dimension_mismatch", f"{check.size} != {(header.width, header.height)}"
                )
            saved_array = np.asarray(check.convert(header.mode))
        if pixel_digest(saved_array) != digest:
            return _materialize_fail("lossless_verify_failed")

        atomic_move(temp_path, dest_webp)
        set_mtime(dest_webp, mtime_ns)
        return MaterializeResult(
            ok=True,
            file_sha256=sha256_file(dest_webp),
            size=os.path.getsize(extended_path(dest_webp)),
            pixel_hash=digest.hex(),
        )
    except (OSError, ValueError) as exc:
        return _materialize_fail("materialize_failed", str(exc))
    finally:
        remove_file(temp_path)


def build_sidecar(
    *,
    asset_rel_path: str,
    base_rel_path: str,
    blob_rel_path_value: str,
    result: DeltaResult,
    source_rel_path: str,
    source_mtime_ns: int,
) -> dict:
    return {
        "format": "imgvault-delta",
        "version": 1,
        "asset": asset_rel_path,
        "base": base_rel_path,
        "blob": blob_rel_path_value,
        "width": result.width,
        "height": result.height,
        "channels": result.channels,
        "base_pixel_hash": result.base_pixel_hash,
        "target_pixel_hash": result.target_pixel_hash,
        "blob_sha256": result.blob_sha256,
        "container_size": result.container_size,
        "payload_size": result.payload_size,
        "unpacked_size": result.width * result.height * result.channels,
        "source": source_rel_path,
        "source_mtime_ns": int(source_mtime_ns),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "restore": "由 ImgVault 从底图与残差无损展开；请勿单独移动或删除 .imgvault",
    }


def sidecar_bytes(document: dict) -> bytes:
    return json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8")


def write_sidecar(path: str, document: dict) -> int:
    data = sidecar_bytes(document)
    atomic_write_bytes(path, data)
    return len(data)


def read_sidecar(path: str) -> dict:
    with open(extended_path(path), "rb") as handle:
        return json.loads(handle.read().decode("utf-8"))


def discard_delta_files(blob_path: str = "", sidecar_path: str = "") -> None:
    if sidecar_path:
        remove_file(sidecar_path)
    if blob_path:
        remove_file(blob_path)
