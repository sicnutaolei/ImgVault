from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from imgvault.core import db
from imgvault.core.models import (
    AssetRow,
    GroupRow,
    RunSummary,
    ScanItem,
    SourceRow,
)


def now_ms() -> int:
    return int(time.time() * 1000)


def _asset(row: sqlite3.Row) -> AssetRow:
    return AssetRow(
        id=row["id"],
        run_id=row["run_id"],
        kind=row["kind"],
        rel_path=row["rel_path"],
        sidecar_rel_path=row["sidecar_rel_path"],
        group_id=row["group_id"],
        base_asset_id=row["base_asset_id"],
        width=row["width"],
        height=row["height"],
        has_alpha=bool(row["has_alpha"]),
        phash_hex=row["phash_hex"],
        dhash_hex=row["dhash_hex"],
        pixel_hash=row["pixel_hash"],
        base_pixel_hash=row["base_pixel_hash"],
        file_sha256=row["file_sha256"],
        target_webp_size=row["target_webp_size"],
        delta_blob=row["delta_blob"],
        delta_sha256=row["delta_sha256"],
        delta_size=row["delta_size"],
        icc_path=row["icc_path"],
        source_mtime_ns=row["source_mtime_ns"],
        thumb_path=row["thumb_path"],
        status=row["status"],
    )


def _source(row: sqlite3.Row) -> SourceRow:
    keys = row.keys()
    return SourceRow(
        id=row["id"],
        run_id=row["run_id"],
        abs_path=row["abs_path"],
        rel_path=row["rel_path"],
        ext=row["ext"],
        size=row["size"],
        mtime_ns=row["mtime_ns"],
        sha256=row["sha256"],
        status=row["status"],
        reason_code=row["reason_code"],
        reason_detail=row["reason_detail"],
        asset_id=row["asset_id"],
        cleanup_state=row["cleanup_state"],
        cleanup_detail=row["cleanup_detail"],
        asset_kind=row["asset_kind"] if "asset_kind" in keys else None,
        asset_rel_path=row["asset_rel_path"] if "asset_rel_path" in keys else None,
        asset_size=row["asset_size"] if "asset_size" in keys and row["asset_size"] is not None else 0,
        thumb_path=row["thumb_path"] if "thumb_path" in keys else None,
        pixel_hash=row["pixel_hash"] if "pixel_hash" in keys and row["pixel_hash"] else "",
    )


def _group(row: sqlite3.Row) -> GroupRow:
    return GroupRow(
        id=row["id"],
        run_id=row["run_id"],
        base_asset_id=row["base_asset_id"],
        member_count=row["member_count"],
        hamming_max=row["hamming_max"],
        estimated_savings=row["estimated_savings"],
        ignored=bool(row["ignored"]),
    )


