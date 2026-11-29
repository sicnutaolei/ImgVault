from __future__ import annotations

import os
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from imgvault.core.db import SCHEMA_VERSION
from imgvault.core.repository import Repository
from imgvault.core.verify import verify_asset
from imgvault.paths import (
    compressed_root,
    extended_path,
    normal_path,
    vault_dir,
    vault_subdir,
)

ISSUE_TEXT = {
    "manifest_missing": "清单数据库缺失",
    "db_open_failed": "清单数据库无法打开",
    "db_integrity_failed": "SQLite 完整性检查失败",
    "db_foreign_key_failed": "SQLite 外键检查失败",
    "schema_version_mismatch": "数据库 schema 版本不匹配",
    "asset_file_missing": "资产文件缺失",
    "asset_verify_failed": "资产验证失败",
    "delta_base_missing": "差异底图缺失",
    "delta_blob_missing": "差异残差文件缺失",
    "delta_sidecar_missing": "差异描述文件缺失",
    "thumbnail_missing": "缩略图缺失",
    "icc_missing": "ICC 文件缺失",
    "orphan_file": "孤立文件",
    "staging_leftover": "暂存目录残留",
    "pending_source_missing": "待清理源文件缺失",
}


@dataclass(slots=True)
class IntegrityIssue:
    code: str
    severity: str
    detail: str = ""
    asset_id: int | None = None
    path: str = ""
    repairable: bool = False


@dataclass(slots=True)
class IntegrityReport:
    root: str
    manifest_path: str
    ok: bool = True
    cancelled: bool = False
    schema_version: int | None = None
    expected_schema: int = SCHEMA_VERSION
    run_count: int = 0
    source_count: int = 0
    asset_count: int = 0
    checked_at: str = field(
        default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S")
    )
    duration_seconds: float = 0.0
    issues: list[IntegrityIssue] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for issue in self.issues if issue.severity == "warning")

    def repair_preview(self) -> list[str]:
        counts = Counter(issue.code for issue in self.issues)
        lines: list[str] = []
        if counts["thumbnail_missing"]:
            lines.append(
                f"缺失缩略图 {counts['thumbnail_missing']} 项："
                "可在设置页使用“补齐缺失缩略图”修复（delta 条目暂跳过）。"
            )
        manual = {
            "manifest_missing": "清单缺失",
            "db_open_failed": "数据库无法打开",
            "asset_file_missing": "资产文件缺失",
            "asset_verify_failed": "资产验证失败",
            "delta_base_missing": "差异底图缺失",
            "delta_blob_missing": "差异残差缺失",
            "delta_sidecar_missing": "差异描述缺失",
            "orphan_file": "孤立文件",
            "db_integrity_failed": "数据库完整性错误",
            "db_foreign_key_failed": "数据库外键错误",
            "schema_version_mismatch": "schema 版本不匹配",
        }
        manual_total = sum(counts[code] for code in manual)
        if manual_total:
            detail = "、".join(
                f"{label} {counts[code]}"
                for code, label in manual.items()
                if counts[code]
            )
            lines.append(f"{manual_total} 项需要人工处理：{detail}。不会自动删除任何文件。")
        if counts["staging_leftover"]:
            lines.append("暂存目录有残留文件：可在确认无运行任务后手动清理。")
        if counts["pending_source_missing"]:
            lines.append("存在待清理但已不存在的源文件：清理时会保留记录并报告。")
        if counts["icc_missing"]:
            lines.append(
                f"ICC 文件缺失 {counts['icc_missing']} 项：无法自动重建，需要人工处理。"
            )
        return lines or ["未发现可修复项目。"]

    def render_text(self) -> str:
        lines = [
            f"检查时间：{self.checked_at}",
            f"根目录：{self.root}",
            f"清单：{self.manifest_path}",
            f"运行 {self.run_count} · 源文件 {self.source_count} · 资产 {self.asset_count}",
            f"错误 {self.error_count} · 警告 {self.warning_count}"
            + (" · 已取消（结果不完整）" if self.cancelled else ""),
            "",
        ]
        if self.issues:
            for issue in self.issues:
                label = ISSUE_TEXT.get(issue.code, issue.code)
                path = f" [{issue.path}]" if issue.path else ""
                lines.append(
                    f"[{issue.severity}] {label}{path}"
                    + (f"：{issue.detail}" if issue.detail else "")
                )
        else:
            lines.append("未发现问题。")
        lines.append("")
        lines.append("修复预览：")
        lines.extend(self.repair_preview())
        return "\n".join(lines)


