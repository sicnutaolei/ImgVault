from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from PIL import Image
from PySide6.QtCore import QSettings

from imgvault.config import PipelineConfig
from imgvault.core.codec import compress_file
from imgvault.core.models import ScanItem
from imgvault.core.pipeline import Pipeline
from imgvault.core.repository import Repository
from imgvault.core.thumbs import backfill_thumbnails
from imgvault.core.verify import verify_asset
from imgvault.paths import compressed_root, vault_dir, vault_subdir
from imgvault.ui.process_page import ProcessPage
from imgvault.ui.settings_page import SettingsPage
from imgvault.ui.widgets import ThumbnailCache


def _config(generate: bool = True) -> PipelineConfig:
    return PipelineConfig(
        quality=95,
        method=2,
        similarity_threshold=8,
        delta_enabled=True,
        generate_thumbnails=generate,
        workers=1,
        delta_workers=1,
    ).clipped()


def _db(root: Path) -> Repository:
    return Repository(str(vault_dir(root) / "manifest.sqlite3"))


def _item(path: Path) -> ScanItem:
    stat = path.stat()
    return ScanItem(
        abs_path=str(path),
        rel_path=path.name,
        ext=path.suffix.lower(),
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
    )


def _thumb_files(root: Path) -> list[Path]:
    directory = vault_subdir(root, "thumbs")
    if not directory.is_dir():
        return []
    return list(directory.rglob("*.jpg"))


def test_enabled_generates_thumbnail_and_asset_path(tmp_path, noisy_rgb) -> None:
    root = tmp_path / "库"
    root.mkdir()
    Image.fromarray(noisy_rgb, "RGB").save(root / "photo.png")

    result = Pipeline(str(root), _config(True)).run()
    assert result.success == 1

    with _db(root) as repo:
        assets = repo.get_assets_for_run(result.run_id)
        assert assets
        asset = assets[0]
        assert asset.thumb_path
        assert os.path.isfile(asset.thumb_path)
        assert os.path.getsize(asset.thumb_path) > 0
    assert _thumb_files(root)


def test_disabled_skips_thumbnail_without_affecting_core(
    tmp_path, noisy_rgb, noisy_variant
) -> None:
    root = tmp_path / "库"
    root.mkdir()
    Image.fromarray(noisy_rgb, "RGB").save(root / "base.png")
    Image.fromarray(noisy_variant, "RGB").save(root / "variant.png")

    result = Pipeline(str(root), _config(False)).run()
    assert result.success >= 1
    assert result.groups >= 1
    assert result.delta_assets >= 1

    with _db(root) as repo:
        assets = repo.get_assets_for_run(result.run_id)
        assert assets
        for asset in assets:
            assert not asset.thumb_path
            ok, code = verify_asset(repo, compressed_root(root), asset.id)
            assert ok, f"asset {asset.id}: {code}"
    assert _thumb_files(root) == []


def test_thumbnail_failure_does_not_fail_compression(tmp_path, monkeypatch) -> None:
    image = np.clip(
        np.random.default_rng(5).integers(0, 256, (120, 160, 3), dtype=np.uint8),
        0,
        255,
    ).astype(np.uint8)
    path = tmp_path / "photo.png"
    Image.fromarray(image, "RGB").save(path)
    staging = tmp_path / "staging"

    def boom(*args, **kwargs):
        raise RuntimeError("simulated thumbnail failure")

    monkeypatch.setattr("imgvault.core.codec.thumbnail_bytes", boom)
    result = compress_file(_item(path), _config(True), str(staging))
    assert result.status == "success", result.reason_code
    assert result.thumb_bytes == b""
    assert os.path.isfile(result.temp_path)