class Repository:
    def __init__(self, path: str, readonly: bool = False) -> None:
        self.path = path
        self.readonly = readonly
        if not readonly:
            db.initialize(path)
        self.conn = db.connect(path, readonly=readonly)

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def __enter__(self) -> "Repository":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def create_run(self, root: str, config: dict) -> int:
        cur = self.conn.execute(
            "INSERT INTO runs(root, config_json, phase, status, started_at) VALUES (?,?,?,?,?)",
            (root, json.dumps(config, ensure_ascii=False), "created", "running", now_ms()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update_run(
        self,
        run_id: int,
        phase: str | None = None,
        status: str | None = None,
        ended: bool = False,
    ) -> None:
        fields: list[str] = []
        values: list[object] = []
        if phase is not None:
            fields.append("phase=?")
            values.append(phase)
        if status is not None:
            fields.append("status=?")
            values.append(status)
        if ended:
            fields.append("ended_at=?")
            values.append(now_ms())
        if not fields:
            return
        values.append(run_id)
        self.conn.execute(f"UPDATE runs SET {', '.join(fields)} WHERE id=?", values)
        self.conn.commit()

    def latest_run(self, root: str) -> int | None:
        row = self.conn.execute(
            "SELECT id FROM runs WHERE root=? ORDER BY id DESC LIMIT 1", (root,)
        ).fetchone()
        return int(row["id"]) if row else None

    def mark_interrupted_runs(self, root: str) -> int:
        cur = self.conn.execute(
            """UPDATE runs SET status='error', phase='interrupted', ended_at=?
               WHERE root=? AND status='running'""",
            (now_ms(), root),
        )
        self.conn.commit()
        return int(cur.rowcount or 0)

    def add_sources(self, run_id: int, items: list[ScanItem]) -> None:
        rows = [
            (
                run_id,
                item.abs_path,
                Path(item.rel_path).as_posix(),
                item.ext.lower(),
                item.size,
                item.mtime_ns,
            )
            for item in items
        ]
        self.conn.executemany(
            "INSERT OR IGNORE INTO sources(run_id, abs_path, rel_path, ext, size, mtime_ns) VALUES (?,?,?,?,?,?)",
            rows,
        )
        self.conn.commit()

    def source_ids(self, run_id: int) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT id, abs_path FROM sources WHERE run_id=?", (run_id,)
        ).fetchall()
        return {row["abs_path"]: int(row["id"]) for row in rows}

    def set_source_hash(self, source_id: int, sha256: str) -> None:
        self.conn.execute("UPDATE sources SET sha256=? WHERE id=?", (sha256, source_id))

    def flush(self) -> None:
        self.conn.commit()

    def set_source_status(
        self,
        source_id: int,
        status: str,
        reason_code: str = "",
        reason_detail: str = "",
        asset_id: int | None = None,
    ) -> None:
        self.conn.execute(
            "UPDATE sources SET status=?, reason_code=?, reason_detail=?, asset_id=? WHERE id=?",
            (status, reason_code, reason_detail, asset_id, source_id),
        )

    def set_cleanup_state(self, source_id: int, state: str, detail: str = "") -> None:
        self.conn.execute(
            "UPDATE sources SET cleanup_state=?, cleanup_detail=? WHERE id=?",
            (state, detail, source_id),
        )

    def get_run(self, run_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def delete_asset(self, asset_id: int) -> None:
        self.conn.execute("DELETE FROM assets WHERE id=?", (asset_id,))

    def add_asset(
        self,
        run_id: int,
        kind: str,
        rel_path: str,
        source_rel_path: str,
        width: int,
        height: int,
        has_alpha: bool,
        phash_hex: str,
        dhash_hex: str,
        pixel_hash: str,
        file_sha256: str,
        target_webp_size: int,
        source_mtime_ns: int,
        icc_path: str | None = None,
        thumb_path: str | None = None,
    ) -> int:
        cur = self.conn.execute(
            """INSERT INTO assets(
                run_id, kind, rel_path, source_rel_path, width, height, has_alpha,
                phash_hex, dhash_hex, pixel_hash, file_sha256, target_webp_size,
                source_mtime_ns, icc_path, thumb_path
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id,
                kind,
                rel_path,
                source_rel_path,
                width,
                height,
                int(has_alpha),
                phash_hex,
                dhash_hex,
                pixel_hash,
                file_sha256,
                target_webp_size,
                source_mtime_ns,
                icc_path,
                thumb_path,
            ),
        )
        return int(cur.lastrowid)

    def add_alias(self, asset_id: int, source_rel_path: str, marker_rel_path: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO aliases(asset_id, source_rel_path, marker_rel_path) VALUES (?,?,?)",
            (asset_id, source_rel_path, marker_rel_path),
        )

    def alias_markers(self, asset_id: int) -> list[str]:
        rows = self.conn.execute(
            "SELECT marker_rel_path FROM aliases WHERE asset_id=?", (asset_id,)
        ).fetchall()
        return [row["marker_rel_path"] for row in rows]

    def get_asset(self, asset_id: int) -> AssetRow | None:
        row = self.conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        return _asset(row) if row else None

    def get_asset_lite(self, asset_id: int) -> AssetRow | None:
        return self.get_asset(asset_id)

    def get_assets_for_run(self, run_id: int, kind: str | None = None) -> list[AssetRow]:
        if kind:
            rows = self.conn.execute(
                "SELECT * FROM assets WHERE run_id=? AND kind=? ORDER BY id",
                (run_id, kind),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM assets WHERE run_id=? ORDER BY id", (run_id,)
            ).fetchall()
        return [_asset(row) for row in rows]

    def get_all_assets(self) -> list[AssetRow]:
        rows = self.conn.execute("SELECT * FROM assets ORDER BY id").fetchall()
        return [_asset(row) for row in rows]

    def set_asset_thumb(self, asset_id: int, thumb_path: str | None) -> None:
        self.conn.execute(
            "UPDATE assets SET thumb_path=? WHERE id=?", (thumb_path, asset_id)
        )

    def get_sources_for_run(self, run_id: int) -> list[SourceRow]:
        rows = self.conn.execute(
            """SELECT s.*, a.kind AS asset_kind, a.rel_path AS asset_rel_path,
                      CASE WHEN a.kind='delta' THEN a.delta_size ELSE a.target_webp_size END AS asset_size,
                      a.thumb_path AS thumb_path, a.pixel_hash AS pixel_hash
               FROM sources s LEFT JOIN assets a ON a.id=s.asset_id
               WHERE s.run_id=? ORDER BY s.rel_path COLLATE NOCASE""",
            (run_id,),
        ).fetchall()
        return [_source(row) for row in rows]

    def get_library_sources(
        self,
        root: str | None = None,
        statuses: list[str] | None = None,
        search: str = "",
    ) -> list[SourceRow]:
        clauses: list[str] = []
        values: list[object] = []
        if root:
            clauses.append("r.root=?")
            values.append(root)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"s.status IN ({placeholders})")
            values.extend(statuses)
        if search:
            clauses.append("s.rel_path LIKE ?")
            values.append(f"%{search}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"""SELECT s.*, a.kind AS asset_kind, a.rel_path AS asset_rel_path,
                       CASE WHEN a.kind='delta' THEN a.delta_size ELSE a.target_webp_size END AS asset_size,
                       a.thumb_path AS thumb_path, a.pixel_hash AS pixel_hash
                FROM sources s
                JOIN runs r ON r.id=s.run_id
                LEFT JOIN assets a ON a.id=s.asset_id
                {where}
                ORDER BY s.id DESC""",
            values,
        ).fetchall()
        return [_source(row) for row in rows]

    def get_source(self, source_id: int) -> SourceRow | None:
        row = self.conn.execute(
            """SELECT s.*, a.kind AS asset_kind, a.rel_path AS asset_rel_path,
                      CASE WHEN a.kind='delta' THEN a.delta_size ELSE a.target_webp_size END AS asset_size,
                      a.thumb_path AS thumb_path, a.pixel_hash AS pixel_hash
               FROM sources s LEFT JOIN assets a ON a.id=s.asset_id
               WHERE s.id=?""",
            (source_id,),
        ).fetchone()
        return _source(row) if row else None

    def cleanup_candidates(self, run_id: int) -> list[SourceRow]:
        rows = self.conn.execute(
            """SELECT s.*, a.kind AS asset_kind, a.rel_path AS asset_rel_path,
                      CASE WHEN a.kind='delta' THEN a.delta_size ELSE a.target_webp_size END AS asset_size,
                      a.thumb_path AS thumb_path, a.pixel_hash AS pixel_hash
               FROM sources s LEFT JOIN assets a ON a.id=s.asset_id
               WHERE s.run_id=? AND s.cleanup_state='pending'
               ORDER BY s.id""",
            (run_id,),
        ).fetchall()
        return [_source(row) for row in rows]

    def pending_cleanup_count(self, run_id: int) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM sources WHERE run_id=? AND cleanup_state='pending'",
            (run_id,),
        ).fetchone()
        return int(row["n"]) if row else 0

    def record_cleanup(
        self,
        run_id: int,
        source_id: int,
        action: str,
        state: str,
        source_sha: str,
        dest_path: str = "",
        error: str = "",
    ) -> None:
        self.conn.execute(
            "UPDATE sources SET cleanup_state=?, cleanup_detail=? WHERE id=?",
            (state, error or dest_path, source_id),
        )
        self.conn.execute(
            """INSERT INTO cleanup_actions(
                run_id, source_id, action, state, source_sha_before, dest_path, error, created_at
            ) VALUES (?,?,?,?,?,?,?,?)""",
            (run_id, source_id, action, state, source_sha, dest_path, error, now_ms()),
        )

    def set_asset_group(self, asset_id: int, group_id: int) -> None:
        self.conn.execute("UPDATE assets SET group_id=? WHERE id=?", (group_id, asset_id))

    def add_group(
        self,
        run_id: int,
        base_asset_id: int,
        member_count: int,
        hamming_max: int,
        estimated_savings: int,
    ) -> int:
        cur = self.conn.execute(
            """INSERT INTO groups(run_id, base_asset_id, member_count, hamming_max, estimated_savings)
               VALUES (?,?,?,?,?)""",
            (run_id, base_asset_id, member_count, hamming_max, estimated_savings),
        )
        return int(cur.lastrowid)

    def get_group(self, group_id: int) -> GroupRow | None:
        row = self.conn.execute("SELECT * FROM groups WHERE id=?", (group_id,)).fetchone()
        return _group(row) if row else None

    def set_group_ignored(self, group_id: int, ignored: bool) -> None:
        self.conn.execute(
            "UPDATE groups SET ignored=? WHERE id=?", (int(bool(ignored)), group_id)
        )
        self.conn.commit()

    def update_group_savings(
        self, group_id: int, estimated_savings: int, member_count: int | None = None
    ) -> None:
        if member_count is None:
            self.conn.execute(
                "UPDATE groups SET estimated_savings=? WHERE id=?",
                (estimated_savings, group_id),
            )
        else:
            self.conn.execute(
                "UPDATE groups SET estimated_savings=?, member_count=? WHERE id=?",
                (estimated_savings, member_count, group_id),
            )

    def update_asset_delta(
        self,
        asset_id: int,
        blob_rel_path: str,
        sidecar_rel_path: str,
        delta_sha256: str,
        delta_size: int,
        base_asset_id: int,
        base_pixel_hash: str,
    ) -> None:
        self.conn.execute(
            """UPDATE assets SET kind='delta', delta_blob=?, sidecar_rel_path=?,
                   delta_sha256=?, delta_size=?, base_asset_id=?, base_pixel_hash=?
               WHERE id=?""",
            (
                blob_rel_path,
                sidecar_rel_path,
                delta_sha256,
                delta_size,
                base_asset_id,
                base_pixel_hash,
                asset_id,
            ),
        )

    def materialize_asset(
        self,
        asset_id: int,
        file_sha256: str,
        size: int,
        pixel_hash: str,
    ) -> None:
        self.conn.execute(
            """UPDATE assets SET kind='full', delta_blob=NULL, sidecar_rel_path=NULL,
                   delta_sha256='', delta_size=0, base_asset_id=NULL, base_pixel_hash='',
                   file_sha256=?, target_webp_size=?, pixel_hash=?
               WHERE id=?""",
            (file_sha256, size, pixel_hash, asset_id),
        )

    def get_groups(self, root: str) -> list[GroupRow]:
        rows = self.conn.execute(
            """SELECT g.* FROM groups g JOIN runs r ON r.id=g.run_id
               WHERE r.root=? ORDER BY g.id DESC""",
            (root,),
        ).fetchall()
        return [_group(row) for row in rows]

    def get_group_members(self, group_id: int) -> list[AssetRow]:
        rows = self.conn.execute(
            "SELECT * FROM assets WHERE group_id=? ORDER BY kind DESC, id",
            (group_id,),
        ).fetchall()
        return [_asset(row) for row in rows]

    def count_dependents(self, asset_id: int) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM assets WHERE base_asset_id=? AND kind='delta'",
            (asset_id,),
        ).fetchone()
        return int(row["n"]) if row else 0

    def assets_for_base(self, asset_id: int) -> list[AssetRow]:
        rows = self.conn.execute(
            "SELECT * FROM assets WHERE base_asset_id=? AND kind='delta' ORDER BY id",
            (asset_id,),
        ).fetchall()
        return [_asset(row) for row in rows]

    def set_asset_status(self, asset_id: int, status: str) -> None:
        self.conn.execute("UPDATE assets SET status=? WHERE id=?", (status, asset_id))

    def rename_asset_path(self, asset_id: int, rel_path: str, sidecar_rel_path: str | None) -> None:
        self.conn.execute(
            "UPDATE assets SET rel_path=?, sidecar_rel_path=? WHERE id=?",
            (rel_path, sidecar_rel_path, asset_id),
        )

    def detach_asset_sources(self, asset_id: int, detail: str) -> None:
        self.conn.execute(
            """UPDATE sources
               SET cleanup_state='kept', cleanup_detail=?, asset_id=NULL
               WHERE asset_id=?""",
            (detail, asset_id),
        )

    def stats_for_run(self, run_id: int) -> dict:
        row = self.conn.execute(
            """SELECT
                 COUNT(*) AS total,
                 SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS success,
                 SUM(CASE WHEN status='alias' THEN 1 ELSE 0 END) AS aliases,
                 SUM(CASE WHEN status='skipped' THEN 1 ELSE 0 END) AS skipped,
                 SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
                 SUM(size) AS source_bytes
               FROM sources WHERE run_id=?""",
            (run_id,),
        ).fetchone()
        assets = self.conn.execute(
            """SELECT
                 SUM(CASE WHEN kind='full' THEN 1 ELSE 0 END) AS full_count,
                 SUM(CASE WHEN kind='delta' THEN 1 ELSE 0 END) AS delta_count,
                 COALESCE(SUM(CASE WHEN kind='full' THEN target_webp_size ELSE 0 END),0) AS full_bytes,
                 COALESCE(SUM(CASE WHEN kind='delta' THEN delta_size ELSE 0 END),0) AS delta_bytes,
                 COALESCE(SUM(target_webp_size),0) AS target_bytes
               FROM assets WHERE run_id=?""",
            (run_id,),
        ).fetchone()
        result = dict(row)
        result.update(dict(assets))
        for key in ("total", "success", "aliases", "skipped", "failed", "source_bytes"):
            result[key] = int(result.get(key) or 0)
        for key in (
            "full_count",
            "delta_count",
            "full_bytes",
            "delta_bytes",
            "target_bytes",
        ):
            result[key] = int(result.get(key) or 0)
        result["stored_bytes"] = result["full_bytes"] + result["delta_bytes"]
        result["saved_bytes"] = max(0, result["source_bytes"] - result["stored_bytes"])
        result["webp_saved_bytes"] = max(
            0, result["source_bytes"] - result["target_bytes"]
        )
        result["delta_saved_bytes"] = max(
            0, result["target_bytes"] - result["stored_bytes"]
        )
        return result

    def run_summaries(self, root: str, limit: int = 200) -> list[RunSummary]:
        rows = self.conn.execute(
            "SELECT * FROM runs WHERE root=? ORDER BY id DESC LIMIT ?",
            (root, max(1, int(limit))),
        ).fetchall()
        summaries: list[RunSummary] = []
        for row in rows:
            run_id = int(row["id"])
            try:
                config = json.loads(row["config_json"] or "{}")
            except (TypeError, ValueError):
                config = {}
            if not isinstance(config, dict):
                config = {}
            summaries.append(
                RunSummary(
                    id=run_id,
                    root=str(row["root"]),
                    phase=str(row["phase"] or ""),
                    status=str(row["status"] or ""),
                    started_at=int(row["started_at"]),
                    ended_at=int(row["ended_at"]) if row["ended_at"] else None,
                    config=config,
                    stats=self.stats_for_run(run_id),
                    pending_cleanup=self.pending_cleanup_count(run_id),
                )
            )
        return summaries

    def library_stats(self, root: str) -> dict:
        run_id = self.latest_run(root)
        if run_id is None:
            return {
                "total": 0,
                "success": 0,
                "aliases": 0,
                "skipped": 0,
                "failed": 0,
                "source_bytes": 0,
                "full_count": 0,
                "delta_count": 0,
                "full_bytes": 0,
                "delta_bytes": 0,
                "stored_bytes": 0,
                "saved_bytes": 0,
            }
        return self.stats_for_run(run_id)

    def get_setting(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def finalize_cleanup_states(self, run_id: int) -> None:
        self.conn.execute(
            """UPDATE sources
               SET cleanup_state='kept',
                   cleanup_detail=CASE WHEN status='skipped' THEN reason_code ELSE 'not_processed' END
               WHERE run_id=? AND status IN ('skipped','pending')""",
            (run_id,),
        )

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()
