from __future__ import annotations

import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from imgvault.core import db
from imgvault.core.db import SCHEMA_VERSION
from imgvault.core.hashing import sha256_file
from imgvault.paths import (
    ensure_dir,
    extended_path,
    normal_path,
    remove_file,
    vault_dir,
)


@dataclass(slots=True)
class BackupResult:
    ok: bool
    path: str = ""
    size: int = 0
    sha256: str = ""
    error: str = ""


@dataclass(slots=True)
class BackupInfo:
    ok: bool
    path: str
    root: str = ""
    schema_version: int | None = None
    run_count: int = 0
    source_count: int = 0
    asset_count: int = 0
    size: int = 0
    sha256: str = ""
    error: str = ""


@dataclass(slots=True)
class RestoreResult:
    ok: bool
    path: str = ""
    safety_backup: str = ""
    root: str = ""
    run_count: int = 0
    source_count: int = 0
    asset_count: int = 0
    sha256: str = ""
    error: str = ""


def manifest_path(root: str | os.PathLike[str]) -> Path:
    return vault_dir(root) / "manifest.sqlite3"


def backup_manifest(
    root: str | os.PathLike[str],
    destination: str | os.PathLike[str],
) -> BackupResult:
    source = manifest_path(root)
    if not source.is_file():
        return BackupResult(ok=False, error="当前库没有 manifest.sqlite3。")
    target = Path(os.path.abspath(os.fspath(destination)))
    if _norm(target) == _norm(source):
        return BackupResult(ok=False, error="备份目标不能是当前 manifest 本身。")
    if target.exists():
        return BackupResult(ok=False, error=f"目标文件已存在：{target}")
    try:
        ensure_dir(target.parent)
        db.backup_database(source, target)
        return BackupResult(
            ok=True,
            path=str(target),
            size=target.stat().st_size,
            sha256=sha256_file(target),
        )
    except Exception as exc:
        remove_file(target)
        return BackupResult(ok=False, error=str(exc))


def inspect_backup(path: str | os.PathLike[str]) -> BackupInfo:
    target = Path(os.path.abspath(os.fspath(path)))
    info = BackupInfo(ok=False, path=str(target))
    if not target.is_file():
        info.error = "备份文件不存在。"
        return info
    try:
        info.size = target.stat().st_size
        info.sha256 = sha256_file(target)
    except OSError as exc:
        info.error = f"无法读取备份文件：{exc}"
        return info

    conn = None
    try:
        conn = db.connect(target, readonly=True)
        values = [str(row[0]) for row in conn.execute("PRAGMA quick_check").fetchall()]
        if values != ["ok"]:
            info.error = "SQLite 完整性检查失败：" + "; ".join(values)[:300]
            return info
        row = conn.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
        info.schema_version = int(row["version"]) if row else None
        if info.schema_version != SCHEMA_VERSION:
            info.error = (
                f"备份 schema 版本为 {info.schema_version}，"
                f"当前需要 {SCHEMA_VERSION}。"
            )
            return info
        roots: dict[str, str] = {}
        for row in conn.execute(
            "SELECT DISTINCT root FROM runs WHERE root<>''"
        ).fetchall():
            value = str(row["root"])
            roots.setdefault(_norm(value), value)
        if len(roots) != 1:
            info.error = (
                "备份中的运行根目录不唯一，无法安全恢复："
                + ("；".join(sorted(roots.values())) or "没有根目录")
            )
            return info
        info.root = next(iter(roots.values()))
        info.run_count = int(
            conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
        )
        info.source_count = int(
            conn.execute("SELECT COUNT(*) AS n FROM sources").fetchone()["n"]
        )
        info.asset_count = int(
            conn.execute("SELECT COUNT(*) AS n FROM assets").fetchone()["n"]
        )
        if info.run_count == 0:
            info.error = "备份中没有运行记录。"
            return info
        # 校验镜像文件对应的关键表可读
        conn.execute("SELECT id FROM assets LIMIT 1").fetchall()
        conn.execute("SELECT id FROM sources LIMIT 1").fetchall()
    except Exception as exc:
        info.error = f"无法验证备份：{exc}"
        return info
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    info.ok = True
    return info


