from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from imgvault.config import PipelineConfig
from imgvault.core.cleanup import execute_cleanup, plan_cleanup
from imgvault.core.pipeline import Pipeline
from imgvault.core.repository import Repository
from imgvault.paths import compressed_root, failed_root, vault_dir


def _config() -> PipelineConfig:
    return PipelineConfig(
        quality=95,
        method=2,
        similarity_threshold=8,
        delta_enabled=True,
        workers=1,
        delta_workers=1,
    ).clipped()


def _db(root: Path) -> Repository:
    return Repository(str(vault_dir(root) / "manifest.sqlite3"))


def _solid_image(path: Path) -> None:
    Image.new("RGB", (320, 240), (180, 40, 60)).save(path, format="PNG")


def test_cleanup_blocks_tampered_asset_and_changed_source(
    tmp_path, noisy_rgb: np.ndarray
) -> None:
    root = tmp_path / "素材 库"
    root.mkdir()
    Image.fromarray(noisy_rgb, "RGB").save(root / "noisy.png")
    _solid_image(root / "solid.png")

    result = Pipeline(str(root), _config()).run()
    assert result.success == 2
    assert result.aliases == 0
    assert result.groups == 0

    compressed = compressed_root(root)
    with _db(root) as repo:
        sources = {source.rel_path: source for source in repo.get_sources_for_run(result.run_id)}
        noisy = sources["noisy.png"]
        solid = sources["solid.png"]
        assert noisy.asset_id is not None and solid.asset_id is not None
        noisy_asset = repo.get_asset(noisy.asset_id)
        assert noisy_asset is not None
        with open(compressed / noisy_asset.rel_path, "ab") as handle:
            handle.write(b"tampered")
        payload = bytearray((root / "solid.png").read_bytes())
        payload[len(payload) // 2] ^= 0xFF
        (root / "solid.png").write_bytes(bytes(payload))

    trashed: list[str] = []

    def fake_trash(path: str) -> None:
        trashed.append(path)

    with _db(root) as repo:
        plan = plan_cleanup(repo, result.run_id, compressed)
        assert plan.trash_count == 2
        assert plan.move_count == 0
        summary = execute_cleanup(
            repo,
            result.run_id,
            compressed,
            failed_root(root),
            trash_func=fake_trash,
        )
        states = {
            source.rel_path: (source.cleanup_state, source.cleanup_detail)
            for source in repo.get_sources_for_run(result.run_id)
        }
        assert repo.get_run(result.run_id)["status"] == "completed"
        assert repo.pending_cleanup_count(result.run_id) == 0

    assert trashed == []
    assert summary.trashed == 0
    assert len(summary.errors) == 2
    assert (root / "noisy.png").is_file()
    assert (root / "solid.png").is_file()
    assert states["noisy.png"][0] == "error"
    assert "asset_sha_mismatch" in states["noisy.png"][1]
    assert states["solid.png"][0] == "error"
    assert "source_sha_changed" in states["solid.png"][1]


def test_cleanup_trash_failure_keeps_source(tmp_path) -> None:
    root = tmp_path / "库"
    root.mkdir()
    _solid_image(root / "photo.png")

    result = Pipeline(str(root), _config()).run()
    assert result.success == 1

    def broken_trash(path: str) -> None:
        raise RuntimeError("模拟回收站不可用")

    with _db(root) as repo:
        summary = execute_cleanup(
            repo,
            result.run_id,
            compressed_root(root),
            failed_root(root),
            trash_func=broken_trash,
        )
        source = repo.get_sources_for_run(result.run_id)[0]
        assert repo.get_run(result.run_id)["status"] == "completed"

    assert summary.trashed == 0
    assert summary.errors
    assert (root / "photo.png").is_file()
    assert source.cleanup_state == "error"
    assert source.cleanup_detail.startswith("recycle_failed")


def test_cleanup_failed_move_collision_uses_unique_name(tmp_path) -> None:
    root = tmp_path / "库"
    root.mkdir()
    original = b"definitely not a png"
    (root / "broken.png").write_bytes(original)

    result = Pipeline(str(root), _config()).run()
    assert result.failed == 1

    failed = failed_root(root)
    (failed / "broken.png").write_bytes(b"existing occupant")

    def unexpected_trash(path: str) -> None:
        raise AssertionError("失败原件不应触发回收站")

    with _db(root) as repo:
        summary = execute_cleanup(
            repo,
            result.run_id,
            compressed_root(root),
            failed,
            trash_func=unexpected_trash,
        )
        source = repo.get_sources_for_run(result.run_id)[0]
        run = repo.get_run(result.run_id)

    assert summary.moved_failed == 1
    assert summary.trashed == 0
    assert summary.errors == []
    assert not (root / "broken.png").exists()
    assert (failed / "broken.png").read_bytes() == b"existing occupant"
    assert (failed / "broken (1).png").read_bytes() == original
    assert source.cleanup_state == "done"
    assert run["status"] == "completed"
