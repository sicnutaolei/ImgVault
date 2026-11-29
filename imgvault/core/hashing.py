from __future__ import annotations

import hashlib
import os
from pathlib import Path

import numpy as np
from PIL import Image

from imgvault.paths import extended_path


def sha256_file(path: str | os.PathLike[str], block_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(extended_path(path), "rb") as handle:
        while chunk := handle.read(block_size):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pixels_mode(image: Image.Image) -> str:
    return "RGBA" if image.mode == "RGBA" else "RGB"


def pixel_hasher(mode: str, width: int, height: int):
    digest = hashlib.sha256()
    digest.update(f"{mode}:{width}x{height}:".encode("ascii"))
    return digest


def pixel_hash_image(image: Image.Image) -> str:
    mode = pixels_mode(image)
    converted = image.convert(mode)
    hasher = pixel_hasher(mode, converted.width, converted.height)
    hasher.update(converted.tobytes())
    return hasher.hexdigest()


def hash_to_hex(value: int | None) -> str:
    if value is None:
        return ""
    return f"{value & 0xFFFFFFFFFFFFFFFF:016x}"


def hex_to_hash(value: str | None) -> int:
    if not value:
        return 0
    return int(value, 16)


def _dct_matrix(size: int) -> np.ndarray:
    indices = np.arange(size)
    rows = np.arange(size).reshape(-1, 1)
    cols = indices.reshape(1, -1)
    matrix = np.cos(np.pi * (2 * cols + 1) * rows / (2 * size))
    matrix *= np.sqrt(2.0 / size)
    matrix[0, :] *= np.sqrt(0.5)
    return matrix


_DCT32 = _dct_matrix(32)


def phash(image: Image.Image) -> int:
    gray = image.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
    array = np.asarray(gray, dtype=np.float64)
    coeffs = _DCT32 @ array @ _DCT32.T
    low = coeffs[:8, :8].copy()
    low[0, 0] = 0.0
    median = float(np.median(low))
    bits = low > median
    value = 0
    for bit in bits.flatten():
        value = (value << 1) | int(bool(bit))
    return value


def dhash(image: Image.Image) -> int:
    gray = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    array = np.asarray(gray, dtype=np.int16)
    bits = array[:, 1:] > array[:, :-1]
    value = 0
    for bit in bits.flatten():
        value = (value << 1) | int(bool(bit))
    return value


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def thumbnail_bytes(image: Image.Image, max_size: tuple[int, int] = (360, 260)) -> bytes:
    from io import BytesIO

    copy = image.copy()
    copy.thumbnail(max_size, Image.Resampling.LANCZOS)
    if copy.mode == "RGBA":
        background = Image.new("RGB", copy.size, (246, 247, 250))
        background.paste(copy, mask=copy.getchannel("A"))
        copy = background
    else:
        copy = copy.convert("RGB")
    buffer = BytesIO()
    copy.save(buffer, format="JPEG", quality=82, optimize=True)
    return buffer.getvalue()


def decode_pixels(path: str | os.PathLike[str], mode: str = "RGBA") -> Image.Image:
    with Image.open(extended_path(path)) as image:
        image.load()
        return image.convert(mode)