def check_library(
    root: str | os.PathLike[str],
    *,
    verify_pixels: bool = True,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: threading.Event | None = None,
) -> IntegrityReport:
    started = time.monotonic()
    root_path = Path(os.path.abspath(os.fspath(root)))
    manifest = vault_dir(root_path) / "manifest.sqlite3"
    report = IntegrityReport(
        root=str(root_path),
        manifest_path=str(manifest),
    )

    def add(
        code: str,
        severity: str,
        detail: str = "",
        *,
        asset_id: int | None = None,
        path: str = "",
        repairable: bool = False,
    ) -> None:
        report.issues.append(
            IntegrityIssue(
                code=code,
                severity=severity,
                detail=detail,
                asset_id=asset_id,
                path=path,
                repairable=repairable,
            )
        )

    def should_cancel() -> bool:
        return bool(cancel is not None and cancel.is_set())

    if not manifest.is_file():
        add("manifest_missing", "error", "未找到 compressed/.imgvault/manifest.sqlite3")
        report.ok = False
        report.duration_seconds = time.monotonic() - started
        return report

    try:
        repo = Repository(str(manifest), readonly=True)
    except Exception as exc:
        add("db_open_failed", "error", str(exc))
        report.ok = False
        report.duration_seconds = time.monotonic() - started
        return report

    try:
        try:
            quick = repo.conn.execute("PRAGMA quick_check").fetchall()
            values = [str(row[0]) for row in quick]
            if values != ["ok"]:
                add("db_integrity_failed", "error", "; ".join(values)[:600])
        except Exception as exc:
            add("db_integrity_failed", "error", str(exc))

        try:
            for row in repo.conn.execute("PRAGMA foreign_key_check").fetchall():
                add(
                    "db_foreign_key_failed",
                    "error",
                    f"table={row[0]} rowid={row[1]} parent={row[2]}",
                )
        except Exception as exc:
            add("db_foreign_key_failed", "error", str(exc))

        try:
            row = repo.conn.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
            report.schema_version = int(row["version"]) if row else None
        except Exception:
            report.schema_version = None
        if report.schema_version != SCHEMA_VERSION:
            add(
                "schema_version_mismatch",
                "error",
                f"当前 {report.schema_version}，期望 {SCHEMA_VERSION}",
            )

        try:
            report.run_count = int(
                repo.conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
            )
            report.source_count = int(
                repo.conn.execute("SELECT COUNT(*) AS n FROM sources").fetchone()["n"]
            )
            report.asset_count = int(
                repo.conn.execute("SELECT COUNT(*) AS n FROM assets").fetchone()["n"]
            )
        except Exception as exc:
            add("db_integrity_failed", "error", f"读取统计失败：{exc}")

        compressed = compressed_root(root_path)
        assets = repo.get_all_assets()
        memo: dict[int, tuple[bool, str]] = {}
        referenced: set[str] = set()
        total = len(assets)
        for index, asset in enumerate(assets, 1):
            if should_cancel():
                report.cancelled = True
                break
            referenced.add(Path(asset.rel_path).as_posix())
            if asset.sidecar_rel_path:
                referenced.add(Path(asset.sidecar_rel_path).as_posix())
            if asset.delta_blob:
                referenced.add(Path(asset.delta_blob).as_posix())

            if asset.kind == "delta":
                structural_ok = True
                if not asset.base_asset_id:
                    add(
                        "delta_base_missing",
                        "error",
                        "未记录底图 ID",
                        asset_id=asset.id,
                    )
                    structural_ok = False
                else:
                    base = repo.get_asset(asset.base_asset_id)
                    if base is None:
                        add(
                            "delta_base_missing",
                            "error",
                            f"底图 #{asset.base_asset_id} 不存在",
                            asset_id=asset.id,
                        )
                        structural_ok = False
                if not asset.delta_blob:
                    add(
                        "delta_blob_missing",
                        "error",
                        "未记录残差路径",
                        asset_id=asset.id,
                    )
                    structural_ok = False
                elif not (compressed / asset.delta_blob).is_file():
                    add(
                        "delta_blob_missing",
                        "error",
                        asset.delta_blob,
                        asset_id=asset.id,
                        path=asset.delta_blob,
                    )
                    structural_ok = False
                if not asset.sidecar_rel_path:
                    add(
                        "delta_sidecar_missing",
                        "error",
                        "未记录 sidecar 路径",
                        asset_id=asset.id,
                    )
                    structural_ok = False
                elif not (compressed / asset.sidecar_rel_path).is_file():
                    add(
                        "delta_sidecar_missing",
                        "error",
                        asset.sidecar_rel_path,
                        asset_id=asset.id,
                        path=asset.sidecar_rel_path,
                    )
                    structural_ok = False
                if structural_ok and verify_pixels:
                    ok, code = verify_asset(repo, compressed, asset.id, memo)
                    if not ok:
                        add(
                            "asset_verify_failed",
                            "error",
                            code,
                            asset_id=asset.id,
                            path=asset.rel_path,
                        )
            else:
                if not (compressed / asset.rel_path).is_file():
                    add(
                        "asset_file_missing",
                        "error",
                        asset.rel_path,
                        asset_id=asset.id,
                        path=asset.rel_path,
                    )
                elif verify_pixels:
                    ok, code = verify_asset(repo, compressed, asset.id, memo)
                    if not ok:
                        add(
                            "asset_verify_failed",
                            "error",
                            code,
                            asset_id=asset.id,
                            path=asset.rel_path,
                        )

            thumb = asset.thumb_path or ""
            if not thumb or not os.path.isfile(extended_path(thumb)):
                add(
                    "thumbnail_missing",
                    "warning",
                    "未生成或文件丢失",
                    asset_id=asset.id,
                    path=asset.rel_path,
                    repairable=True,
                )
            icc = asset.icc_path or ""
            if icc and not os.path.isfile(extended_path(icc)):
                add(
                    "icc_missing",
                    "warning",
                    "已记录但文件丢失",
                    asset_id=asset.id,
                    path=asset.rel_path,
                )
            if progress is not None:
                progress(index, total, asset.rel_path)

        if not report.cancelled:
            try:
                for row in repo.conn.execute(
                    "SELECT marker_rel_path FROM aliases"
                ).fetchall():
                    marker = str(row["marker_rel_path"] or "")
                    if marker:
                        referenced.add(Path(marker).as_posix())
            except Exception as exc:
                add("db_integrity_failed", "error", f"读取 alias 失败：{exc}")

            referenced_norm = {os.path.normcase(path) for path in referenced}
            orphan_count = 0
            compressed_str = str(compressed)
            for dirpath, dirnames, filenames in os.walk(extended_path(compressed)):
                dirnames[:] = [name for name in dirnames if name != ".imgvault"]
                for name in filenames:
                    full = Path(normal_path(os.path.join(dirpath, name)))
                    try:
                        relative = full.relative_to(compressed).as_posix()
                    except ValueError:
                        continue
                    if os.path.normcase(relative) in referenced_norm:
                        continue
                    orphan_count += 1
                    if orphan_count <= 50:
                        add(
                            "orphan_file",
                            "warning",
                            "未被清单引用",
                            path=relative,
                        )
            if orphan_count > 50:
                add(
                    "orphan_file",
                    "warning",
                    f"另有 {orphan_count - 50} 个未列出的孤立文件",
                )

            staging = vault_subdir(root_path, "staging")
            if staging.is_dir():
                leftovers = sum(len(files) for _, _, files in os.walk(extended_path(staging)))
                if leftovers:
                    add(
                        "staging_leftover",
                        "warning",
                        f"暂存目录仍有 {leftovers} 个文件",
                        path=str(staging),
                    )

            try:
                pending = repo.conn.execute(
                    "SELECT rel_path, abs_path FROM sources WHERE cleanup_state='pending'"
                ).fetchall()
                missing = [
                    str(row["rel_path"])
                    for row in pending
                    if not os.path.isfile(extended_path(str(row["abs_path"])))
                ]
                if missing:
                    add(
                        "pending_source_missing",
                        "warning",
                        f"{len(missing)} 个待清理源文件不存在"
                        + ("；例：" + "、".join(missing[:5]) if missing else ""),
                    )
            except Exception as exc:
                add("db_integrity_failed", "error", f"读取待清理源失败：{exc}")
    finally:
        repo.close()

    report.ok = report.error_count == 0 and not report.cancelled
    report.duration_seconds = time.monotonic() - started
    return report