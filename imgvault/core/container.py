from __future__ import annotations

import hashlib
import struct

import numpy as np
import zstandard as zstd

from imgvault.core.hashing import pixel_hasher

MAGIC = b"IVD1"
VERSION = 1
DTYPE_UINT8_MODULAR = 0
MODES = {3: "RGB", 4: "RGBA"}

HEADER_STRUCT = struct.Struct("<4sBBHIIBB32s32s32sQB")
HEADER_SIZE = HEADER_STRUCT.size


class DeltaError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


class DeltaHeader:
    __slots__ = (
        "version",
        "channels",
        "flags",
        "width",
        "height",
        "dtype",
        "reserved",
        "base_pixel_digest",
        "target_pixel_digest",
        "payload_digest",
        "raw_length",
        "zstd_level",
    )

    def __init__(
        self,
        version: int,
        channels: int,
        flags: int,
        width: int,
        height: int,
        dtype: int,
        reserved: int,
        base_pixel_digest: bytes,
        target_pixel_digest: bytes,
        payload_digest: bytes,
        raw_length: int,
        zstd_level: int,
    ) -> None:
        self.version = version
        self.channels = channels
        self.flags = flags
        self.width = width
        self.height = height
        self.dtype = dtype
        self.reserved = reserved
        self.base_pixel_digest = base_pixel_digest
        self.target_pixel_digest = target_pixel_digest
        self.payload_digest = payload_digest
        self.raw_length = raw_length
        self.zstd_level = zstd_level

    @property
    def mode(self) -> str:
        return MODES.get(self.channels, "RGB")

    @property
    def base_pixel_hash(self) -> str:
        return self.base_pixel_digest.hex()

    @property
    def target_pixel_hash(self) -> str:
        return self.target_pixel_digest.hex()

    @property
    def payload_sha256(self) -> str:
        return self.payload_digest.hex()

    def to_bytes(self) -> bytes:
        return HEADER_STRUCT.pack(
            MAGIC,
            self.version,
            self.channels,
            self.flags,
            self.width,
            self.height,
            self.dtype,
            self.reserved,
            self.base_pixel_digest,
            self.target_pixel_digest,
            self.payload_digest,
            self.raw_length,
            self.zstd_level,
        )


def parse_header(data: bytes) -> DeltaHeader:
    if len(data) < HEADER_SIZE:
        raise DeltaError("header_truncated", f"{len(data)} < {HEADER_SIZE}")
    (
        magic,
        version,
        channels,
        flags,
        width,
        height,
        dtype,
        reserved,
        base_digest,
        target_digest,
        payload_digest,
        raw_length,
        zstd_level,
    ) = HEADER_STRUCT.unpack_from(data, 0)
    if magic != MAGIC:
        raise DeltaError("bad_magic", repr(magic))
    if version != VERSION:
        raise DeltaError("bad_version", str(version))
    if channels not in MODES:
        raise DeltaError("bad_channels", str(channels))
    if dtype != DTYPE_UINT8_MODULAR:
        raise DeltaError("bad_dtype", str(dtype))
    if width <= 0 or height <= 0:
        raise DeltaError("bad_dimensions", f"{width}x{height}")
    if raw_length != width * height * channels:
        raise DeltaError("bad_raw_length", f"{raw_length} != {width}x{height}x{channels}")
    if zstd_level > 22:
        raise DeltaError("bad_zstd_level", str(zstd_level))
    return DeltaHeader(
        version=version,
        channels=channels,
        flags=flags,
        width=width,
        height=height,
        dtype=dtype,
        reserved=reserved,
        base_pixel_digest=base_digest,
        target_pixel_digest=target_digest,
        payload_digest=payload_digest,
        raw_length=raw_length,
        zstd_level=zstd_level,
    )


def pixel_digest(array: np.ndarray) -> bytes:
    height, width, channels = array.shape
    hasher = pixel_hasher(MODES[channels], width, height)
    hasher.update(np.ascontiguousarray(array).tobytes())
    return hasher.digest()


def compress_residual(diff: np.ndarray, level: int = 9) -> bytes:
    if not 1 <= level <= 22:
        level = 9
    compressor = zstd.ZstdCompressor(
        level=level,
        write_checksum=True,
        write_content_size=False,
    ).compressobj()
    chunks: list[bytes] = []
    band = 256
    height = diff.shape[0]
    for row in range(0, height, band):
        chunks.append(compressor.compress(np.ascontiguousarray(diff[row : row + band]).tobytes()))
    chunks.append(compressor.flush())
    return b"".join(chunks)


def decompress_residual(header: DeltaHeader, payload: bytes) -> np.ndarray:
    try:
        raw = zstd.ZstdDecompressor().decompress(payload, max_output_size=header.raw_length)
    except zstd.ZstdError as exc:
        raise DeltaError("payload_corrupt", str(exc)) from exc
    if len(raw) != header.raw_length:
        raise DeltaError("payload_length", f"{len(raw)} != {header.raw_length}")
    return np.frombuffer(raw, dtype=np.uint8).reshape(
        header.height, header.width, header.channels
    )


def reconstruct(base_array: np.ndarray, header: DeltaHeader, payload: bytes) -> np.ndarray:
    if base_array.shape != (header.height, header.width, header.channels):
        raise DeltaError("base_shape", str(base_array.shape))
    diff = decompress_residual(header, payload)
    return np.add(base_array, diff, dtype=np.uint8)


def build_container(base_array: np.ndarray, target_array: np.ndarray, level: int = 9) -> tuple[DeltaHeader, bytes]:
    if base_array.shape != target_array.shape:
        raise DeltaError("shape_mismatch", f"{base_array.shape} != {target_array.shape}")
    if base_array.ndim != 3 or base_array.shape[2] not in MODES:
        raise DeltaError("unsupported_shape", str(base_array.shape))
    height, width, channels = target_array.shape
    diff = np.subtract(target_array, base_array, dtype=np.uint8)
    payload = compress_residual(diff, level=level)
    header = DeltaHeader(
        version=VERSION,
        channels=channels,
        flags=0,
        width=width,
        height=height,
        dtype=DTYPE_UINT8_MODULAR,
        reserved=0,
        base_pixel_digest=pixel_digest(base_array),
        target_pixel_digest=pixel_digest(target_array),
        payload_digest=hashlib.sha256(payload).digest(),
        raw_length=target_array.nbytes,
        zstd_level=level,
    )
    return header, payload


def container_bytes(header: DeltaHeader, payload: bytes) -> bytes:
    return header.to_bytes() + payload


def read_container(path) -> tuple[DeltaHeader, bytes]:
    from imgvault.paths import extended_path

    with open(extended_path(path), "rb") as handle:
        data = handle.read(HEADER_SIZE)
        header = parse_header(data)
        payload = handle.read()
    if hashlib.sha256(payload).digest() != header.payload_digest:
        raise DeltaError("payload_digest_mismatch")
    return header, payload