def test_existing_thumbnail_survives_disabled_run(tmp_path, noisy_rgb) -> None:
    root = tmp_path / "库"
    root.mkdir()
    Image.fromarray(noisy_rgb, "RGB").save(root / "photo.png")

    first = Pipeline(str(root), _config(True)).run()
    with _db(root) as repo:
        first_asset = repo.get_assets_for_run(first.run_id)[0]
        first_thumb = first_asset.thumb_path
    assert first_thumb and os.path.isfile(first_thumb)

    second = Pipeline(str(root), _config(False)).run()
    with _db(root) as repo:
        second_asset = repo.get_assets_for_run(second.run_id)[0]
        assert not second_asset.thumb_path
        assert os.path.isfile(first_thumb)
        assert repo.get_all_assets()
    assert os.path.isfile(first_thumb)


def test_backfill_repairs_full_assets_and_skips_delta(
    tmp_path, noisy_rgb, noisy_variant
) -> None:
    root = tmp_path / "库"
    root.mkdir()
    Image.fromarray(noisy_rgb, "RGB").save(root / "base.png")
    Image.fromarray(noisy_variant, "RGB").save(root / "variant.png")

    result = Pipeline(str(root), _config(False)).run()
    assert result.delta_assets >= 1

    with _db(root) as repo:
        assets = repo.get_all_assets()
        full_ids = [a.id for a in assets if a.kind == "full"]
        delta_ids = [a.id for a in assets if a.kind == "delta"]
        before = {
            a.rel_path: os.path.getsize(compressed_root(root) / a.rel_path)
            for a in assets
            if a.kind == "full"
        }
        backfill = backfill_thumbnails(repo, root)
        assert backfill.cancelled is False
        assert backfill.failed == 0
        assert backfill.missing_file == 0
        assert backfill.repaired == len(full_ids)
        assert backfill.skipped_delta == len(delta_ids)
        for asset_id in full_ids:
            asset = repo.get_asset(asset_id)
            assert asset is not None and asset.thumb_path
            assert os.path.isfile(asset.thumb_path)
        for asset_id in delta_ids:
            asset = repo.get_asset(asset_id)
            assert asset is not None and not asset.thumb_path
        for rel_path, size in before.items():
            assert (compressed_root(root) / rel_path).stat().st_size == size


def test_thumbnail_setting_persists_and_reaches_pipeline(tmp_path, qtbot) -> None:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    page = SettingsPage(settings)
    qtbot.addWidget(page)
    assert page.thumb_check.isChecked()

    page.thumb_check.setChecked(False)
    page.save_values()
    stored = str(settings.value("thumbnails_enabled")).lower()
    assert stored in ("false", "0")

    reopened = SettingsPage(settings)
    qtbot.addWidget(reopened)
    assert reopened.thumb_check.isChecked() is False

    process = ProcessPage(settings)
    qtbot.addWidget(process)
    assert process.config().generate_thumbnails is False


def test_library_detail_without_thumbnails_uses_placeholder(
    tmp_path, qtbot, noisy_rgb, noisy_variant
) -> None:
    from imgvault.ui.main_window import MainWindow

    root = tmp_path / "库"
    root.mkdir()
    Image.fromarray(noisy_rgb, "RGB").save(root / "base.png")
    Image.fromarray(noisy_variant, "RGB").save(root / "variant.png")
    result = Pipeline(str(root), _config(False)).run()
    assert result.delta_assets >= 1

    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    settings.setValue("theme", "dark")
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.set_root(str(root), persist=False)

    library = window.library_page
    delta_source = next(
        row for row in library.model.rows if row.asset_kind == "delta"
    )
    library._load_detail(delta_source)
    assert library.detail_thumb.text() == "缩略图未生成"

    full_source = next(
        row
        for row in library.model.rows
        if row.asset_kind == "full" and row.status == "success"
    )
    library._load_detail(full_source)
    assert library.detail_thumb.pixmap() is not None
    window.close()


def test_thumbnail_cache_loads_asynchronously(tmp_path, qtbot) -> None:
    path = tmp_path / "thumb.png"
    Image.new("RGB", (120, 80), (30, 120, 160)).save(path)
    cache = ThumbnailCache(size=64)
    with qtbot.waitSignal(cache.ready, timeout=5000):
        assert cache.pixmap(str(path)) is None
    assert cache.pixmap(str(path)) is not None