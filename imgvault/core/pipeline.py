from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from multiprocessing import get_context
from pathlib import Path
from typing import Callable

from imgvault import VAULT_DIRNAME
from imgvault.config import DeltaLimits, PipelineConfig
from imgvault.core.codec import compress_file
from imgvault.core.delta import (
    alias_rel_path_for,
    blob_rel_path,
    build_sidecar,
    discard_delta_files,
    new_token,
    sidecar_bytes,
    sidecar_rel_path_for,
    write_sidecar,
)
from imgvault.core.models import (
    AssetRow,
    CompressResult,
    DeltaResult,
    PipelineResult,
    ScanItem,
)
from imgvault.core.repository import Repository
from imgvault.core.scanner import scan_tree
from imgvault.core.similarity import find_groups
from imgvault.core.verify import verify_asset
from imgvault.paths import (
    atomic_move,
    atomic_write_bytes,
    compressed_root,
    ensure_dir,
    extended_path,
    failed_root,
    format_bytes,
    is_drive_root,
    rel_posix,
    remove_file,
    set_mtime,
    unique_output_path,
    vault_dir,
    vault_subdir,
)
from imgvault.workers.tasks import DeltaJob, compress_task, delta_task


class PipelineError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


@dataclass(slots=True)
class PipelineHooks:
    progress: Callable[[str, int, int, str], None] | None = None
    log: Callable[[str], None] | None = None
    cancel: threading.Event | None = None


@dataclass(slots=True)
class _DeltaMeta:
    job: DeltaJob
    asset: AssetRow
    base: AssetRow
    group_id: int
    blob_rel: str
    sidecar_rel: str
    source_rel: str
    source_mtime_ns: int


def _worker_failure(item: ScanItem, exc: BaseException) -> CompressResult:
    return CompressResult(
        item=item,
        status="failed",
        reason_code="worker_crashed",
        reason_detail=repr(exc),
    )


