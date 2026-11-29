from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from imgvault.paths import ensure_dir, extended_path

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    root TEXT NOT NULL,
    config_json TEXT NOT NULL,
    phase TEXT NOT NULL DEFAULT 'created',
    status TEXT NOT NULL DEFAULT 'running',
    started_at INTEGER NOT NULL,
    ended_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_runs_root ON runs(root);

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    abs_path TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    ext TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    sha256 TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    reason_code TEXT NOT NULL DEFAULT '',
    reason_detail TEXT NOT NULL DEFAULT '',
    asset_id INTEGER,
    cleanup_state TEXT NOT NULL DEFAULT 'pending',
    cleanup_detail TEXT NOT NULL DEFAULT '',
    UNIQUE(run_id, abs_path)
);
CREATE INDEX IF NOT EXISTS idx_sources_run_status ON sources(run_id, status);
CREATE INDEX IF NOT EXISTS idx_sources_sha ON sources(sha256);
CREATE INDEX IF NOT EXISTS idx_sources_rel ON sources(rel_path);

CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'full',
    rel_path TEXT NOT NULL,
    sidecar_rel_path TEXT,
    source_rel_path TEXT NOT NULL DEFAULT '',
    group_id INTEGER,
    base_asset_id INTEGER,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    has_alpha INTEGER NOT NULL DEFAULT 0,
    phash_hex TEXT NOT NULL DEFAULT '',
    dhash_hex TEXT NOT NULL DEFAULT '',
    pixel_hash TEXT NOT NULL DEFAULT '',
    base_pixel_hash TEXT NOT NULL DEFAULT '',
    file_sha256 TEXT NOT NULL DEFAULT '',
    target_webp_size INTEGER NOT NULL DEFAULT 0,
    delta_blob TEXT,
    delta_sha256 TEXT NOT NULL DEFAULT '',
    delta_size INTEGER NOT NULL DEFAULT 0,
    icc_path TEXT,
    source_mtime_ns INTEGER NOT NULL DEFAULT 0,
    thumb_path TEXT,
    status TEXT NOT NULL DEFAULT 'ok'
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_assets_run_rel ON assets(run_id, rel_path);
CREATE INDEX IF NOT EXISTS idx_assets_kind ON assets(kind, status);
CREATE INDEX IF NOT EXISTS idx_assets_base ON assets(base_asset_id);
CREATE INDEX IF NOT EXISTS idx_assets_group ON assets(group_id);

CREATE TABLE IF NOT EXISTS aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    source_rel_path TEXT NOT NULL,
    marker_rel_path TEXT NOT NULL,
    UNIQUE(asset_id, source_rel_path)
);

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    base_asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    member_count INTEGER NOT NULL DEFAULT 0,
    hamming_max INTEGER NOT NULL DEFAULT 0,
    estimated_savings INTEGER NOT NULL DEFAULT 0,
    ignored INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cleanup_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    state TEXT NOT NULL,
    source_sha_before TEXT NOT NULL DEFAULT '',
    dest_path TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _is_readonly(path: str | os.PathLike[str]) -> bool:
    return not os.path.exists(extended_path(path))


def connect(path: str | os.PathLike[str], readonly: bool = False) -> sqlite3.Connection:
    db_path = Path(path)
    if readonly:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        return conn
    ensure_dir(db_path.parent)
    conn = sqlite3.connect(extended_path(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def initialize(path: str | os.PathLike[str]) -> None:
    conn = connect(path, readonly=False)
    try:
        conn.executescript(SCHEMA_SQL)
        row = conn.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
        if row is None:
            conn.execute("INSERT INTO schema_meta(version) VALUES (?)", (SCHEMA_VERSION,))
        conn.commit()
    finally:
        conn.close()


def backup_database(
    source_path: str | os.PathLike[str],
    destination: str | os.PathLike[str],
) -> str:
    source = Path(source_path)
    if not os.path.isfile(extended_path(source)):
        raise FileNotFoundError(str(source))
    target = Path(destination)
    if os.path.exists(extended_path(target)):
        raise FileExistsError(str(target))
    ensure_dir(target.parent)

    src = connect(source, readonly=True)
    try:
        dst = sqlite3.connect(extended_path(target), timeout=30)
        try:
            src.backup(dst)
            dst.commit()
        finally:
            dst.close()
    finally:
        src.close()
    return str(target)
