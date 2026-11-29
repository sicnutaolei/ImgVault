from __future__ import annotations

import os
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from imgvault.config import PipelineConfig
from imgvault.core.pipeline import Pipeline, PipelineHooks
from imgvault.core.repository import Repository
from imgvault.core.resume import plan_resume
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


def _make_images(root: Path, count: int = 6) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        array = np.random.default_rng(100 + index).integers(
            0, 256, (160, 200, 3), dtype=np.uint8
        )
        Image.fromarray(array, "RGB").save(root / f"img_{index}.png")


def _run_until_cancelled(root: Path):
    cancel = threading.Event()

    def progress(phase: str, done: int, total: int, message: str) -> None:
        if phase == "compress" and done >= 1:
            cancel.set()

    result = Pipeline(
        str(root),
        _config(),
        hooks=PipelineHooks(progress=progress, cancel=cancel),
    ).run()
    assert result.cancelled is True
    assert result.run_id > 0
    return result


def _db(root: Path) -> Repository:
    return Repository(str(vault_dir(root) / "manifest.sqlite3"))


def test_cancelled_run_can_resume_same_run(tmp_path) -> None:
    root = tmp_path / "库"
    _make_images(root)
    cancelled = _run_until_cancelled(root)

    plan = plan_resume(root, cancelled.run_id)
    assert plan.ok, plan.problems
    assert plan.run_id == cancelled.run_id
    assert plan.pending_count >= 1
    assert plan.groups == 0
    assert plan.aliases == 0
    assert plan.deltas == 0

    resumed = Pipeline(
        str(root), _config(), resume_run_id=cancelled.run_id
    ).run()
    assert resumed.cancelled is False
    assert resumed.run_id == cancelled.run_id

    with _db(root) as repo:
        assert repo.latest_run(str(root)) == cancelled.run_id
        runs = repo.conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
        assert runs == 1
        sources = repo.get_sources_for_run(cancelled.run_id)
        assert all(source.status != "pending" for source in sources)
        assets = repo.get_assets_for_run(cancelled.run_id)
        assert assets
        for asset in assets:
            ok, code = verify_asset(repo, compressed_root(root), asset.id)
            assert ok, f"asset {asset.id}: {code}"
        assert repo.stats_for_run(cancelled.run_id)["total"] == 6

    assert plan_resume(root, cancelled.run_id).ok is False


def test_resume_repairs_invalid_completed_asset(tmp_path) -> None:
    root = tmp_path / "库"
    _make_images(root)
    cancelled = _run_until_cancelled(root)

    with _db(root) as repo:
        success = next(
            source
            for source in repo.get_sources_for_run(cancelled.run_id)
            if source.status == "success" and source.asset_id is not None
        )
        asset = repo.get_asset(success.asset_id)
        assert asset is not None
        asset_path = compressed_root(root) / asset.rel_path
        assert asset_path.is_file()
        old_asset_id = asset.id
    os.remove(asset_path)

    resumed = Pipeline(
        str(root), _config(), resume_run_id=cancelled.run_id
    ).run()
    assert resumed.cancelled is False

    with _db(root) as repo:
        assert repo.get_asset(old_asset_id) is None
        source = repo.get_source(success.id)
        assert source is not None and source.status == "success"
        assert source.asset_id is not None
        asset = repo.get_asset(source.asset_id)
        assert asset is not None
        assert (compressed_root(root) / asset.rel_path).is_file()
        ok, code = verify_asset(repo, compressed_root(root), asset.id)
        assert ok, code


def test_plan_rejects_completed_run(tmp_path) -> None:
    root = tmp_path / "库"
    _make_images(root, 2)
    result = Pipeline(str(root), _config()).run()
    plan = plan_resume(root, result.run_id)
    assert plan.ok is False
    assert plan.problems