def restore_manifest(
    root: str | os.PathLike[str],
    backup_path: str | os.PathLike[str],
    expected_sha256: str = "",
) -> RestoreResult:
    target = manifest_path(root)
    info = inspect_backup(backup_path)
    if not info.ok:
        return RestoreResult(ok=False, path=info.path, error=info.error)
    if expected_sha256 and info.sha256 != expected_sha256:
        return RestoreResult(
            ok=False,
            path=info.path,
            error="备份文件在预览后被修改，已中止恢复。",
        )
    if _norm(info.root) != _norm(root):
        return RestoreResult(
            ok=False,
            path=info.path,
            root=info.root,
            error=(
                f"备份来自其他根目录：{info.root}\n"
                f"当前根目录：{os.path.abspath(os.fspath(root))}\n"
                "请先将图库重定位到该根目录，或选择正确的备份。"
            ),
        )

    source = Path(info.path)
    safety = ""
    if target.exists():
        safety_path = target.with_name(
            f"{target.name}.pre-restore-"
            f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.bak"
        )
        try:
            _checkpoint(target)
        except Exception:
            pass
        try:
            db.backup_database(target, safety_path)
        except Exception:
            try:
                shutil.copy2(extended_path(target), extended_path(safety_path))
            except Exception as exc:
                return RestoreResult(
                    ok=False,
                    path=str(source),
                    root=info.root,
                    error=f"无法创建当前清单的安全备份：{exc}",
                )
        safety = str(safety_path)

    _remove_sidecars(target)
    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.restore")
    try:
        _atomic_copy(source, temp)
        os.replace(extended_path(temp), extended_path(target))
    except Exception as exc:
        remove_file(temp)
        if safety:
            _restore_safety_backup(safety, target)
        return RestoreResult(
            ok=False,
            path=str(source),
            safety_backup=safety,
            root=info.root,
            error=f"替换 manifest 失败：{exc}",
        )
    finally:
        remove_file(temp)

    _remove_sidecars(target)
    verified = inspect_backup(target)
    if not verified.ok or _norm(verified.root) != _norm(root):
        rollback_ok = False
        if safety:
            rollback_ok = _restore_safety_backup(safety, target)
        return RestoreResult(
            ok=False,
            path=str(source),
            safety_backup=safety,
            root=info.root,
            error=(
                "恢复后验证失败"
                + ("，已回滚到恢复前清单。" if rollback_ok else "，且自动回滚失败。")
                + f"：{verified.error}"
            ),
        )

    return RestoreResult(
        ok=True,
        path=str(source),
        safety_backup=safety,
        root=verified.root,
        run_count=verified.run_count,
        source_count=verified.source_count,
        asset_count=verified.asset_count,
        sha256=verified.sha256,
    )


def _norm(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _wal_path(target: Path, suffix: str) -> Path:
    return Path(str(target) + suffix)


def _remove_sidecars(target: Path) -> None:
    for suffix in ("-wal", "-shm"):
        remove_file(_wal_path(target, suffix))


def _checkpoint(target: Path) -> None:
    conn = db.connect(target, readonly=False)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def _atomic_copy(source: Path, destination: Path) -> None:
    ensure_dir(destination.parent)
    temp = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.part")
    try:
        with open(extended_path(source), "rb") as reader, open(
            extended_path(temp), "wb"
        ) as writer:
            while True:
                chunk = reader.read(1024 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(extended_path(temp), extended_path(destination))
    finally:
        remove_file(temp)


def _restore_safety_backup(safety: str, target: Path) -> bool:
    try:
        _remove_sidecars(target)
        _atomic_copy(Path(safety), target)
        _remove_sidecars(target)
        return target.is_file()
    except Exception:
        return False