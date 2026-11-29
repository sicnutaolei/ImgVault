from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal, Slot

from imgvault.config import PipelineConfig
from imgvault.core.backup import backup_manifest, restore_manifest
from imgvault.core.cleanup import execute_cleanup
from imgvault.core.export import export_asset, remove_asset
from imgvault.core.integrity import check_library
from imgvault.core.library import materialize_asset, materialize_group
from imgvault.core.pipeline import Pipeline, PipelineError, PipelineHooks
from imgvault.core.repository import Repository
from imgvault.core.relocate import RelocationPlan, execute_relocation
from imgvault.core.scanner import scan_tree
from imgvault.core.thumbs import backfill_thumbnails
from imgvault.core.verify import verify_asset
from imgvault.paths import compressed_root, ensure_dir, failed_root, format_bytes, vault_dir


class _ScanWorker(QObject):
    done = Signal(object)
    failed = Signal(str, str)

    def __init__(self, root: str, config: PipelineConfig, cancel: threading.Event) -> None:
        super().__init__()
        self.root = root
        self.config = config
        self.cancel = cancel

    @Slot()
    def run(self) -> None:
        try:
            summary = scan_tree(
                self.root,
                self.config,
                cancel=self.cancel.is_set,
                progress=lambda dirs, files, current: None,
            )
        except BaseException as exc:
            self.failed.emit("scan_failed", repr(exc))
            return
        self.done.emit({"summary": summary, "cancelled": self.cancel.is_set()})


class _PipelineWorker(QObject):
    progress = Signal(str, int, int, str)
    log = Signal(str)
    done = Signal(object)
    failed = Signal(str, str)

    def __init__(
        self,
        root: str,
        config: PipelineConfig,
        allow_drive_root: bool,
        cancel: threading.Event,
        resume_run_id: int | None = None,
    ) -> None:
        super().__init__()
        self.root = root
        self.config = config
        self.allow_drive_root = allow_drive_root
        self.cancel = cancel
        self.resume_run_id = resume_run_id

    @Slot()
    def run(self) -> None:
        try:
            pipeline = Pipeline(
                self.root,
                self.config,
                hooks=PipelineHooks(
                    progress=lambda phase, done, total, message: self.progress.emit(
                        phase, done, total, message
                    ),
                    log=self.log.emit,
                    cancel=self.cancel,
                ),
                allow_drive_root=self.allow_drive_root,
                resume_run_id=self.resume_run_id,
            )
            result = pipeline.run()
        except PipelineError as exc:
            self.failed.emit(exc.code, exc.detail)
        except BaseException as exc:
            self.failed.emit("pipeline_failed", repr(exc))
        else:
            self.done.emit(result)


class _CleanupWorker(QObject):
    progress = Signal(str, int, int, str)
    log = Signal(str)
    done = Signal(object)
    failed = Signal(str, str)

    def __init__(self, root: str, run_id: int, cancel: threading.Event) -> None:
        super().__init__()
        self.root = root
        self.run_id = run_id
        self.cancel = cancel

    @Slot()
    def run(self) -> None:
        db_path = str(vault_dir(self.root) / "manifest.sqlite3")
        repo: Repository | None = None
        try:
            repo = Repository(db_path)
            repo.mark_interrupted_runs(self.root)
            summary = execute_cleanup(
                repo,
                self.run_id,
                compressed_root(self.root),
                failed_root(self.root),
                progress=lambda done, total, message: self.progress.emit(
                    "cleanup", done, total, message
                ),
                cancel=self.cancel,
            )
        except BaseException as exc:
            self.failed.emit("cleanup_failed", repr(exc))
        else:
            self.done.emit(summary)
        finally:
            if repo is not None:
                repo.close()


