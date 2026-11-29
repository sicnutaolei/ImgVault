from __future__ import annotations

import os
from pathlib import Path

import numpy as np
from PIL import Image

from imgvault.config import PipelineConfig
from imgvault.core.backup import (
    backup_manifest,
    inspect_backup,
    restore_manifest,
)
from imgvault.core.pipeline import Pipeline
from imgvault.core.repository import Repository
from imgvault.paths import vault_dir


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
    assert result.groups >= 1
    return result


def _db(root: Path) -> Repository:
    return Repository(str(vault_dir(root) / "manifest.sqlite3"))


def test_backup_and_inspect(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    _build(root, noisy_rgb, noisy_variant)
    destination = tmp_path / "backups" / "manifest.sqlite3"

    result = backup_manifest(root, destination)
    assert result.ok, result.error
    assert os.path.isfile(result.path)
    assert result.size > 0
    assert len(result.sha256) == 64

    info = inspect_backup(result.path)
    assert info.ok, info.error
    assert os.path.normcase(os.path.abspath(info.root)) == os.path.normcase(
        os.path.abspath(root)
    )
    assert info.schema_version == 1
    assert info.run_count == 1
    assert info.source_count == 2
    assert info.asset_count >= 2
    assert info.sha256 == result.sha256


def test_restore_roundtrip_and_safety_backup(
    tmp_path, noisy_rgb, noisy_variant
) -> None:
    root = tmp_path / "库"
    result = _build(root, noisy_rgb, noisy_variant)
    destination = tmp_path / "backup.sqlite3"
    backup = backup_manifest(root, destination)
    assert backup.ok

    with _db(root) as repo:
        group_id = repo.get_groups(str(root))[0].id
        repo.conn.execute("UPDATE groups SET ignored=1 WHERE id=?", (group_id,))
        repo.flush()

    restored = restore_manifest(root, destination, backup.sha256)
    assert restored.ok, restored.error
    assert restored.safety_backup and os.path.isfile(restored.safety_backup)
    assert restored.run_count == 1
    assert restored.source_count == 2

    with _db(root) as repo:
        assert repo.latest_run(str(root)) == result.run_id
        assert repo.get_group(group_id).ignored is False
    safety_info = inspect_backup(restored.safety_backup)
    assert safety_info.ok, safety_info.error


def test_restore_rejects_other_root(tmp_path, noisy_rgb, noisy_variant) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    _build(first, noisy_rgb, noisy_variant)
    second_result = _build(second, noisy_rgb, noisy_variant)
    backup = backup_manifest(first, tmp_path / "first-backup.sqlite3")
    assert backup.ok

    result = restore_manifest(second, backup.path, backup.sha256)
    assert result.ok is False
    assert "其他根目录" in result.error
    with _db(second) as repo:
        run = repo.get_run(second_result.run_id)
        assert run is not None
        assert os.path.normcase(os.path.abspath(run["root"])) == os.path.normcase(
            os.path.abspath(second)
        )
        assert repo.latest_run(str(second)) == second_result.run_id


def test_restore_rejects_invalid_backup(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    result = _build(root, noisy_rgb, noisy_variant)
    invalid = tmp_path / "invalid.sqlite3"
    invalid.write_bytes(b"not a sqlite database")

    info = inspect_backup(invalid)
    assert info.ok is False
    assert info.error

    restored = restore_manifest(root, invalid)
    assert restored.ok is False
    with _db(root) as repo:
        assert repo.latest_run(str(root)) == result.run_id


def test_restore_when_manifest_missing(tmp_path, noisy_rgb, noisy_variant) -> None:
    root = tmp_path / "库"
    result = _build(root, noisy_rgb, noisy_variant)
    backup = backup_manifest(root, tmp_path / "backup.sqlite3")
    assert backup.ok

    manifest = vault_dir(root) / "manifest.sqlite3"
    os.remove(manifest)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(manifest) + suffix)
        if sidecar.exists():
            os.remove(sidecar)

    restored = restore_manifest(root, backup.path, backup.sha256)
    assert restored.ok, restored.error
    assert restored.safety_backup == ""
    with _db(root) as repo:
        assert repo.latest_run(str(root)) == result.run_id
        assert repo.get_assets_for_run(result.run_id)