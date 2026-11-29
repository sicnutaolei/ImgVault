from __future__ import annotations

import os
import uuid
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from imgvault.config import PipelineConfig
from imgvault.core.hashing import (
    dhash,
    hash_to_hex,
    phash,
    pixel_hash_image,
    sha256_file,
    thumbnail_bytes,
)
from imgvault.core.metadata import ImageRejected, prepare_image
from imgvault.core.models import CompressResult, ScanItem
from imgvault.core.policy import FAILED_EXTENSIONS
from imgvault.paths import extended_path, make_temp_file, remove_file


def _failed(item: ScanItem, code: str, detail: str = "") -> CompressResult:
    return CompressResult(
        item=item,
        status="failed",
        reason_code=code,
        reason_detail=detail,
    )


def _skipped(item: ScanItem, code: str, detail: str = "") -> CompressResult:
    return CompressResult(
        item=item,
        status="skipped",
        reason_code=code,
        reason_detail=detail,
    )


def _rejected(item: ScanItem, exc: ImageRejected) -> CompressResult:
    if exc.status == "failed":
        return _failed(item, exc.reason_code or "unidentified", exc.detail)
    return _skipped(item, exc.reason_code, exc.detail)


def compress_file(
    item: ScanItem,
    config: PipelineConfig,
    staging_dir: str,
) -> CompressResult:
    if Path(item.abs_path).suffix.lower() in FAILED_EXTENSIONS:
        return _failed(item, "heic_unsupported", "HEIC/HEIF decoding is not supported")
    if item.size > config.max_file_bytes:
        return _failed(item, "file_too_large", str(item.size))

    temp_path = ""
    icc_path = ""
    prepared = None
    keep_staging = False
    try:
        source_sha = sha256_file(item.abs_path)
        try:
            prepared = prepare_image(item.abs_path, config)
        except ImageRejected as exc:
            return _rejected(item, exc)
        except Exception as exc:
            return _failed(item, "decode_failed", str(exc))

        token = uuid.uuid4().hex
        temp_path = str(make_temp_file(staging_dir, f".{token}.webp"))
        save_kwargs: dict = {
            "format": "WEBP",
            "quality": config.quality,
            "method": config.method,
            "alpha_quality": 100,
        }
        if prepared.icc_profile:
            save_kwargs["icc_profile"] = prepared.icc_profile
        prepared.image.save(extended_path(temp_path), **save_kwargs)

        output_size = os.path.getsize(extended_path(temp_path))
        if output_size <= 0:
            return _failed(item, "empty_output")
        if output_size >= item.size:
            return _skipped(item, "not_smaller", f"{output_size} >= {item.size}")
        try:
            with Image.open(extended_path(temp_path)) as decoded:
                decoded.load()
                if decoded.size != (prepared.width, prepared.height):
                    return _failed(
                        item,
                        "dimension_mismatch",
                        f"{decoded.size} != {(prepared.width, prepared.height)}",
                    )
                if decoded.info.get("exif"):
                    return _failed(item, "exif_not_stripped")
                if prepared.icc_profile and not decoded.info.get("icc_profile"):
                    return _failed(item, "icc_missing")
                pixel_hash = pixel_hash_image(decoded)
                decoded_alpha = "A" in decoded.getbands()
                phash_hex = hash_to_hex(phash(decoded))
                dhash_hex = hash_to_hex(dhash(decoded))
                thumb = b""
                if config.generate_thumbnails:
                    try:
                        thumb = thumbnail_bytes(decoded)
                    except Exception:
                        thumb = b""
                file_hash = sha256_file(temp_path)
        except (OSError, UnidentifiedImageError) as exc:
            return _failed(item, "verify_failed", str(exc))

        if prepared.icc_profile:
            icc_path = str(make_temp_file(staging_dir, f".{token}.icc"))
            with open(extended_path(icc_path), "wb") as handle:
                handle.write(prepared.icc_profile)

        keep_staging = True
        return CompressResult(
            item=item,
            status="success",
            temp_path=temp_path,
            icc_temp_path=icc_path,
            width=prepared.width,
            height=prepared.height,
            has_alpha=decoded_alpha,
            output_size=output_size,
            file_sha256=file_hash,
            pixel_hash=pixel_hash,
            phash_hex=phash_hex,
            dhash_hex=dhash_hex,
            source_sha256=source_sha,
            thumb_bytes=thumb,
        )
    except ImageRejected as exc:
        return _rejected(item, exc)
    except Exception as exc:
        return _failed(item, "encode_failed", str(exc))
    finally:
        if not keep_staging:
            remove_file(temp_path)
            remove_file(icc_path)
        if prepared is not None:
            try:
                prepared.image.close()
            except Exception:
                pass