class _AssetWorker(QObject):
    done = Signal(str, object)
    failed = Signal(str, str)

    def __init__(
        self,
        op: str,
        root: str,
        asset_id: int,
        dest: str = "",
    ) -> None:
        super().__init__()
        self.op = op
        self.root = root
        self.asset_id = asset_id
        self.dest = dest

    @Slot()
    def run(self) -> None:
        db_path = str(vault_dir(self.root) / "manifest.sqlite3")
        repo: Repository | None = None
        try:
            repo = Repository(db_path, readonly=self.op == "verify")
            compressed = compressed_root(self.root)
            if self.op == "verify":
                ok, code = verify_asset(repo, compressed, self.asset_id)
                payload: Any = {"ok": ok, "code": code}
            elif self.op == "materialize":
                payload = materialize_asset(repo, compressed, self.asset_id)
            elif self.op == "export":
                payload = export_asset(repo, compressed, self.asset_id, self.dest)
            elif self.op == "remove":
                payload = remove_asset(repo, compressed, self.asset_id)
            else:
                raise ValueError(self.op)
        except BaseException as exc:
            self.failed.emit(self.op, repr(exc))
        else:
            self.done.emit(self.op, payload)
        finally:
            if repo is not None:
                repo.close()


class _GroupWorker(QObject):
    done = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, op: str, root: str, group_id: int, value: bool = False) -> None:
        super().__init__()
        self.op = op
        self.root = root
        self.group_id = group_id
        self.value = value

    @Slot()
    def run(self) -> None:
        db_path = str(vault_dir(self.root) / "manifest.sqlite3")
        repo: Repository | None = None
        try:
            repo = Repository(db_path)
            if self.op == "group_materialize":
                payload: Any = materialize_group(repo, compressed_root(self.root), self.group_id)
            elif self.op == "group_ignore":
                repo.set_group_ignored(self.group_id, self.value)
                payload = self.value
            else:
                raise ValueError(self.op)
        except BaseException as exc:
            self.failed.emit(self.op, repr(exc))
        else:
            self.done.emit(self.op, payload)
        finally:
            if repo is not None:
                repo.close()


class _ThumbBackfillWorker(QObject):
    progress = Signal(str, int, int, str)
    done = Signal(object)
    failed = Signal(str, str)

    def __init__(self, root: str, cancel: threading.Event) -> None:
        super().__init__()
        self.root = root
        self.cancel = cancel

    @Slot()
    def run(self) -> None:
        db_path = str(vault_dir(self.root) / "manifest.sqlite3")
        repo: Repository | None = None
        try:
            repo = Repository(db_path)
            result = backfill_thumbnails(
                repo,
                self.root,
                progress=lambda done, total, message: self.progress.emit(
                    "thumb_backfill", done, total, message
                ),
                cancel=self.cancel,
            )
        except BaseException as exc:
            self.failed.emit("thumb_backfill", repr(exc))
        else:
            self.done.emit(result)
        finally:
            if repo is not None:
                repo.close()


class _RelocateWorker(QObject):
    done = Signal(object)
    failed = Signal(str, str)

    def __init__(self, plan: RelocationPlan) -> None:
        super().__init__()
        self.plan = plan

    @Slot()
    def run(self) -> None:
        try:
            result = execute_relocation(self.plan)
        except BaseException as exc:
            self.failed.emit("relocate", repr(exc))
        else:
            self.done.emit(result)


class _IntegrityWorker(QObject):
    progress = Signal(str, int, int, str)
    done = Signal(object)
    failed = Signal(str, str)

    def __init__(self, root: str, cancel: threading.Event) -> None:
        super().__init__()
        self.root = root
        self.cancel = cancel

    @Slot()
    def run(self) -> None:
        try:
            report = check_library(
                self.root,
                progress=lambda done, total, message: self.progress.emit(
                    "integrity", done, total, message
                ),
                cancel=self.cancel,
            )
        except BaseException as exc:
            self.failed.emit("integrity", repr(exc))
        else:
            self.done.emit(report)


class _BackupWorker(QObject):
    done = Signal(object)
    failed = Signal(str, str)

    def __init__(self, root: str, destination: str) -> None:
        super().__init__()
        self.root = root
        self.destination = destination

    @Slot()
    def run(self) -> None:
        try:
            result = backup_manifest(self.root, self.destination)
        except BaseException as exc:
            self.failed.emit("backup", repr(exc))
        else:
            self.done.emit(result)


