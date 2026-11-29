from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Callable
from pathlib import Path

from send2trash import send2trash

from imgvault.core.hashing import sha256_file
from imgvault.core.models import CleanupPlan, CleanupSummary, SourceRow
from imgvault.core.repository import Repository
from imgvault.core.verify import verify_asset, verify_source
from imgvault.paths import (
    ensure_dir,
    extended_path,
    failed_root,
    normal_path,
    rel_posix,
    unique_failed_path,
)

TRASH_STATUSES = ("success", "alias")


def plan_cleanup(
    repo: Repository,
    run_id: int,
    compressed_dir: str | os.PathLike[str],
    failed_dir: str | os.PathLike[str] | None = None,
) -> CleanupPlan:
    plan = CleanupPlan(run_id=run_id)
    for source in repo.get_sources_for_run(run_id):
        if source.cleanup_state != "pending":
            if source.status == "skipped":
                plan.keep_count += 1
            continue
        if source.status in TRASH_STATUSES:
            plan.trash_count += 1
            plan.bytes_trash += source.size
        elif source.status == "failed":
            plan.move_count += 1
            plan.bytes_move += source.size
        else:
            plan.keep_count += 1
        if not Path(source.abs_path).is_file():
            plan.problem_count += 1
            if len(plan.problems) < 100:
                plan.problems.append(f"{rel_posix(source.rel_path)}: 源文件已不存在")
    return plan


def execute_cleanup(
    repo: Repository,
    run_id: int,
    compressed_dir: str | os.PathLike[str],
    failed_dir: str | os.PathLike[str],
    *,
    progress: Callable[[int, int, str], None] | None = None,
    cancel: threading.Event | None = None,
    trash_func: Callable[[str], None] | None = None,
) -> CleanupSummary:
    trash = trash_func or send2trash
    sources = repo.cleanup_candidates(run_id)
    total = len(sources)
    skipped_row = repo.conn.execute(
        "SELECT COUNT(*) AS n FROM sources WHERE run_id=? AND status='skipped'",
        (run_id,),
    ).fetchone()
    summary = CleanupSummary(kept=int(skipped_row["n"]) if skipped_row else 0)
    memo: dict[int, tuple[bool, str]] = {}
    reserved: set[str] = set()

    def should_cancel() -> bool:
        return bool(cancel is not None and cancel.is_set())

    for index, source in enumerate(sources, 1):
        if should_cancel():
            break
        try:
            if source.status in TRASH_STATUSES:
                _trash_success(
                    repo, run_id, compressed_dir, source, trash, memo, summary
                )
            elif source.status == "failed":
                _move_failed(
                    repo, run_id, failed_dir, source, reserved, summary
                )
            else:
                repo.set_cleanup_state(source.id, "kept", "not_actionable")
                summary.kept += 1
        except Exception as exc:
            summary.errors.append(f"{rel_posix(source.rel_path)}: {exc}")
            repo.set_cleanup_state(source.id, "error", str(exc))
        if index % 10 == 0:
            repo.flush()
        if progress is not None:
            try:
                progress(index, total, rel_posix(source.rel_path))
            except Exception:
                pass
    repo.flush()
    remaining = repo.conn.execute(
        "SELECT COUNT(*) AS n FROM sources WHERE run_id=? AND cleanup_state='pending'",
        (run_id,),
    ).fetchone()
    pending_count = int(remaining["n"]) if remaining else 0
    if pending_count:
        repo.update_run(run_id, phase="cleanup", status="awaiting_cleanup")
    else:
        repo.update_run(run_id, phase="cleaned", status="completed")
    return summary