class Pipeline:
    def __init__(
        self,
        root: str,
        config: PipelineConfig,
        *,
        hooks: PipelineHooks | None = None,
        allow_drive_root: bool = False,
        resume_run_id: int | None = None,
    ) -> None:
        self.root = os.path.abspath(os.fspath(root))
        self.config = config.clipped()
        self.hooks = hooks or PipelineHooks()
        self.allow_drive_root = allow_drive_root
        self.resume_run_id = resume_run_id
        self.compressed = compressed_root(self.root)
        self.failed = failed_root(self.root)
        self.vault = vault_dir(self.root)
        self.staging = vault_subdir(self.root, "staging")
        self._errors: list[str] = []
        self._warnings: list[str] = []
        self._success = 0
        self._failed = 0
        self._skipped = 0
        self._aliases = 0
        self._groups = 0
        self._delta_assets = 0
        self._delta_saved = 0

    def _is_cancelled(self) -> bool:
        cancel = self.hooks.cancel
        return bool(cancel is not None and cancel.is_set())

    def _progress(self, phase: str, done: int, total: int, message: str) -> None:
        if self.hooks.progress is None:
            return
        try:
            self.hooks.progress(phase, done, total, message)
        except Exception:
            pass

    def _log(self, message: str) -> None:
        if self.hooks.log is None:
            return
        try:
            self.hooks.log(message)
        except Exception:
            pass

    def _validate_root(self) -> None:
        if not os.path.isdir(extended_path(self.root)):
            raise PipelineError("root_missing", f"目录不存在: {self.root}")
        if is_drive_root(self.root) and not self.allow_drive_root:
            raise PipelineError(
                "drive_root_requires_confirmation",
                "处理盘符根目录需要用户显式确认",
            )
        parts = [part.lower() for part in Path(self.root).parts]
        if VAULT_DIRNAME in parts:
            raise PipelineError("root_is_vault", "不能把 .imgvault 内部目录作为处理根目录")

    def _clean_staging(self) -> None:
        ensure_dir(self.staging)
        try:
            entries = list(os.scandir(extended_path(self.staging)))
        except OSError as exc:
            self._warnings.append(f"清理暂存目录失败: {exc}")
            return
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    os.unlink(entry.path)
            except OSError:
                pass

    def run(self) -> PipelineResult:
        started = time.monotonic()
        if self.resume_run_id is not None:
            return self._run_resume(started)
        self._validate_root()
        ensure_dir(self.compressed)
        ensure_dir(self.failed)
        ensure_dir(self.vault)
        self._clean_staging()

        self._progress("scan", 0, 0, "正在扫描目录…")
        summary = scan_tree(
            self.root,
            self.config,
            cancel=self._is_cancelled,
            progress=lambda dirs, files, current: self._progress(
                "scan", dirs, 0, f"已扫描 {dirs} 个目录，发现 {files} 张图片"
            ),
        )
        for path, error in summary.errors:
            self._errors.append(f"无法访问 {path}: {error}")
        if summary.excluded_dirs:
            self._log(f"已跳过 {len(summary.excluded_dirs)} 个系统/隐藏目录")
        self._log(f"扫描完成：{len(summary.items)} 张图片，共 {format_bytes(summary.total_bytes)}")
        if self._is_cancelled():
            return PipelineResult(
                run_id=0,
                root=self.root,
                cancelled=True,
                phase="scan",
                errors=self._errors,
                elapsed_seconds=time.monotonic() - started,
            )

        repo = Repository(str(self.vault / "manifest.sqlite3"))
        run_id = 0
        cancelled = False
        try:
            run_id = repo.create_run(self.root, asdict(self.config))
            repo.add_sources(run_id, summary.items)
            repo.update_run(run_id, phase="compressing")
            source_map = repo.source_ids(run_id)

            output_plan: dict[str, Path] = {}
            reserved: set[str] = set()
            for item in summary.items:
                target = unique_output_path(self.compressed, item.rel_path, reserved)
                reserved.add(os.path.normcase(os.path.abspath(target)))
                output_plan[item.rel_path] = target

            self._compress_all(repo, run_id, summary.items, source_map, output_plan)
            if not self._is_cancelled():
                repo.update_run(run_id, phase="aliases")
                self._progress("aliases", 0, 1, "正在合并完全重复的图片…")
                self._aliases = self._apply_aliases(repo, run_id)
                repo.flush()
                if self._aliases:
                    self._log(f"合并了 {self._aliases} 张完全重复的图片（仅保留一份）")

            if not self._is_cancelled():
                repo.update_run(run_id, phase="groups")
                self._progress("groups", 0, 1, "正在检测相似图片…")
                found_groups, delta_count, delta_saved = self._process_groups(repo, run_id)
                self._groups = found_groups
                self._delta_assets = delta_count
                self._delta_saved = delta_saved
                repo.flush()
        except Exception:
            if run_id:
                try:
                    repo.update_run(run_id, phase="error", status="error", ended=True)
                except Exception:
                    pass
            raise
        finally:
            cancelled = self._is_cancelled()
            if run_id:
                try:
                    repo.finalize_cleanup_states(run_id)
                    pending = repo.conn.execute(
                        "SELECT COUNT(*) AS n FROM sources WHERE run_id=? AND cleanup_state='pending'",
                        (run_id,),
                    ).fetchone()
                    pending_count = int(pending["n"]) if pending else 0
                    if cancelled:
                        repo.update_run(run_id, phase="cancelled", status="cancelled", ended=True)
                    else:
                        status = "awaiting_cleanup" if pending_count else "completed"
                        repo.update_run(run_id, phase="ready", status=status, ended=True)
                    repo.flush()
                except Exception as exc:
                    self._warnings.append(f"结束状态写入失败: {exc}")
            repo.close()

        stats: dict = {}
        final_phase = "cancelled" if cancelled else "ready"
        if run_id:
            try:
                with Repository(str(self.vault / "manifest.sqlite3"), readonly=True) as reader:
                    stats = reader.stats_for_run(run_id)
            except Exception as exc:
                self._warnings.append(f"统计读取失败: {exc}")
        for message in self._warnings:
            self._log(message)
        self._progress(final_phase, 100, 100, "处理已取消" if cancelled else "处理完成")
        return PipelineResult(
            run_id=run_id,
            root=self.root,
            cancelled=cancelled,
            phase=final_phase,
            stats=stats,
            errors=self._errors,
            success=self._success,
            failed=self._failed,
            skipped=self._skipped,
            aliases=self._aliases,
            groups=self._groups,
            delta_assets=self._delta_assets,
            delta_saved=self._delta_saved,
            elapsed_seconds=time.monotonic() - started,
        )

    def _run_resume(self, started: float) -> PipelineResult:
        self._validate_root()
        manifest = self.vault / "manifest.sqlite3"
        if not manifest.is_file():
            raise PipelineError("resume_no_manifest", "当前目录没有可续跑的清单数据库")
        ensure_dir(self.compressed)
        ensure_dir(self.failed)
        ensure_dir(self.vault)
        self._clean_staging()

        run_id = int(self.resume_run_id)
        repo = Repository(str(manifest))
        cancelled = False
        started_processing = False
        try:
            run = repo.get_run(run_id)
            if run is None:
                raise PipelineError("resume_missing", "运行记录不存在")
            if os.path.normcase(os.path.abspath(str(run["root"]))) != os.path.normcase(
                self.root
            ):
                raise PipelineError("resume_root_mismatch", "运行根目录与当前目录不一致")
            if run["status"] == "completed" or run["phase"] in ("ready", "cleaned"):
                raise PipelineError("resume_finished", "该运行已经完成")
            self._load_resume_config(run)

            groups = int(
                repo.conn.execute(
                    "SELECT COUNT(*) AS n FROM groups WHERE run_id=?", (run_id,)
                ).fetchone()["n"]
            )
            aliases = int(
                repo.conn.execute(
                    """SELECT COUNT(*) AS n FROM aliases a
                       JOIN assets s ON s.id=a.asset_id WHERE s.run_id=?""",
                    (run_id,),
                ).fetchone()["n"]
            )
            deltas = int(
                repo.conn.execute(
                    "SELECT COUNT(*) AS n FROM assets WHERE run_id=? AND kind='delta'",
                    (run_id,),
                ).fetchone()["n"]
            )
            cleaned = int(
                repo.conn.execute(
                    "SELECT COUNT(*) AS n FROM sources WHERE run_id=? AND cleanup_state='done'",
                    (run_id,),
                ).fetchone()["n"]
            )
            if groups or aliases or deltas or cleaned:
                raise PipelineError(
                    "resume_not_available",
                    "该运行已进入分组/差异或清理阶段，暂不支持续跑",
                )
            sources = repo.get_sources_for_run(run_id)
            if any(source.status == "alias" for source in sources):
                raise PipelineError(
                    "resume_not_available", "该运行包含完全重复合并，暂不支持续跑"
                )

            repaired = 0
            for source in sources:
                if source.status != "success":
                    continue
                if source.asset_id is None:
                    self._reset_source_asset(repo, source)
                    repaired += 1
                    continue
                try:
                    ok, code = verify_asset(repo, self.compressed, source.asset_id)
                except Exception as exc:
                    ok, code = False, repr(exc)
                if not ok:
                    self._log(f"已完成资产验证失败，将重新处理 {source.rel_path}: {code}")
                    self._reset_source_asset(repo, source)
                    repaired += 1
            if repaired:
                self._log(f"发现 {repaired} 张已完成资产不可验证，已安排重新处理")

            sources = repo.get_sources_for_run(run_id)
            pending = [source for source in sources if source.status == "pending"]
            if not pending:
                raise PipelineError(
                    "resume_nothing", "没有未完成的图片；如需重新分析请开始新处理"
                )
            for source in pending:
                if source.cleanup_state != "pending":
                    repo.set_cleanup_state(source.id, "pending", "resume")

            items = [
                ScanItem(
                    abs_path=source.abs_path,
                    rel_path=source.rel_path,
                    ext=source.ext,
                    size=source.size,
                    mtime_ns=source.mtime_ns,
                )
                for source in pending
            ]
            output_plan: dict[str, Path] = {}
            reserved: set[str] = set()
            for item in items:
                target = unique_output_path(self.compressed, item.rel_path, reserved)
                reserved.add(os.path.normcase(os.path.abspath(target)))
                output_plan[item.rel_path] = target

            repo.update_run(run_id, phase="compressing", status="running")
            started_processing = True
            self._progress("compress", 0, len(items), "正在续跑未完成的图片…")
            self._compress_all(
                repo,
                run_id,
                items,
                repo.source_ids(run_id),
                output_plan,
            )

            if not self._is_cancelled():
                repo.update_run(run_id, phase="aliases")
                self._progress("aliases", 0, 1, "正在合并完全重复的图片…")
                self._aliases = self._apply_aliases(repo, run_id)
                repo.flush()

            if not self._is_cancelled():
                repo.update_run(run_id, phase="groups")
                self._progress("groups", 0, 1, "正在检测相似图片…")
                found_groups, delta_count, delta_saved = self._process_groups(repo, run_id)
                self._groups = found_groups
                self._delta_assets = delta_count
                self._delta_saved = delta_saved
                repo.flush()
        except Exception:
            if started_processing:
                try:
                    repo.update_run(run_id, phase="error", status="error", ended=True)
                except Exception:
                    pass
            raise
        finally:
            if started_processing:
                cancelled = self._is_cancelled()
                try:
                    repo.finalize_cleanup_states(run_id)
                    pending_row = repo.conn.execute(
                        "SELECT COUNT(*) AS n FROM sources WHERE run_id=? AND cleanup_state='pending'",
                        (run_id,),
                    ).fetchone()
                    pending_count = int(pending_row["n"]) if pending_row else 0
                    if cancelled:
                        repo.update_run(
                            run_id, phase="cancelled", status="cancelled", ended=True
                        )
                    else:
                        status = "awaiting_cleanup" if pending_count else "completed"
                        repo.update_run(run_id, phase="ready", status=status, ended=True)
                    repo.flush()
                except Exception as exc:
                    self._warnings.append(f"结束状态写入失败: {exc}")
            repo.close()

        stats: dict = {}
        final_phase = "cancelled" if cancelled else "ready"
        try:
            with Repository(str(manifest), readonly=True) as reader:
                stats = reader.stats_for_run(run_id)
        except Exception as exc:
            self._warnings.append(f"统计读取失败: {exc}")
        for message in self._warnings:
            self._log(message)
        self._progress(
            final_phase,
            100,
            100,
            "续跑已取消" if cancelled else "续跑完成",
        )
        return PipelineResult(
            run_id=run_id,
            root=self.root,
            cancelled=cancelled,
            phase=final_phase,
            stats=stats,
            errors=self._errors,
            success=self._success,
            failed=self._failed,
            skipped=self._skipped,
            aliases=self._aliases,
            groups=self._groups,
            delta_assets=self._delta_assets,
            delta_saved=self._delta_saved,
            elapsed_seconds=time.monotonic() - started,
        )

    def _load_resume_config(self, run: dict) -> None:
        try:
            saved = json.loads(run.get("config_json") or "{}")
        except (TypeError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        values = asdict(self.config)
        fields = PipelineConfig.__dataclass_fields__
        for name in fields:
            if name in saved:
                values[name] = saved[name]
        try:
            self.config = PipelineConfig(**values).clipped()
        except TypeError:
            pass

    def _reset_source_asset(self, repo: Repository, source) -> None:
        asset = repo.get_asset(source.asset_id) if source.asset_id else None
        if asset is not None:
            targets = [self.compressed / asset.rel_path]
            if asset.thumb_path:
                targets.append(Path(asset.thumb_path))
            if asset.icc_path:
                targets.append(Path(asset.icc_path))
            for target in targets:
                remove_file(target)
            repo.delete_asset(asset.id)
        repo.conn.execute(
            """UPDATE sources
               SET status='pending', reason_code='', reason_detail='', asset_id=NULL,
                   cleanup_state='pending', cleanup_detail=''
               WHERE id=?""",
            (source.id,),
        )
        repo.flush()

    def _compress_all(
        self,
        repo: Repository,
        run_id: int,
        items: list[ScanItem],
        source_map: dict[str, int],
        output_plan: dict[str, Path],
    ) -> None:
        total = len(items)
        if total == 0:
            return
        staging_run = str(ensure_dir(self.staging / f"run-{run_id}"))
        handled: set[str] = set()
        done = 0
        pending_flush = 0

        def handle(result: CompressResult) -> None:
            nonlocal done, pending_flush
            done += 1
            handled.add(result.item.abs_path)
            stored = True
            try:
                self._store_compression(repo, run_id, result, source_map, output_plan)
            except Exception as exc:
                stored = False
                self._errors.append(f"保存失败 {result.item.rel_path}: {exc}")
                source_id = source_map.get(result.item.abs_path)
                if source_id is not None:
                    repo.set_source_status(source_id, "failed", "store_failed", str(exc))
            if stored:
                if result.status == "success":
                    self._success += 1
                elif result.status == "failed":
                    self._failed += 1
                else:
                    self._skipped += 1
            pending_flush += 1
            if pending_flush >= 16:
                repo.flush()
                pending_flush = 0
            self._progress("compress", done, total, result.item.rel_path)

        workers = max(1, min(self.config.workers, total))

        def run_inline(remaining: list[ScanItem]) -> None:
            for item in remaining:
                if self._is_cancelled():
                    break
                try:
                    result = compress_file(item, self.config, staging_run)
                except BaseException as exc:
                    result = _worker_failure(item, exc)
                handle(result)

        if workers > 1:
            try:
                with ProcessPoolExecutor(
                    max_workers=workers, mp_context=get_context("spawn")
                ) as executor:
                    futures = {
                        executor.submit(compress_task, item, self.config, staging_run): item
                        for item in items
                    }
                    for future in as_completed(futures):
                        if self._is_cancelled():
                            for pending in futures:
                                pending.cancel()
                            break
                        item = futures[future]
                        try:
                            result = future.result()
                        except BaseException as exc:
                            result = _worker_failure(item, exc)
                        handle(result)
            except BaseException as exc:
                self._errors.append(f"并行压缩不可用，剩余文件改为单进程: {exc!r}")
                run_inline([item for item in items if item.abs_path not in handled])
        else:
            run_inline(items)
        repo.flush()

    def _store_compression(
        self,
        repo: Repository,
        run_id: int,
        result: CompressResult,
        source_map: dict[str, int],
        output_plan: dict[str, Path],
    ) -> None:
        source_id = source_map.get(result.item.abs_path)
        if source_id is None:
            raise PipelineError("source_missing", result.item.abs_path)
        if result.source_sha256:
            repo.set_source_hash(source_id, result.source_sha256)
        if result.status == "failed":
            repo.set_source_status(
                source_id, "failed", result.reason_code or "failed", result.reason_detail
            )
            return
        if result.status == "skipped":
            repo.set_source_status(
                source_id, "skipped", result.reason_code or "skipped", result.reason_detail
            )
            return
        if result.status != "success":
            repo.set_source_status(source_id, "failed", "unknown_result", result.status)
            return

        output_path = output_plan[result.item.rel_path]
        ensure_dir(output_path.parent)
        atomic_move(result.temp_path, output_path)
        set_mtime(output_path, result.item.mtime_ns)
        rel_path = rel_posix(output_path.relative_to(self.compressed))

        token = uuid.uuid4().hex
        thumb_path: str | None = None
        if result.thumb_bytes:
            thumb_abs = vault_subdir(self.root, "thumbs") / token[:2] / f"{token}.jpg"
            try:
                atomic_write_bytes(thumb_abs, result.thumb_bytes)
                thumb_path = str(thumb_abs)
            except OSError as exc:
                self._warnings.append(f"缩略图写入失败 {rel_path}: {exc}")

        icc_path: str | None = None
        if result.icc_temp_path:
            icc_abs = vault_subdir(self.root, "icc") / token[:2] / f"{token}.icc"
            try:
                ensure_dir(icc_abs.parent)
                atomic_move(result.icc_temp_path, icc_abs)
                icc_path = str(icc_abs)
            except OSError as exc:
                self._warnings.append(f"ICC 保存失败 {rel_path}: {exc}")

        asset_id = repo.add_asset(
            run_id=run_id,
            kind="full",
            rel_path=rel_path,
            source_rel_path=rel_posix(result.item.rel_path),
            width=result.width,
            height=result.height,
            has_alpha=result.has_alpha,
            phash_hex=result.phash_hex,
            dhash_hex=result.dhash_hex,
            pixel_hash=result.pixel_hash,
            file_sha256=result.file_sha256,
            target_webp_size=result.output_size,
            source_mtime_ns=result.item.mtime_ns,
            icc_path=icc_path,
            thumb_path=thumb_path,
        )
        repo.set_source_status(source_id, "success", asset_id=asset_id)

    def _apply_aliases(self, repo: Repository, run_id: int) -> int:
        sources = repo.get_sources_for_run(run_id)
        by_asset = {source.asset_id: source for source in sources if source.asset_id is not None}
        assets = repo.get_assets_for_run(run_id, kind="full")
        buckets: dict[str, list[AssetRow]] = {}
        for asset in assets:
            if asset.pixel_hash:
                buckets.setdefault(asset.pixel_hash, []).append(asset)

        count = 0
        for pixel_hash, bucket in buckets.items():
            if len(bucket) < 2:
                continue
            canonical = min(bucket, key=lambda a: (a.target_webp_size, a.rel_path.lower()))
            for duplicate in bucket:
                if duplicate.id == canonical.id:
                    continue
                source = by_asset.get(duplicate.id)
                if source is None:
                    continue
                marker_rel = alias_rel_path_for(duplicate.rel_path)
                marker_abs = self.compressed / marker_rel
                document = {
                    "format": "imgvault-alias",
                    "version": 1,
                    "asset": canonical.rel_path,
                    "source": rel_posix(source.rel_path),
                    "pixel_hash": pixel_hash,
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
                try:
                    atomic_write_bytes(
                        marker_abs,
                        json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"),
                    )
                except OSError as exc:
                    self._errors.append(f"别名标记写入失败 {marker_rel}: {exc}")
                    continue
                remove_file(self.compressed / duplicate.rel_path)
                if duplicate.icc_path:
                    remove_file(duplicate.icc_path)
                if duplicate.thumb_path:
                    remove_file(duplicate.thumb_path)
                repo.add_alias(canonical.id, rel_posix(source.rel_path), marker_rel)
                repo.set_source_status(
                    source.id,
                    "alias",
                    "duplicate",
                    f"与 {canonical.rel_path} 完全相同",
                    canonical.id,
                )
                repo.delete_asset(duplicate.id)
                count += 1
        return count

    def _process_groups(self, repo: Repository, run_id: int) -> tuple[int, int, int]:
        assets = repo.get_assets_for_run(run_id, kind="full")
        if len(assets) < 2:
            self._progress("groups", 1, 1, "没有足够图片进行相似检测")
            return 0, 0, 0
        found = find_groups(assets, self.config.similarity_threshold)
        assets_by_id = {asset.id: asset for asset in assets}
        sources = repo.get_sources_for_run(run_id)
        source_by_asset = {
            source.asset_id: source for source in sources if source.asset_id is not None
        }
        delta_max_pixels = min(DeltaLimits().max_pixels, self.config.max_pixels)

        metas: list[_DeltaMeta] = []
        group_savings: dict[int, int] = {}
        for group in found:
            group_id = repo.add_group(
                run_id=run_id,
                base_asset_id=group.base_id,
                member_count=group.size,
                hamming_max=group.hamming_max,
                estimated_savings=0,
            )
            for asset_id in group.member_ids:
                repo.set_asset_group(asset_id, group_id)
            group_savings[group_id] = 0
            if not self.config.delta_enabled:
                continue
            base = assets_by_id[group.base_id]
            for asset_id in group.member_ids:
                if asset_id == group.base_id:
                    continue
                target = assets_by_id.get(asset_id)
                if target is None:
                    continue
                if (
                    target.width != base.width
                    or target.height != base.height
                    or target.has_alpha != base.has_alpha
                ):
                    continue
                if target.width * target.height > delta_max_pixels:
                    continue
                base_abs = self.compressed / base.rel_path
                target_abs = self.compressed / target.rel_path
                if not os.path.isfile(extended_path(base_abs)) or not os.path.isfile(
                    extended_path(target_abs)
                ):
                    continue
                token = new_token()
                blob_rel = blob_rel_path(token)
                source = source_by_asset.get(target.id)
                metas.append(
                    _DeltaMeta(
                        job=DeltaJob(
                            asset_id=target.id,
                            base_webp=str(base_abs),
                            target_webp=str(target_abs),
                            target_webp_size=target.target_webp_size,
                            blob_path=str(self.compressed / blob_rel),
                            ratio=self.config.delta_ratio,
                            min_saving=self.config.delta_min_saving,
                            max_pixels=delta_max_pixels,
                        ),
                        asset=target,
                        base=base,
                        group_id=group_id,
                        blob_rel=blob_rel,
                        sidecar_rel=sidecar_rel_path_for(target.rel_path),
                        source_rel=rel_posix(source.rel_path) if source else target.rel_path,
                        source_mtime_ns=source.mtime_ns if source else target.source_mtime_ns,
                    )
                )
        repo.flush()
        self._log(f"检测到 {len(found)} 组相似图片，{len(metas)} 张可尝试差异存储")
        if not metas:
            self._progress("groups", 1, 1, "相似检测完成")
            return len(found), 0, 0

        handled_ids: set[int] = set()
        delta_count = 0
        delta_saved = 0
        done = 0
        pending_flush = 0

        def handle(asset_id: int, result: DeltaResult, meta: _DeltaMeta) -> None:
            nonlocal delta_count, delta_saved, pending_flush
            handled_ids.add(asset_id)
            if not result.ok:
                return
            document = build_sidecar(
                asset_rel_path=meta.asset.rel_path,
                base_rel_path=meta.base.rel_path,
                blob_rel_path_value=meta.blob_rel,
                result=result,
                source_rel_path=meta.source_rel,
                source_mtime_ns=meta.source_mtime_ns,
            )
            payload = sidecar_bytes(document)
            effective = result.container_size + len(payload)
            saving = meta.asset.target_webp_size - effective
            if (
                effective > int(meta.asset.target_webp_size * self.config.delta_ratio)
                or saving < self.config.delta_min_saving
            ):
                discard_delta_files(result.blob_path)
                return
            sidecar_abs = self.compressed / meta.sidecar_rel
            try:
                write_sidecar(str(sidecar_abs), document)
            except OSError as exc:
                discard_delta_files(result.blob_path)
                self._errors.append(f"差异描述写入失败 {meta.sidecar_rel}: {exc}")
                return
            repo.update_asset_delta(
                asset_id=asset_id,
                blob_rel_path=meta.blob_rel,
                sidecar_rel_path=meta.sidecar_rel,
                delta_sha256=result.blob_sha256,
                delta_size=result.container_size,
                base_asset_id=meta.base.id,
                base_pixel_hash=result.base_pixel_hash,
            )
            repo.flush()
            remove_file(self.compressed / meta.asset.rel_path)
            group_savings[meta.group_id] = group_savings.get(meta.group_id, 0) + saving
            delta_count += 1
            delta_saved += saving
            pending_flush += 1
            if pending_flush >= 8:
                for gid, value in group_savings.items():
                    if value:
                        repo.update_group_savings(gid, value)
                repo.flush()
                pending_flush = 0

        def run_inline(pending_metas: list[_DeltaMeta]) -> None:
            nonlocal done
            for meta in pending_metas:
                if self._is_cancelled():
                    break
                if meta.asset.id in handled_ids:
                    continue
                done += 1
                try:
                    asset_id, result = delta_task(meta.job)
                except BaseException as exc:
                    handled_ids.add(meta.asset.id)
                    self._errors.append(f"差异任务失败 {meta.asset.rel_path}: {exc!r}")
                    self._progress("delta", done, len(metas), meta.asset.rel_path)
                    continue
                handle(asset_id, result, meta)
                self._progress("delta", done, len(metas), meta.asset.rel_path)

        if self.config.delta_workers > 1 and len(metas) > 1:
            try:
                with ProcessPoolExecutor(
                    max_workers=min(self.config.delta_workers, len(metas)),
                    mp_context=get_context("spawn"),
                ) as executor:
                    by_asset = {meta.asset.id: meta for meta in metas}
                    futures = {
                        executor.submit(delta_task, meta.job): meta.asset.id for meta in metas
                    }
                    for future in as_completed(futures):
                        if self._is_cancelled():
                            for pending in futures:
                                pending.cancel()
                            break
                        asset_id = futures[future]
                        meta = by_asset[asset_id]
                        done += 1
                        try:
                            result_asset_id, result = future.result()
                        except BaseException as exc:
                            handled_ids.add(asset_id)
                            self._errors.append(f"差异任务失败 {meta.asset.rel_path}: {exc!r}")
                            self._progress("delta", done, len(metas), meta.asset.rel_path)
                            continue
                        handle(result_asset_id, result, meta)
                        self._progress("delta", done, len(metas), meta.asset.rel_path)
            except BaseException as exc:
                self._errors.append(f"并行差异存储不可用，剩余任务改为单进程: {exc!r}")
                run_inline([meta for meta in metas if meta.asset.id not in handled_ids])
        else:
            run_inline(metas)

        for gid, value in group_savings.items():
            repo.update_group_savings(gid, value)
        repo.flush()
        self._progress("delta", len(metas), len(metas), "差异存储完成")
        return len(found), delta_count, delta_saved
