from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PIL import Image


def _base_array(seed: int = 7, size: tuple[int, int] = (320, 240)) -> np.ndarray:
    width, height = size
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width]
    base = np.stack(
        [
            xx * 255 // max(1, width - 1),
            yy * 255 // max(1, height - 1),
            (xx + yy) * 255 // max(1, width + height - 2),
        ],
        axis=-1,
    ).astype(np.int16)
    noise = rng.integers(-45, 46, base.shape, dtype=np.int16)
    return np.clip(base + noise, 0, 255).astype(np.uint8)


@pytest.fixture()
def noisy_rgb() -> np.ndarray:
    return _base_array(7)


@pytest.fixture()
def noisy_variant(noisy_rgb: np.ndarray) -> np.ndarray:
    variant = noisy_rgb.copy()
    rng = np.random.default_rng(99)
    variant[100:140, 150:190] = rng.integers(0, 256, (40, 40, 3), dtype=np.uint8)
    return variant


def save_rgb(path, array: np.ndarray) -> str:
    Image.fromarray(array, "RGB").save(path)
    return str(path)


def save_png(path, array: np.ndarray) -> str:
    Image.fromarray(array).save(path, format="PNG")
    return str(path)


def make_pipeline_root(root, noisy_rgb: np.ndarray, noisy_variant: np.ndarray) -> None:
    Image.fromarray(noisy_rgb, "RGB").save(root / "base.png")
    Image.fromarray(noisy_variant, "RGB").save(root / "variant.png")
    Image.fromarray(noisy_rgb, "RGB").save(root / "dupe.png")
    (root / "broken.png").write_bytes(b"definitely not a png")
    (root / "photo.heic").write_bytes(b"\x00\x00\x00\x18ftypheic" + b"0" * 64)
    frames = [
        Image.fromarray(noisy_rgb, "RGB"),
        Image.fromarray(noisy_variant, "RGB"),
    ]
    frames[0].save(root / "anim.gif", save_all=True, append_images=frames[1:], duration=80)
