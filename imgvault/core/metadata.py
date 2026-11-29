from __future__ import annotations

import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from imgvault.config import PipelineConfig
from imgvault.paths import extended_path


class ImageRejected(Exception):
    def __init__(self, status: str, reason_code: str, detail: str = "") -> None:
        super().__init__(detail or reason_code)
        self.status = status
        self.reason_code = reason_code
        self.detail = detail or reason_code


@dataclass(slots=True)
class PreparedImage:
    image: Image.Image
    icc_profile: bytes | None
    width: int
    height: int
    has_alpha: bool
    original_format: str
    source_mode: str


def _validate_size(size: tuple[int, int], config: PipelineConfig) -> None:
    width, height = size
    if width <= 0 or height <= 0:
        raise ImageRejected("failed", "invalid_dimensions", f"{width}x{height}")
    if width * height > config.max_pixels:
        raise ImageRejected(
            "failed",
            "too_many_pixels",
            f"{width}x{height} exceeds {config.max_pixels}",
        )


def _open_profile(icc: bytes | None):
    if not icc:
        return None
    try:
        return ImageCms.getOpenProfile(io.BytesIO(icc))
    except Exception:
        return None


def prepare_image(path: str, config: PipelineConfig) -> PreparedImage:
    try:
        opened = Image.open(extended_path(path))
    except UnidentifiedImageError as exc:
        raise ImageRejected("failed", "unidentified", str(exc)) from exc
    except Image.DecompressionBombError as exc:
        raise ImageRejected("failed", "too_many_pixels", str(exc)) from exc
    except OSError as exc:
        raise ImageRejected("failed", "open_failed", str(exc)) from exc

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            opened.load()
        _validate_size(opened.size, config)
        try:
            frames = int(getattr(opened, "n_frames", 1))
        except Exception:
            frames = 1
        if frames > 1:
            raise ImageRejected("skipped", "animated", f"{frames} frames")

        original_format = opened.format or "unknown"
        source_mode = opened.mode
        icc = opened.info.get("icc_profile")
        if isinstance(icc, memoryview):
            icc = icc.tobytes()
        if icc and _open_profile(icc) is None:
            icc = None

        try:
            working = ImageOps.exif_transpose(opened)
        except Exception as exc:
            raise ImageRejected("failed", "orientation_failed", str(exc)) from exc

        has_alpha = source_mode in ("RGBA", "LA") or "transparency" in opened.info
        icc_out = icc if source_mode in ("RGB", "RGBA", "P") else None

        if source_mode == "CMYK":
            if not icc or _open_profile(icc) is None:
                raise ImageRejected(
                    "skipped",
                    "unsupported_mode",
                    "CMYK without a valid ICC profile",
                )
            try:
                working = ImageCms.profileToProfile(
                    working,
                    _open_profile(icc),
                    ImageCms.createProfile("sRGB"),
                    outputMode="RGB",
                )
            except Exception as exc:
                raise ImageRejected("failed", "color_convert_failed", str(exc)) from exc
            icc_out = None
            has_alpha = False
        elif source_mode in ("I;16", "I;16L", "I;16B", "I", "F"):
            raise ImageRejected("skipped", "unsupported_bit_depth", source_mode)
        elif source_mode == "LA":
            working = working.convert("RGBA")
            has_alpha = True
            icc_out = None
        elif source_mode == "L":
            working = working.convert("RGB")
            has_alpha = False
            icc_out = None
        elif source_mode == "P":
            working = working.convert("RGBA" if has_alpha else "RGB")
        elif source_mode == "RGB":
            working = working.convert("RGB")
        elif source_mode == "RGBA":
            working = working.convert("RGBA")
        elif source_mode == "1":
            working = working.convert("RGB")
            icc_out = None
            has_alpha = False
        else:
            try:
                target_mode = "RGBA" if has_alpha else "RGB"
                working = working.convert(target_mode)
                icc_out = None
            except Exception as exc:
                raise ImageRejected("skipped", "unsupported_mode", str(exc)) from exc

        working.load()
        if working.mode not in ("RGB", "RGBA"):
            working = working.convert("RGB")
            has_alpha = False
        result = working.copy()
        result.load()
        return PreparedImage(
            image=result,
            icc_profile=icc_out,
            width=result.width,
            height=result.height,
            has_alpha=result.mode == "RGBA",
            original_format=original_format,
            source_mode=source_mode,
        )
    finally:
        opened.close()
