from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

from imgvault.config import PipelineConfig
from imgvault.core.codec import compress_file
from imgvault.core.models import ScanItem


def _item(path: Path) -> ScanItem:
    stat = path.stat()
    return ScanItem(
        abs_path=str(path),
        rel_path=path.name,
        ext=path.suffix.lower(),
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
    )


def _noise(seed: int, size=(360, 260), mode: str = "RGB") -> np.ndarray:
    rng = np.random.default_rng(seed)
    channels = 4 if mode == "RGBA" else 3
    return rng.integers(0, 256, (size[1], size[0], channels), dtype=np.uint8)


@pytest.fixture()
def config() -> PipelineConfig:
    return PipelineConfig(quality=95, method=2, workers=1)


def test_rgb_png_compresses_and_strips_exif(tmp_path, config) -> None:
    image = Image.fromarray(_noise(1), "RGB")
    exif = image.getexif()
    exif[271] = "ImgVault"
    path = tmp_path / "photo.png"
    image.save(path, exif=exif)
    staging = tmp_path / "staging"

    result = compress_file(_item(path), config, str(staging))
    assert result.status == "success", result.reason_code
    assert os.path.getsize(result.temp_path) < path.stat().st_size
    assert result.has_alpha is False
    assert result.width == 360 and result.height == 260
    assert len(result.file_sha256) == 64
    assert len(result.pixel_hash) == 64
    assert result.thumb_bytes

    with Image.open(result.temp_path) as output:
        output.load()
        assert output.format == "WEBP"
        assert output.size == (360, 260)
        assert not output.info.get("exif")


def test_alpha_png_is_preserved(tmp_path, config) -> None:
    path = tmp_path / "alpha.png"
    Image.fromarray(_noise(2, mode="RGBA"), "RGBA").save(path)
    staging = tmp_path / "staging"

    result = compress_file(_item(path), config, str(staging))
    assert result.status == "success", result.reason_code
    assert result.has_alpha is True
    with Image.open(result.temp_path) as output:
        output.load()
        assert "A" in output.getbands()


def test_icc_profile_is_kept(tmp_path, config) -> None:
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    image = Image.fromarray(_noise(3), "RGB")
    path = tmp_path / "icc.png"
    image.save(path, icc_profile=profile)
    staging = tmp_path / "staging"

    result = compress_file(_item(path), config, str(staging))
    assert result.status == "success", result.reason_code
    assert result.icc_temp_path and Path(result.icc_temp_path).is_file()
    with Image.open(result.temp_path) as output:
        output.load()
        assert output.info.get("icc_profile")


def test_exif_orientation_is_applied(tmp_path, config) -> None:
    image = Image.fromarray(_noise(4, size=(320, 200)), "RGB")
    exif = image.getexif()
    exif[274] = 6
    path = tmp_path / "rotated.jpg"
    image.save(path, quality=100, exif=exif)
    staging = tmp_path / "staging"

    result = compress_file(_item(path), config, str(staging))
    assert result.status == "success", result.reason_code
    assert (result.width, result.height) == (200, 320)
    with Image.open(result.temp_path) as output:
        output.load()
        assert output.size == (200, 320)
        assert not output.info.get("exif")


def test_animated_gif_is_skipped(tmp_path, config) -> None:
    frames = [
        Image.fromarray(_noise(5, size=(80, 60)), "RGB"),
        Image.fromarray(_noise(6, size=(80, 60)), "RGB"),
    ]
    path = tmp_path / "anim.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=60)
    staging = tmp_path / "staging"

    result = compress_file(_item(path), config, str(staging))
    assert result.status == "skipped"
    assert result.reason_code == "animated"
    assert result.temp_path == ""
    assert not list(staging.glob("*")) if staging.exists() else True


def test_heic_is_failed_without_decoder(tmp_path, config) -> None:
    path = tmp_path / "photo.heic"
    path.write_bytes(b"\x00\x00\x00\x18ftypheic" + b"0" * 32)
    result = compress_file(_item(path), config, str(tmp_path / "staging"))
    assert result.status == "failed"
    assert result.reason_code == "heic_unsupported"


def test_16bit_png_is_skipped(tmp_path, config) -> None:
    array = np.linspace(0, 65535, 80 * 60, dtype=np.uint16).reshape(60, 80)
    path = tmp_path / "deep.png"
    Image.fromarray(array).save(path)
    result = compress_file(_item(path), config, str(tmp_path / "staging"))
    assert result.status == "skipped"
    assert result.reason_code == "unsupported_bit_depth"
