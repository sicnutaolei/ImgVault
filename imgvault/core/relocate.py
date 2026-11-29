from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from imgvault.core import db
from imgvault.core.repository import Repository
from imgvault.paths import vault_dir


@dataclass(slots=True)
class RelocationPlan:
    manifest_path: str
    old_root: str = ""
    new_root: str = ""
    run_count: int = 0
    source_count: int = 0
    asset_count: int = 0
    rebase_sources: int = 0
    rebase_asset_paths: int = 0
    unmatched_sources: int = 0
    unmatched_asset_paths: int = 0
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass(slots=True)
class RelocationResult:
    ok: bool
    old_root: str = ""
    new_root: str = ""
    backup_path: str = ""
    runs_updated: int = 0
    sources_updated: int = 0
    asset_paths_updated: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str = ""


def _normalize(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _rebase_path(path: str, old_root: str, new_root: str) -> str | None:
    if not path:
        return None
    absolute = os.path.abspath(path)
    old_norm = _normalize(old_root)
    try:
        common = os.path.commonpath([os.path.normcase(absolute), old_norm])
    except ValueError:
        return None
    if common != old_norm:
        return None
    relative = os.path.relpath(absolute, old_root)
    return os.path.normpath(os.path.join(new_root, relative))


def plan_relocation(new_root: str | os.PathLike[str]) -> RelocationPlan:
    new_root = os.path.normpath(os.path.abspath(os.fspath(new_root)))
    manifest = vault_dir(new_root) / "manifest.sqlite3"
    plan = RelocationPlan(manifest_path=str(manifest), new_root=new_root)

    if not os.path.isdir(new_root):
        plan.problems.append(f"新根目录不存在：{new_root}")
        return plan
    if not manifest.is_file():
        plan.problems.append(
            "目标目录中没有 compressed/.imgvault/manifest.sqlite3；"
            "请选择移动后的 ImgVault 根目录。"
        )
        return plan

    try:
        repo = Repository(str(manifest), readonly=True)
    except Exception as exc:
        plan.problems.append(f"无法打开清单数据库：{exc}")
        return plan

    try:
        root_rows = repo.conn.execute(
            "SELECT DISTINCT root FROM runs WHERE root<>''"
        ).fetchall()
        roots: dict[str, str] = {}
        for row in root_rows:
            value = str(row["root"])
            roots.setdefault(_normalize(value), value)
        if not roots:
            plan.problems.append("清单中没有可用的运行根目录记录。")
            return plan
        if len(roots) > 1:
            plan.problems.append(
                "清单包含多个不同的运行根目录，暂不支持自动重定位："
                + "；".join(sorted(roots.values()))
            )
            return plan

        plan.old_root = next(iter(roots.values()))
        if _normalize(plan.old_root) == _normalize(new_root):
            plan.problems.append("新根目录与库内记录的根目录相同，无需重定位。")
            return plan

        plan.run_count = int(
            repo.conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
        )
        plan.source_count = int(
            repo.conn.execute("SELECT COUNT(*) AS n FROM sources").fetchone()["n"]
        )
        plan.asset_count = int(
            repo.conn.execute("SELECT COUNT(*) AS n FROM assets").fetchone()["n"]
        )

        for row in repo.conn.execute("SELECT abs_path FROM sources").fetchall():
            path = str(row["abs_path"] or "")
            if not path:
                continue
            if _rebase_path(path, plan.old_root, new_root) is None:
                plan.unmatched_sources += 1
            else:
                plan.rebase_sources += 1

        for row in repo.conn.execute(
            "SELECT thumb_path, icc_path FROM assets"
        ).fetchall():
            for key in ("thumb_path", "icc_path"):
                path = str(row[key] or "")
                if not path:
                    continue
                if _rebase_path(path, plan.old_root, new_root) is None:
                    plan.unmatched_asset_paths += 1
                else:
                    plan.rebase_asset_paths += 1

        if plan.unmatched_sources:
            plan.warnings.append(
                f"{plan.unmatched_sources} 条源路径不在旧根目录下，将保持不变。"
            )
        if plan.unmatched_asset_paths:
            plan.warnings.append(
                f"{plan.unmatched_asset_paths} 条缩略图/ICC 路径不在旧根目录下，将保持不变。"
            )
    except Exception as exc:
        plan.problems.append(f"读取清单失败：{exc}")
    finally:
        repo.close()
    return plan


def execute_relocation(plan: RelocationPlan) -> RelocationResult:
    result = RelocationResult(
        ok=False,
        old_root=plan.old_root,
        new_root=plan.new_root,
        warnings=list(plan.warnings),
    )
    if not plan.ok:
        result.error = "；".join(plan.problems)
        return result
    manifest = Path(plan.manifest_path)
    if not manifest.is_file():
        result.error = "清单数据库不存在。"
        return result

    backup = manifest.with_name(
        f"{manifest.name}.relocate-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.bak"
    )
    try:
        db.backup_database(manifest, backup)
        result.backup_path = str(backup)
    except Exception as exc:
        result.error = f"创建清单备份失败：{exc}"
        return result

    repo: Repository | None = None
    try:
        repo = Repository(str(manifest))
        with repo.conn:
            run_rows = repo.conn.execute("SELECT id, root FROM runs").fetchall()
            run_updates: list[tuple[str, int]] = []
            for row in run_rows:
                rebased = _rebase_path(str(row["root"]), plan.old_root, plan.new_root)
                if rebased is None:
                    continue
                run_updates.append((rebased, int(row["id"])))
            if run_updates:
                repo.conn.executemany(
                    "UPDATE runs SET root=? WHERE id=?", run_updates
                )
                result.runs_updated = len(run_updates)

            source_rows = repo.conn.execute(
                "SELECT id, abs_path FROM sources"
            ).fetchall()
            source_updates: list[tuple[str, int]] = []
            for row in source_rows:
                rebased = _rebase_path(
                    str(row["abs_path"]), plan.old_root, plan.new_root
                )
                if rebased is None:
                    continue
                source_updates.append((rebased, int(row["id"])))
            if source_updates:
                repo.conn.executemany(
                    "UPDATE sources SET abs_path=? WHERE id=?", source_updates
                )
                result.sources_updated = len(source_updates)

            asset_rows = repo.conn.execute(
                "SELECT id, thumb_path, icc_path FROM assets"
            ).fetchall()
            asset_updates: list[tuple[str | None, str | None, int]] = []
            for row in asset_rows:
                thumb = row["thumb_path"]
                icc = row["icc_path"]
                new_thumb = (
                    _rebase_path(str(thumb), plan.old_root, plan.new_root)
                    if thumb
                    else None
                )
                new_icc = (
                    _rebase_path(str(icc), plan.old_root, plan.new_root)
                    if icc
                    else None
                )
                if new_thumb is None and new_icc is None:
                    continue
                asset_updates.append(
                    (
                        new_thumb if new_thumb is not None else thumb,
                        new_icc if new_icc is not None else icc,
                        int(row["id"]),
                    )
                )
                result.asset_paths_updated += int(new_thumb is not None) + int(
                    new_icc is not None
                )
            if asset_updates:
                repo.conn.executemany(
                    "UPDATE assets SET thumb_path=?, icc_path=? WHERE id=?",
                    asset_updates,
                )

            remaining = int(
                repo.conn.execute(
                    "SELECT COUNT(*) AS n FROM runs WHERE root<>?",
                    (plan.new_root,),
                ).fetchone()["n"]
            )
            if remaining:
                raise RuntimeError(f"{remaining} 条运行记录未能更新到新根目录")
        result.ok = True
    except Exception as exc:
        result.error = str(exc)
    finally:
        if repo is not None:
            repo.close()
    return result