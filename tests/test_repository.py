from __future__ import annotations

from imgvault.core.models import ScanItem
from imgvault.core.repository import Repository


def _item(name: str, size: int) -> ScanItem:
    return ScanItem(
        abs_path=f"C:/data/{name}",
        rel_path=name,
        ext=".png",
        size=size,
        mtime_ns=123,
    )


def test_repository_round_trip_with_unicode_path(tmp_path) -> None:
    db_path = tmp_path / "中文 目录" / "manifest.sqlite3"
    repo = Repository(str(db_path))
    try:
        run_id = repo.create_run("D:/素材", {"quality": 95})
        assert repo.latest_run("D:/素材") == run_id
        repo.add_sources(run_id, [_item("a.png", 1000), _item("坏图.png", 500)])
        ids = repo.source_ids(run_id)
        source_id = ids["C:/data/a.png"]
        failed_id = ids["C:/data/坏图.png"]
        repo.set_source_hash(source_id, "a" * 64)

        asset_id = repo.add_asset(
            run_id=run_id,
            kind="full",
            rel_path="a.webp",
            source_rel_path="a.png",
            width=100,
            height=80,
            has_alpha=False,
            phash_hex="1" * 16,
            dhash_hex="2" * 16,
            pixel_hash="p" * 64,
            file_sha256="f" * 64,
            target_webp_size=500,
            source_mtime_ns=123,
        )
        repo.set_source_status(source_id, "success", asset_id=asset_id)
        repo.set_source_status(failed_id, "failed", "unidentified", "坏图.png")
        repo.flush()

        source = repo.get_source(source_id)
        assert source is not None
        assert source.asset_kind == "full"
        assert source.asset_size == 500
        assert repo.pending_cleanup_count(run_id) == 2

        repo.update_asset_delta(
            asset_id=asset_id,
            blob_rel_path=".imgvault/blobs/aa/x.ivd",
            sidecar_rel_path="a.webp.delta.json",
            delta_sha256="d" * 64,
            delta_size=40,
            base_asset_id=999,
            base_pixel_hash="b" * 64,
        )
        repo.flush()
        source = repo.get_source(source_id)
        assert source is not None
        assert source.asset_kind == "delta"
        assert source.asset_size == 40

        stats = repo.stats_for_run(run_id)
        assert stats["total"] == 2
        assert stats["success"] == 1
        assert stats["failed"] == 1
        assert stats["delta_count"] == 1
        assert stats["delta_bytes"] == 40
        assert stats["stored_bytes"] == 40
        assert stats["saved_bytes"] == 1460
        assert stats["target_bytes"] == 500
        assert stats["webp_saved_bytes"] == 1000
        assert stats["delta_saved_bytes"] == 460

        summaries = repo.run_summaries("D:/素材")
        assert len(summaries) == 1
        assert summaries[0].id == run_id
        assert summaries[0].config["quality"] == 95
        assert summaries[0].stats["delta_saved_bytes"] == 460
        assert summaries[0].pending_cleanup == 2

        repo.add_alias(asset_id, "alias-source.png", "a.webp.alias.json")
        assert repo.alias_markers(asset_id) == ["a.webp.alias.json"]

        group_id = repo.add_group(run_id, asset_id, 2, 3, 700)
        repo.set_asset_group(asset_id, group_id)
        repo.set_group_ignored(group_id, True)
        repo.flush()
        assert repo.get_group(group_id).ignored is True
        assert [a.id for a in repo.get_group_members(group_id)] == [asset_id]

        repo.set_cleanup_state(failed_id, "kept", "not_actionable")
        assert repo.pending_cleanup_count(run_id) == 1
    finally:
        repo.close()

    with Repository(str(db_path), readonly=True) as reader:
        assert reader.latest_run("D:/素材") == run_id
        fetched = reader.get_source(source_id)
        assert fetched is not None and fetched.asset_size == 40
        assert reader.stats_for_run(run_id)["total"] == 2

    with Repository(str(db_path)) as writer:
        writer.detach_asset_sources(asset_id, "asset_removed")
        writer.flush()
        assert writer.get_source(source_id).asset_id is None
        assert writer.get_source(source_id).cleanup_state == "kept"


def test_mark_interrupted_runs_only_affects_running(tmp_path) -> None:
    repo = Repository(str(tmp_path / "manifest.sqlite3"))
    try:
        first = repo.create_run("E:/root", {})
        second = repo.create_run("E:/root", {})
        repo.update_run(first, phase="ready", status="completed", ended=True)
        repo.flush()
        assert repo.mark_interrupted_runs("E:/root") == 1
        assert repo.get_run(first)["status"] == "completed"
        assert repo.get_run(second)["status"] == "error"
        assert repo.get_run(second)["phase"] == "interrupted"
    finally:
        repo.close()