class _RestoreWorker(QObject):
    done = Signal(object)
    failed = Signal(str, str)

    def __init__(self, root: str, backup_path: str, expected_sha256: str) -> None:
        super().__init__()
        self.root = root
        self.backup_path = backup_path
        self.expected_sha256 = expected_sha256

    @Slot()
    def run(self) -> None:
        try:
            result = restore_manifest(
                self.root, self.backup_path, self.expected_sha256
            )
        except BaseException as exc:
            self.failed.emit("restore", repr(exc))
        else:
            self.done.emit(result)


class JobController(QObject):
    busy_changed = Signal(bool)
    scan_finished = Signal(object)
    pipeline_finished = Signal(object)
    cleanup_finished = Signal(object)
    task_finished = Signal(str, object)
    task_failed = Signal(str, str)
    pipeline_failed = Signal(str, str)
    cleanup_failed = Signal(str, str)
    progress = Signal(str, int, int, str)
    log = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: QThread | None = None
        self._worker: QObject | None = None
        self._cancel = threading.Event()
        self._kind = ""
        self._audit_path: Path | None = None
        self._audit_lock = threading.Lock()

    @property
    def busy(self) -> bool:
        return self._thread is not None

    @property
    def current_kind(self) -> str:
        return self._kind

    def cancel(self) -> None:
        self._cancel.set()

    def shutdown(self, timeout_ms: int = 4000) -> bool:
        if self._thread is None:
            return True
        self._cancel.set()
        return bool(self._thread.wait(timeout_ms))

    def _audit(self, message: str) -> None:
        if self._audit_path is None:
            return
        stamp = time.strftime("%H:%M:%S")
        try:
            with self._audit_lock:
                with open(self._audit_path, "a", encoding="utf-8") as handle:
                    handle.write(f"{stamp} {message}\n")
        except OSError:
            pass

    def _open_audit(self, root: str) -> None:
        try:
            directory = ensure_dir(vault_dir(root) / "logs")
            self._audit_path = directory / time.strftime("run-%Y%m%d-%H%M%S.log")
            self._audit(f"会话开始：{root}")
        except OSError:
            self._audit_path = None

    def _start(self, kind: str, worker: QObject) -> bool:
        if self._thread is not None:
            return False
        self._kind = kind
        self._cancel = getattr(worker, "cancel", threading.Event())
        if kind == "pipeline":
            self._open_audit(getattr(worker, "root", ""))

        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        if hasattr(worker, "op"):
            worker.done.connect(self._on_op_done)
        else:
            worker.done.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.done.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(worker.deleteLater)
        if hasattr(worker, "progress"):
            worker.progress.connect(self.progress.emit)
        if hasattr(worker, "log"):
            worker.log.connect(self._on_worker_log)
        self._thread = thread
        self._worker = worker
        thread.start()
        self.busy_changed.emit(True)
        return True

    @Slot(str)
    def _on_worker_log(self, message: str) -> None:
        self._audit(message)
        self.log.emit(message)

    @Slot(str, int, int, str)
    def _on_progress(self, phase: str, done: int, total: int, message: str) -> None:
        self.progress.emit(phase, done, total, message)

    @Slot(object)
    def _on_done(self, payload: object) -> None:
        kind = self._kind
        if kind == "scan":
            self.scan_finished.emit(payload)
        elif kind == "pipeline":
            self._audit("处理完成")
            self.pipeline_finished.emit(payload)
        elif kind == "cleanup":
            self._audit("清理完成")
            self.cleanup_finished.emit(payload)
        else:
            self._audit(f"任务完成：{kind}")
            self.task_finished.emit(str(kind), payload)

    @Slot(str, object)
    def _on_op_done(self, op: str, payload: object) -> None:
        self._audit(f"任务完成：{op}")
        self.task_finished.emit(str(op), payload)

    @Slot(str, str)
    def _on_failed(self, code: str, detail: str) -> None:
        kind = self._kind
        self._audit(f"任务失败：{kind} {code} {detail}")
        if kind == "pipeline":
            self.pipeline_failed.emit(code, detail)
        elif kind == "cleanup":
            self.cleanup_failed.emit(code, detail)
        elif kind == "scan":
            self.task_failed.emit("scan", detail or code)
        else:
            op = getattr(self._worker, "op", kind)
            self.task_failed.emit(str(op), detail or code)

    @Slot()
    def _on_thread_finished(self) -> None:
        self._thread = None
        self._worker = None
        self._kind = ""
        self.busy_changed.emit(False)

    # -- public operations ------------------------------------------------

    def start_scan(self, root: str, config: PipelineConfig) -> bool:
        worker = _ScanWorker(root, config, threading.Event())
        if not self._start("scan", worker):
            return False
        return True

    def start_pipeline(
        self, root: str, config: PipelineConfig, allow_drive_root: bool
    ) -> bool:
        worker = _PipelineWorker(root, config, allow_drive_root, threading.Event())
        # the worker's event must be shared with controller.cancel()
        return self._start_with_cancel("pipeline", worker)

    def start_resume_pipeline(
        self,
        root: str,
        run_id: int,
        config: PipelineConfig,
        allow_drive_root: bool = False,
    ) -> bool:
        worker = _PipelineWorker(
            root,
            config,
            allow_drive_root,
            threading.Event(),
            resume_run_id=run_id,
        )
        return self._start_with_cancel("pipeline", worker)

    def _start_with_cancel(self, kind: str, worker: QObject) -> bool:
        if self._thread is not None:
            return False
        self._kind = kind
        self._cancel = getattr(worker, "cancel")
        if kind == "pipeline":
            self._open_audit(getattr(worker, "root", ""))
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        if hasattr(worker, "op"):
            worker.done.connect(self._on_op_done)
        else:
            worker.done.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.done.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(worker.deleteLater)
        if hasattr(worker, "progress"):
            worker.progress.connect(self.progress.emit)
        if hasattr(worker, "log"):
            worker.log.connect(self._on_worker_log)
        self._thread = thread
        self._worker = worker
        thread.start()
        self.busy_changed.emit(True)
        return True

    def start_cleanup(self, root: str, run_id: int) -> bool:
        worker = _CleanupWorker(root, run_id, threading.Event())
        return self._start_with_cancel("cleanup", worker)

    def start_thumbnail_backfill(self, root: str) -> bool:
        worker = _ThumbBackfillWorker(root, threading.Event())
        return self._start_with_cancel("thumb_backfill", worker)

    def start_relocate_library(self, plan: RelocationPlan) -> bool:
        return self._start("relocate", _RelocateWorker(plan))

    def start_integrity_check(self, root: str) -> bool:
        worker = _IntegrityWorker(root, threading.Event())
        return self._start_with_cancel("integrity", worker)

    def start_backup_manifest(self, root: str, destination: str) -> bool:
        return self._start("backup", _BackupWorker(root, destination))

    def start_restore_manifest(
        self, root: str, backup_path: str, expected_sha256: str
    ) -> bool:
        return self._start(
            "restore", _RestoreWorker(root, backup_path, expected_sha256)
        )

    def start_verify(self, root: str, asset_id: int) -> bool:
        return self._start("verify", _AssetWorker("verify", root, asset_id))

    def start_materialize(self, root: str, asset_id: int) -> bool:
        return self._start("materialize", _AssetWorker("materialize", root, asset_id))

    def start_export(self, root: str, asset_id: int, dest: str) -> bool:
        return self._start("export", _AssetWorker("export", root, asset_id, dest))

    def start_remove_asset(self, root: str, asset_id: int) -> bool:
        return self._start("remove", _AssetWorker("remove", root, asset_id))

    def start_group_materialize(self, root: str, group_id: int) -> bool:
        return self._start(
            "group_materialize", _GroupWorker("group_materialize", root, group_id)
        )

    def start_group_ignore(self, root: str, group_id: int, ignored: bool) -> bool:
        return self._start(
            "group_ignore", _GroupWorker("group_ignore", root, group_id, ignored)
        )