def _trash_success(
    repo: Repository,
    run_id: int,
    compressed_dir: str | os.PathLike[str],
    source: SourceRow,
    trash: Callable[[str], None],
    memo: dict[int, tuple[bool, str]],
    summary: CleanupSummary,
) -> None:
    source_ok, source_code = verify_source(source, require_hash=True)
    if not source_ok:
        state = "missing" if source_code == "source_missing" else "error"
        repo.set_cleanup_state(source.id, state, source_code)
        summary.errors.append(f"{rel_posix(source.rel_path)}: {source_code}")
        return
    if source.asset_id is None:
        repo.set_cleanup_state(source.id, "error", "asset_missing")
        summary.errors.append(f"{rel_posix(source.rel_path)}: asset_missing")
        return
    asset_ok, asset_code = verify_asset(repo, compressed_dir, source.asset_id, memo)
    if not asset_ok:
        repo.set_cleanup_state(source.id, "error", f"asset_{asset_code}")
        summary.errors.append(f"{rel_posix(source.rel_path)}: asset_{asset_code}")
        return
    try:
        trash(normal_path(source.abs_path))
    except Exception as exc:
        repo.set_cleanup_state(source.id, "error", f"recycle_failed: {exc}")
        summary.errors.append(f"{rel_posix(source.rel_path)}: 回收站失败 {exc}")
        return
    repo.record_cleanup(run_id, source.id, "trash", "done", source.sha256)
    summary.trashed += 1
    summary.bytes_trashed += source.size


def _move_failed(
    repo: Repository,
    run_id: int,
    failed_dir: str | os.PathLike[str],
    source: SourceRow,
    reserved: set[str],
    summary: CleanupSummary,
) -> None:
    src = Path(source.abs_path)
    if not src.is_file():
        repo.set_cleanup_state(source.id, "missing", "source_missing")
        summary.errors.append(f"{rel_posix(source.rel_path)}: source_missing")
        return
    try:
        hash_before = sha256_file(src)
    except OSError as exc:
        repo.set_cleanup_state(source.id, "error", f"source_unreadable: {exc}")
        summary.errors.append(f"{rel_posix(source.rel_path)}: 无法读取源文件 {exc}")
        return
    if source.sha256 and hash_before != source.sha256:
        repo.set_cleanup_state(source.id, "error", "source_sha_changed")
        summary.errors.append(f"{rel_posix(source.rel_path)}: 源文件已变化，未移动")
        return

    dest = unique_failed_path(failed_dir, source.rel_path, reserved)
    reserved.add(os.path.normcase(os.path.abspath(dest)))
    ensure_dir(dest.parent)
    try:
        _move_verified(src, dest, hash_before)
    except Exception as exc:
        repo.set_cleanup_state(source.id, "error", f"move_failed: {exc}")
        summary.errors.append(f"{rel_posix(source.rel_path)}: 移动失败 {exc}")
        return

    try:
        moved_ok = sha256_file(dest) == hash_before
    except OSError as exc:
        moved_ok = False
        detail = f"dest_unreadable: {exc}"
    else:
        detail = "" if moved_ok else "dest_hash_mismatch"
    if not moved_ok:
        repo.set_cleanup_state(source.id, "error", detail or "dest_hash_mismatch")
        summary.errors.append(f"{rel_posix(source.rel_path)}: 目标文件校验失败")
        return

    dest_rel = rel_posix(dest.relative_to(Path(failed_dir)))
    repo.record_cleanup(
        run_id,
        source.id,
        "move_failed",
        "done",
        hash_before,
        dest_path=dest_rel,
    )
    summary.moved_failed += 1
    summary.bytes_moved += source.size


def _move_verified(src: Path, dest: Path, expected_sha: str) -> None:
    try:
        same_volume = os.stat(extended_path(src)).st_dev == os.stat(
            extended_path(dest.parent)
        ).st_dev
    except OSError:
        same_volume = False
    if same_volume:
        os.replace(extended_path(src), extended_path(dest))
        if sha256_file(dest) != expected_sha:
            raise OSError("目标文件哈希不一致")
        return
    temp = dest.with_name(f".{dest.name}.part")
    try:
        shutil.copy2(extended_path(src), extended_path(temp))
        if sha256_file(temp) != expected_sha:
            raise OSError("复制后的临时文件哈希不一致")
        os.replace(extended_path(temp), extended_path(dest))
        if sha256_file(dest) != expected_sha:
            raise OSError("目标文件哈希不一致")
        os.unlink(extended_path(src))
    finally:
        if os.path.exists(extended_path(temp)):
            try:
                os.unlink(extended_path(temp))
            except OSError:
                pass
