from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path

from imgvault import VAULT_DIRNAME


def extended_path(path: str | os.PathLike[str]) -> str:
    raw = os.path.abspath(os.fspath(path))
    if os.name != "nt":
        return raw
    if raw.startswith("\\\\?\\"):
        return raw
    if raw.startswith("\\\\"):
        return "\\\\?\\UNC\\" + raw[2:]
    return "\\\\?\\" + raw


def normal_path(path: str | os.PathLike[str]) -> str:
    raw = os.fspath(path)
    if raw.startswith("\\\\?\\UNC\\"):
        return "\\\\" + raw[8:]
    if raw.startswith("\\\\?\\"):
        return raw[4:]
    return raw


def is_network_path(path: str | os.PathLike[str]) -> bool:
    raw = os.path.abspath(os.fspath(path))
    return raw.startswith("\\\\") or raw.startswith("//")


def is_drive_root(path: str | os.PathLike[str]) -> bool:
    raw = os.path.abspath(os.fspath(path))
    return os.path.dirname(raw) == raw or os.path.splitdrive(raw)[1] in ("\\", "/")


def ensure_dir(path: str | os.PathLike[str]) -> Path:
    p = Path(path)
    os.makedirs(extended_path(p), exist_ok=True)
    return p


def compressed_root(source_root: str | os.PathLike[str]) -> Path:
    return Path(source_root) / "compressed"


def failed_root(source_root: str | os.PathLike[str]) -> Path:
    return Path(source_root) / "failed"


def vault_dir(source_root: str | os.PathLike[str]) -> Path:
    return compressed_root(source_root) / VAULT_DIRNAME


def vault_subdir(source_root: str | os.PathLike[str], name: str) -> Path:
    return vault_dir(source_root) / name


def is_within(child: str | os.PathLike[str], parent: str | os.PathLike[str]) -> bool:
    child_abs = os.path.normcase(os.path.abspath(os.fspath(child)))
    parent_abs = os.path.normcase(os.path.abspath(os.fspath(parent)))
    try:
        return os.path.commonpath([child_abs, parent_abs]) == parent_abs
    except ValueError:
        return False


def rel_posix(path: str | os.PathLike[str]) -> str:
    return Path(path).as_posix()


def atomic_write_bytes(path: str | os.PathLike[str], data: bytes) -> None:
    dest = Path(path)
    ensure_dir(dest.parent)
    tmp = dest.parent / f".{dest.name}.{uuid.uuid4().hex}.tmp"
    try:
        with open(extended_path(tmp), "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(extended_path(tmp), extended_path(dest))
    finally:
        if os.path.exists(extended_path(tmp)):
            try:
                os.unlink(extended_path(tmp))
            except OSError:
                pass


def atomic_move(src: str | os.PathLike[str], dest: str | os.PathLike[str]) -> None:
    ensure_dir(Path(dest).parent)
    os.replace(extended_path(src), extended_path(dest))


def set_mtime(path: str | os.PathLike[str], mtime_ns: int) -> None:
    try:
        os.utime(extended_path(path), ns=(mtime_ns, mtime_ns))
    except OSError:
        pass


def remove_file(path: str | os.PathLike[str] | None) -> None:
    if not path:
        return
    try:
        os.unlink(extended_path(path))
    except FileNotFoundError:
        pass


def unique_output_path(
    library_root: str | os.PathLike[str],
    rel_path: str | os.PathLike[str],
    reserved: set[str] | None = None,
) -> Path:
    rel = Path(rel_path)
    base = Path(library_root)
    stem = rel.stem
    ext_token = rel.suffix.lstrip(".").lower() or "img"
    candidate = base / rel.with_suffix(".webp")
    keys = reserved if reserved is not None else set()

    def taken(p: Path) -> bool:
        key = os.path.normcase(os.path.abspath(p))
        return key in keys or os.path.exists(extended_path(p))

    if not taken(candidate):
        return candidate
    candidate = base / rel.with_name(f"{stem}__{ext_token}.webp")
    if not taken(candidate):
        return candidate
    index = 2
    while True:
        candidate = base / rel.with_name(f"{stem}__{ext_token}__{index}.webp")
        if not taken(candidate):
            return candidate
        index += 1


def unique_failed_path(
    failed_base: str | os.PathLike[str],
    rel_path: str | os.PathLike[str],
    reserved: set[str] | None = None,
) -> Path:
    base = Path(failed_base)
    rel = Path(rel_path)
    candidate = base / rel
    keys = reserved if reserved is not None else set()

    def taken(p: Path) -> bool:
        key = os.path.normcase(os.path.abspath(p))
        return key in keys or os.path.exists(extended_path(p))

    if not taken(candidate):
        return candidate
    index = 1
    while True:
        candidate = base / rel.with_name(f"{rel.stem} ({index}){rel.suffix}")
        if not taken(candidate):
            return candidate
        index += 1


def format_bytes(value: int) -> str:
    size = float(max(0, value))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{value} B"


def free_space(path: str | os.PathLike[str]) -> int:
    try:
        return shutil.disk_usage(extended_path(path)).free
    except OSError:
        return 0


def make_temp_file(directory: str | os.PathLike[str], suffix: str) -> Path:
    ensure_dir(directory)
    fd, name = tempfile.mkstemp(prefix="iv_", suffix=suffix, dir=extended_path(directory))
    os.close(fd)
    return Path(normal_path(name))
