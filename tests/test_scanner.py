from __future__ import annotations

import os

from imgvault.config import PipelineConfig
from imgvault.core.policy import classify_extension, is_reparse_point, skip_directory
from imgvault.core.scanner import scan_tree
from imgvault.paths import is_drive_root


def _touch(path, data: bytes = b"x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_scan_filters_outputs_system_dirs_and_unsupported_files(tmp_path) -> None:
    (tmp_path / "a.jpg").write_bytes(b"a")
    _touch(tmp_path / "sub" / "b.PNG")
    _touch(tmp_path / "sub" / "deep" / "c.webp")
    _touch(tmp_path / "broken.heic")
    _touch(tmp_path / "notes.txt")
    _touch(tmp_path / "compressed" / "out.webp")
    _touch(tmp_path / "failed" / "old.jpg")
    _touch(tmp_path / ".git" / "ignored.png")
    _touch(tmp_path / "node_modules" / "pkg" / "ignored.png")
    _touch(tmp_path / ".imgvault" / "state.png")

    summary = scan_tree(tmp_path, PipelineConfig())

    rels = sorted(item.rel_path.replace("\\", "/") for item in summary.items)
    assert rels == ["a.jpg", "broken.heic", "sub/b.PNG", "sub/deep/c.webp"]
    assert summary.ignored_files == 1
    assert summary.drive_root is False
    excluded = {os.path.basename(path).lower() for path in summary.excluded_dirs}
    assert {".git", "node_modules"} <= excluded
    assert "compressed" not in excluded
    assert "failed" not in excluded


def test_scan_cancellation_returns_immediately(tmp_path) -> None:
    for index in range(5):
        (tmp_path / f"{index}.png").write_bytes(b"x")
    summary = scan_tree(tmp_path, PipelineConfig(), cancel=lambda: True)
    assert summary.items == []


def test_policy_classification_and_drive_root(tmp_path) -> None:
    assert classify_extension(".JPG") == "supported"
    assert classify_extension(".heic") == "heic"
    assert classify_extension(".txt") == "ignored"
    assert is_drive_root(tmp_path) is False
    if os.name == "nt":
        assert is_drive_root("C:\\") is True

    outputs = {
        os.path.normcase(os.path.abspath(tmp_path / "compressed")),
        os.path.normcase(os.path.abspath(tmp_path / "failed")),
    }
    assert skip_directory(tmp_path / "compressed", outputs) == (True, "output")
    assert skip_directory(tmp_path / "Windows", outputs) == (True, "system")
    assert skip_directory(tmp_path / "photos", outputs) == (False, "")
    assert is_reparse_point(os.stat_result((0, 0, 0, 0, 0, 0, 0, 0, 0, 0))) is False
