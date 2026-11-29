from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from imgvault.config import PipelineConfig
from imgvault.core.models import ScanItem, ScanSummary
from imgvault.core.policy import (
    classify_extension,
    output_paths,
    skip_directory,
)
from imgvault.paths import extended_path, is_drive_root, normal_path


def _cancelled(cancel: Callable[[], bool] | None) -> bool:
    return bool(cancel and cancel())


def scan_tree(
    root: str | os.PathLike[str],
    config: PipelineConfig,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> ScanSummary:
    root_path = Path(os.path.abspath(os.fspath(root)))
    summary = ScanSummary(root=str(root_path), drive_root=is_drive_root(root_path))
    outputs = output_paths(root_path)
    pending: list[tuple[str, str]] = [(str(root_path), "")]
    dirs_seen = 0
    files_seen = 0
    excluded_seen: set[str] = set()

    while pending:
        if _cancelled(cancel):
            break
        current, rel_dir = pending.pop()
        dirs_seen += 1
        if progress and dirs_seen % 25 == 0:
            progress(dirs_seen, files_seen, current)
        try:
            iterator = os.scandir(extended_path(current))
        except OSError as exc:
            if len(summary.errors) < 200:
                summary.errors.append((normal_path(current), str(exc)))
            continue

        with iterator:
            for entry in iterator:
                if _cancelled(cancel):
                    break
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    if len(summary.errors) < 200:
                        summary.errors.append((normal_path(entry.path), str(exc)))
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    is_dir = False
                if is_dir:
                    skip, reason = skip_directory(entry.path, outputs, st)
                    if skip:
                        if reason != "output" and len(excluded_seen) < 200:
                            excluded_seen.add(normal_path(entry.path))
                        continue
                    child_rel = os.path.join(rel_dir, entry.name) if rel_dir else entry.name
                    pending.append((normal_path(entry.path), child_rel))
                    continue
                try:
                    is_file = entry.is_file(follow_symlinks=False)
                except OSError:
                    is_file = False
                if not is_file:
                    continue
                ext = Path(entry.name).suffix.lower()
                kind = classify_extension(ext)
                if kind == "ignored":
                    summary.ignored_files += 1
                    continue
                files_seen += 1
                child_rel = os.path.join(rel_dir, entry.name) if rel_dir else entry.name
                summary.items.append(
                    ScanItem(
                        abs_path=normal_path(entry.path),
                        rel_path=child_rel,
                        ext=ext,
                        size=int(st.st_size),
                        mtime_ns=int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))),
                    )
                )

    summary.items.sort(key=lambda item: item.rel_path.lower())
    summary.excluded_dirs = sorted(excluded_seen)
    if progress:
        progress(dirs_seen, files_seen, "")
    return summary
