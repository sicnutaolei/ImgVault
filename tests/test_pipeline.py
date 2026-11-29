from __future__ import annotations

import shutil
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from imgvault.config import PipelineConfig
from imgvault.core.cleanup import execute_cleanup, plan_cleanup
from imgvault.core.export import export_asset, remove_asset
from imgvault.core.hashing import pixel_hash_image
from imgvault.core.library import materialize_asset
from imgvault.core.models import PipelineResult
from imgvault.core.pipeline import Pipeline, PipelineHooks
from imgvault.core.repository import Repository
from imgvault.core.verify import verify_asset
from imgvault.paths import compressed_root, failed_root, vault_dir


def _config(**overrides) -> PipelineConfig:
    values = {
        "quality": 95,
        "method": 2,
        "similarity_threshold": 8,
        "delta_enabled": True,
        "workers": 1,
        "delta_workers": 1,
    }
    values.update(overrides)
    return PipelineConfig(**values).clipped()


def _db(root: Path) -> Repository:
    return Repository(str(vault_dir(root) / "manifest.sqlite3"))


def test_pipeline_end_to_end_delta_materialize_and_cleanup(tmp_path, noisy_rgb, noisy_variant) -> None:
    from tests.conftest import make_pipeline_root

    root = tmp_path / "素材 库"
    root.mkdir()
    make_pipeline_root(root, noisy_rgb, noisy_variant)
    originals = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}

    result = Pipeline(str(root), _config()).run()

    assert isinstance(result, PipelineResult)
    assert result.cancelled is False
    assert result.success == 3
    assert result.aliases == 1
    assert result.failed == 2
    assert result.skipped == 1
    assert result.groups == 1
    assert result.delta_assets >= 1
    assert result.stats["stored_bytes"] < result.stats["source_bytes"]
    for rel in originals:
        assert (root / rel).is_file(), f"pipeline must never touch sources: {rel}"

    compressed = compressed_root(root)
    with _db(root) as repo:
        run_id = repo.latest_run(str(root))
        assert run_id == result.run_id
        run = repo.get_run(run_id)
        assert run["status"] == "awaiting_cleanup"
        sources = repo.get_sources_for_run(run_id)
        by_status: dict[str, list] = {}
        for source in sources:
            by_status.setdefault(source.status, []).append(source)
        assert len(by_status["success"]) == 2
        assert len(by_status["alias"]) == 1
        assert len(by_status["failed"]) == 2
        assert len(by_status["skipped"]) == 1
        assert repo.pending_cleanup_count(run_id) == 5

        assets = repo.get_assets_for_run(run_id)
        for asset in assets:
            ok, code = verify_asset(repo, compressed, asset.id)
            assert ok, f"asset {asset.id}: {code}"
        delta_assets = [asset for asset in assets if asset.kind == "delta"]
        assert delta_assets
        delta = delta_assets[0]
        assert delta.base_asset_id is not None
        assert repo.count_dependents(delta.base_asset_id) == 1

        exported = tmp_path / "exported.webp"
        export_result = export_asset(repo, compressed, delta.id, exported)
        assert export_result.ok, export_result.reason_code
        with Image.open(exported) as image:
            image.load()
            assert pixel_hash_image(image) == delta.pixel_hash

        blocked = remove_asset(repo, compressed, delta.base_asset_id)
        assert blocked.ok is False
        assert blocked.reason_code == "has_dependents"

        materialized = materialize_asset(repo, compressed, delta.id)
        assert materialized.ok, materialized.reason_code
        assert repo.get_asset(delta.id).kind == "full"
        assert not (compressed / delta.delta_blob).exists()
        assert not (compressed / delta.sidecar_rel_path).exists()

        plan = plan_cleanup(repo, run_id, compressed)
        assert plan.trash_count == 3
        assert plan.move_count == 2
        assert plan.keep_count == 1
        assert plan.problem_count == 0

    recycle = tmp_path / "recycle"
    recycle.mkdir()
    trashed: list[str] = []

    def fake_trash(path: str) -> None:
        target = recycle / f"{len(trashed):03d}-{Path(path).name}"
        shutil.move(path, target)
        trashed.append(Path(path).name)

    with _db(root) as repo:
        summary = execute_cleanup(
            repo,
            result.run_id,
            compressed_root(root),
            failed_root(root),
            trash_func=fake_trash,
        )

    assert summary.trashed == 3
    assert summary.moved_failed == 2
    assert summary.kept == 1
    assert summary.errors == []
    assert sorted(trashed) == ["base.png", "dupe.png", "variant.png"]

    for rel in ("base.png", "dupe.png", "variant.png"):
        assert not (root / rel).exists()
    assert (failed_root(root) / "broken.png").is_file()
    assert (failed_root(root) / "photo.heic").is_file()
    assert (root / "anim.gif").is_file()

    with _db(root) as repo:
        sources = repo.get_sources_for_run(result.run_id)
        cleanup = {source.rel_path: source for source in sources}
        assert cleanup["anim.gif"].cleanup_state == "kept"
        assert cleanup["base.png"].cleanup_state == "done"
        assert cleanup["broken.png"].cleanup_state == "done"
        assert repo.get_run(result.run_id)["status"] == "completed"


def test_pipeline_cancellation_keeps_sources(tmp_path) -> None:
    rng = np.random.default_rng(5)
    for index in range(10):
        array = rng.integers(0, 256, (180, 240, 3), dtype=np.uint8)
        Image.fromarray(array, "RGB").save(tmp_path / f"img_{index:02d}.png")
    originals = {path.name for path in tmp_path.glob("*.png")}

    cancel = threading.Event()
    result_holder: dict[str, PipelineResult] = {}

    def progress(phase: str, done: int, total: int, message: str) -> None:
        if phase == "compress" and done >= 1:
            cancel.set()

    pipeline = Pipeline(
        str(tmp_path),
        _config(),
        hooks=PipelineHooks(progress=progress, cancel=cancel),
    )
    result_holder["result"] = pipeline.run()
    result = result_holder["result"]

    assert result.cancelled is True
    assert result.run_id > 0
    assert result.success >= 1
    assert all((tmp_path / name).is_file() for name in originals)
    with _db(tmp_path) as repo:
        assert repo.get_run(result.run_id)["status"] == "cancelled"
        assert repo.get_run(result.run_id)["phase"] == "cancelled"
        for source in repo.get_sources_for_run(result.run_id):
            if source.status == "pending":
                assert source.cleanup_state == "kept"
