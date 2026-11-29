from __future__ import annotations

import os
import stat
from pathlib import Path

from imgvault.paths import normal_path

SUPPORTED_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
    ".webp",
    ".avif",
}
FAILED_EXTENSIONS = {".heic", ".heif"}
IMAGE_EXTENSIONS = SUPPORTED_EXTENSIONS | FAILED_EXTENSIONS

ALWAYS_SKIP_DIR_NAMES = {
    ".imgvault",
    "$recycle.bin",
    "system volume information",
    "node_modules",
    "__pycache__",
    ".git",
    ".svn",
    ".hg",
    ".venv",
    "venv",
    "appdata",
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "recovery",
    "perflogs",
    "msocache",
    "config.msi",
}

DRIVE_ROOT_EXCLUSIONS = (
    "Windows",
    "Program Files",
    "Program Files (x86)",
    "ProgramData",
    "AppData",
    "$Recycle.Bin",
    "System Volume Information",
    "Recovery",
    "PerfLogs",
    "MSOCache",
    "Config.MSI",
)


def classify_extension(ext: str) -> str:
    value = ext.lower()
    if value in SUPPORTED_EXTENSIONS:
        return "supported"
    if value in FAILED_EXTENSIONS:
        return "heic"
    return "ignored"


def is_reparse_point(stat_result: os.stat_result) -> bool:
    attrs = getattr(stat_result, "st_file_attributes", 0) or 0
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def output_paths(source_root: str | os.PathLike[str]) -> set[str]:
    root = Path(source_root)
    return {
        os.path.normcase(os.path.abspath(root / "compressed")),
        os.path.normcase(os.path.abspath(root / "failed")),
    }


def skip_directory(
    path: str | os.PathLike[str],
    outputs: set[str],
    stat_result: os.stat_result | None = None,
) -> tuple[bool, str]:
    name = Path(path).name.lower()
    abs_key = os.path.normcase(os.path.abspath(normal_path(path)))
    if abs_key in outputs:
        return True, "output"
    if stat_result is not None and is_reparse_point(stat_result):
        return True, "reparse"
    if name in ALWAYS_SKIP_DIR_NAMES:
        return True, "system"
    return False, ""


def skip_file(path: str | os.PathLike[str], size: int, max_bytes: int) -> str:
    if size > max_bytes:
        return "file_too_large"
    return ""


def exclusion_preview() -> list[str]:
    return list(DRIVE_ROOT_EXCLUSIONS)
