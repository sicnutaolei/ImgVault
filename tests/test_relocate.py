from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

import numpy as np
from PIL import Image

from imgvault.config import PipelineConfig
from imgvault.core.pipeline import Pipeline
from imgvault.core.relocate import execute_relocation, plan_relocation
from imgvault.core.repository import Repository
from imgvault.core.verify import verify_asset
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


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def test_relocation_rebases_paths_and_creates_backup(
    tmp_path, noisy_rgb: np.ndarray, noisy_variant: np.ndarray
) -> None:
    old_root = tmp_path / "old" / "库"
    old_root.mkdir(parents=True)
    Image.fromarray(noisy_rgb, "RGB").save(old_root / "base.png")
    Image.fromarray(noisy_variant, "RGB").save(old_root / "variant.png")
    result = Pipeline(str(old_root), _config()).run()
    assert result.delta_assets >= 1

    new_root = tmp_path / "new" / "库"
    new_root.parent.mkdir(parents=True)
    shutil.move(str(old_root), str(new_root))

    plan = plan_relocation(new_root)
    assert plan.ok, plan.problems
    assert _norm(plan.old_root) == _norm(old_root)
    assert _norm(plan.new_root) == _norm(new_root)
    assert plan.run_count == 1
    assert plan.source_count == 2
    assert plan.asset_count >= 2
    assert plan.rebase_sources == 2
    assert plan.rebase_asset_paths >= plan.asset_count

    executed = execute_relocation(plan)
    assert executed.ok, executed.error
    assert executed.backup_path and os.path.isfile(executed.backup_path)
    assert executed.runs_updated == 1
    assert executed.sources_updated == 2
    assert executed.asset_paths_updated >= plan.asset_count

    new_manifest = vault_dir(new_root) / "manifest.sqlite3"
    with Repository(str(new_manifest), readonly=True) as repo:
        assert repo.latest_run(str(new_root)) == result.run_id
        sources = repo.get_sources_for_run(result.run_id)
        assert len(sources) == 2
        for source in sources:
            assert _norm(source.abs_path).startswith(_norm(new_root))
            assert os.path.isfile(source.abs_path)
        assets = repo.get_assets_for_run(result.run_id)
        assert assets
        for asset in assets:
            if asset.thumb_path:
                assert _norm(asset.thumb_path).startswith(_norm(new_root))
                assert os.path.isfile(asset.thumb_path)
            if asset.icc_path:
                assert _norm(asset.icc_path).startswith(_norm(new_root))
            ok, code = verify_asset(repo, compressed_root(new_root), asset.id)
            assert ok, f"asset {asset.id}: {code}"

    with sqlite3.connect(executed.backup_path) as backup:
        old_root_row = backup.execute("SELECT root FROM runs LIMIT 1").fetchone()
        assert old_root_row is not None
        assert _norm(old_root_row[0]) == _norm(old_root)


def test_plan_relocation_rejects_non_library(tmp_path) -> None:
    missing = tmp_path / "missing"
    plan = plan_relocation(missing)
    assert plan.ok is False
    assert plan.problems

    empty = tmp_path / "empty"
    empty.mkdir()
    plan = plan_relocation(empty)
    assert plan.ok is False
    assert plan.manifest_path