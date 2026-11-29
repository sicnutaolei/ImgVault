from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from imgvault.config import PipelineConfig
from imgvault.core.integrity import check_library
from imgvault.core.pipeline import Pipeline
from imgvault.core.repository import Repository
from imgvault.paths import compressed_root, vault_dir


def _config() -> PipelineConfig:
    return PipelineConfig(
        quality=95,
        method=2,
        similarity_threshold=8,
        delta_enabled=True,
        generate_thumbnails=True,
        workers=1,
        delta_workers=1,
    ).clipped()


def _build(root: Path, noisy_rgb: np.ndarray, noisy_variant: np.ndarray):
    root.mkdir(parents=True, exist_ok=True)
    Image.fromarray(noisy_rgb, "RGB").save(root / "base.png")
    Image.fromarray(noisy_variant, "RGB").save(root / "variant.png")
    result = Pipeline(str(root), _config()).run()
    assert result.delta_assets >= 1
    return result


def _db(root: Path) -> Repository:
    return Repository(str(vault_dir(root) / "manifest.sqlite3"))


def test_healthy_library_passes(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    result = _build(root, noisy_rgb, noisy_variant)
    report = check_library(root)
    assert report.ok, [(issue.code, issue.detail) for issue in report.issues]
    assert report.error_count == 0
    assert report.warning_count == 0
    assert report.asset_count >= 2
    assert report.run_count == 1
    assert "修复预览" in report.render_text()


def test_missing_thumbnail_is_repairable_warning(
    tmp_path, noisy_rgb, noisy_variant
) -> None:
    root = tmp_path / "库"
    _build(root, noisy_rgb, noisy_variant)
    with _db(root) as repo:
        asset = next(a for a in repo.get_all_assets() if a.thumb_path)
        thumb = asset.thumb_path
    assert thumb
    os.remove(thumb)

    report = check_library(root)
    thumbnail_issues = [i for i in report.issues if i.code == "thumbnail_missing"]
    assert thumbnail_issues
    assert all(issue.repairable for issue in thumbnail_issues)
    assert report.ok is True
    assert any("补齐缺失缩略图" in line for line in report.repair_preview())


def test_missing_delta_sidecar_is_error(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    _build(root, noisy_rgb, noisy_variant)
    with _db(root) as repo:
        delta = next(a for a in repo.get_all_assets() if a.kind == "delta")
        sidecar = compressed_root(root) / (delta.sidecar_rel_path or "")
    assert sidecar.is_file()
    os.remove(sidecar)

    report = check_library(root)
    codes = {issue.code for issue in report.issues}
    assert "delta_sidecar_missing" in codes or "asset_verify_failed" in codes
    assert report.ok is False


def test_orphan_file_is_warning(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    _build(root, noisy_rgb, noisy_variant)
    orphan = compressed_root(root) / "orphan.bin"
    orphan.write_bytes(b"not referenced")

    report = check_library(root)
    orphan_issues = [i for i in report.issues if i.code == "orphan_file"]
    assert orphan_issues
    assert report.ok is True
    assert "孤立文件" in report.render_text()


def test_missing_asset_is_error(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    _build(root, noisy_rgb, noisy_variant)
    with _db(root) as repo:
        asset = next(
            a
            for a in repo.get_all_assets()
            if a.kind == "full" and (compressed_root(root) / a.rel_path).is_file()
        )
        target = compressed_root(root) / asset.rel_path
    os.remove(target)

    report = check_library(root)
    codes = {issue.code for issue in report.issues}
    assert "asset_file_missing" in codes
    assert report.ok is False


def test_schema_mismatch_is_error(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    _build(root, noisy_rgb, noisy_variant)
    manifest = vault_dir(root) / "manifest.sqlite3"
    with sqlite3.connect(manifest) as conn:
        conn.execute("UPDATE schema_meta SET version=999")
        conn.commit()

    report = check_library(root, verify_pixels=False)
    codes = {issue.code for issue in report.issues}
    assert "schema_version_mismatch" in codes
    assert report.ok is False


def test_cancelled_check_marks_incomplete(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    _build(root, noisy_rgb, noisy_variant)
    cancel = threading.Event()
    cancel.set()
    report = check_library(root, cancel=cancel)
    assert report.cancelled is True
    assert report.ok is False