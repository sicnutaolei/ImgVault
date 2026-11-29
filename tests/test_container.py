from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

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
from imgvault.core.delta import build_delta, materialize_delta, verify_delta


def _write_webp(path, array: np.ndarray, lossless: bool = True) -> str:
    Image.fromarray(array).save(path, format="WEBP", lossless=lossless, quality=100)
    return str(path)


def test_modular_residual_roundtrip_covers_all_byte_values() -> None:
    base = np.zeros((16, 16, 3), dtype=np.uint8)
    target = (np.arange(16 * 16 * 3, dtype=np.uint16) % 256).astype(np.uint8)
    target = target.reshape(16, 16, 3)
    header, payload = build_container(base, target)
    restored = reconstruct(base, header, payload)

    assert header.width == 16
    assert header.height == 16
    assert header.channels == 3
    assert header.raw_length == 16 * 16 * 3
    np.testing.assert_array_equal(restored, target)
    assert pixel_digest(restored) == header.target_pixel_digest
    assert pixel_digest(base) == header.base_pixel_digest


def test_rgba_roundtrip_and_header_parse() -> None:
    rng = np.random.default_rng(3)
    base = rng.integers(0, 256, (32, 24, 4), dtype=np.uint8)
    target = base.copy()
    target[5:9, 7:12, 1] = np.bitwise_xor(target[5:9, 7:12, 1], 200)
    header, payload = build_container(base, target)
    raw = container_bytes(header, payload)
    parsed = parse_header(raw[:HEADER_SIZE])

    assert parsed.mode == "RGBA"
    assert parsed.target_pixel_hash == header.target_pixel_hash
    np.testing.assert_array_equal(reconstruct(base, parsed, raw[HEADER_SIZE:]), target)


def test_container_detects_payload_tampering(tmp_path) -> None:
    base = np.zeros((8, 8, 3), dtype=np.uint8)
    target = np.full((8, 8, 3), 120, dtype=np.uint8)
    header, payload = build_container(base, target)
    path = tmp_path / "blob.ivd"
    path.write_bytes(container_bytes(header, payload)[:-1] + b"\x00")

    with pytest.raises(DeltaError) as excinfo:
        read_container(path)
    assert excinfo.value.code == "payload_digest_mismatch"


def test_bad_header_is_rejected() -> None:
    with pytest.raises(DeltaError) as excinfo:
        parse_header(b"XXXX" + b"\x00" * (HEADER_SIZE - 4))
    assert excinfo.value.code == "bad_magic"
    with pytest.raises(DeltaError) as excinfo:
        parse_header(b"IVD1")
    assert excinfo.value.code == "header_truncated"


def test_build_delta_beneficial_and_materialize(tmp_path) -> None:
    rng = np.random.default_rng(11)
    base = rng.integers(0, 256, (160, 160, 3), dtype=np.uint8)
    target = base.copy()
    target[40:80, 40:80] = rng.integers(0, 256, (40, 40, 3), dtype=np.uint8)
    base_path = _write_webp(tmp_path / "base.webp", base)
    target_path = _write_webp(tmp_path / "target.webp", target)
    target_size = (tmp_path / "target.webp").stat().st_size
    blob = tmp_path / "delta.ivd"

    result = build_delta(
        base_path,
        target_path,
        target_size,
        str(blob),
        ratio=0.9,
        min_saving=0,
        sidecar_bytes=512,
    )
    assert result.ok, result.reason_code
    assert blob.is_file()
    assert result.target_pixel_hash == pixel_digest(target).hex()
    ok, code = verify_delta(
        base_path,
        str(blob),
        expected_target_hash=result.target_pixel_hash,
        expected_blob_sha256=result.blob_sha256,
        verify_blob_hash=True,
    )
    assert ok, code

    dest = tmp_path / "restored.webp"
    materialized = materialize_delta(base_path, str(blob), str(dest))
    assert materialized.ok, materialized.reason_code
    with Image.open(dest) as image:
        image.load()
        restored = np.asarray(image.convert("RGB"))
    np.testing.assert_array_equal(restored, target)


def test_build_delta_rejects_bad_geometry_and_small_savings(tmp_path) -> None:
    rgb = np.zeros((40, 40, 3), dtype=np.uint8)
    rgba = np.zeros((40, 40, 4), dtype=np.uint8)
    rgb_path = _write_webp(tmp_path / "rgb.webp", rgb)
    rgba_path = _write_webp(tmp_path / "rgba.webp", rgba)

    geometry = build_delta(rgb_path, rgba_path, 1000, str(tmp_path / "a.ivd"))
    assert geometry.ok is False
    assert geometry.reason_code == "different_geometry"

    rng = np.random.default_rng(2)
    other = rng.integers(0, 256, (40, 40, 3), dtype=np.uint8)
    other_path = _write_webp(tmp_path / "other.webp", other)
    result = build_delta(
        rgb_path,
        other_path,
        128,
        str(tmp_path / "b.ivd"),
        min_saving=0,
        ratio=0.9,
        sidecar_bytes=0,
    )
    assert result.ok is False
    assert result.reason_code == "not_beneficial"
    assert not (tmp_path / "b.ivd").exists()
