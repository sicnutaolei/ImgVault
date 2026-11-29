from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class SourceStatus(str, Enum):
    PENDING = "pending"
    SUCCESS = "success"
    ALIAS = "alias"
    SKIPPED = "skipped"
    FAILED = "failed"


class AssetKind(str, Enum):
    FULL = "full"
    DELTA = "delta"


class CleanupState(str, Enum):
    PENDING = "pending"
    DONE = "done"
    ERROR = "error"
    MISSING = "missing"
    KEPT = "kept"


@dataclass(slots=True)
class ScanItem:
    abs_path: str
    rel_path: str
    ext: str
    size: int
    mtime_ns: int


@dataclass(slots=True)
class ScanSummary:
    root: str
    items: list[ScanItem] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)
    ignored_files: int = 0
    excluded_dirs: list[str] = field(default_factory=list)
    drive_root: bool = False

    @property
    def total_bytes(self) -> int:
        return sum(item.size for item in self.items)


@dataclass(slots=True)
class CompressResult:
    item: ScanItem
    status: str
    reason_code: str = ""
    reason_detail: str = ""
    temp_path: str = ""
    icc_temp_path: str = ""
    width: int = 0
    height: int = 0
    has_alpha: bool = False
    output_size: int = 0
    file_sha256: str = ""
    pixel_hash: str = ""
    phash_hex: str = ""
    dhash_hex: str = ""
    source_sha256: str = ""
    thumb_bytes: bytes = b""


@dataclass(slots=True)
class AssetRow:
    id: int
    run_id: int
    kind: str
    rel_path: str
    sidecar_rel_path: str | None
    group_id: int | None
    base_asset_id: int | None
    width: int
    height: int
    has_alpha: bool
    phash_hex: str
    dhash_hex: str
    pixel_hash: str
    base_pixel_hash: str
    file_sha256: str
    target_webp_size: int
    delta_blob: str | None
    delta_sha256: str
    delta_size: int
    icc_path: str | None
    source_mtime_ns: int
    thumb_path: str | None = None
    status: str = "ok"


@dataclass(slots=True)
class SourceRow:
    id: int
    run_id: int
    abs_path: str
    rel_path: str
    ext: str
    size: int
    mtime_ns: int
    sha256: str
    status: str
    reason_code: str
    reason_detail: str
    asset_id: int | None
    cleanup_state: str
    cleanup_detail: str
    asset_kind: str | None = None
    asset_rel_path: str | None = None
    asset_size: int = 0
    thumb_path: str | None = None
    pixel_hash: str = ""


@dataclass(slots=True)
class GroupRow:
    id: int
    run_id: int
    base_asset_id: int
    member_count: int
    hamming_max: int
    estimated_savings: int
    ignored: bool


@dataclass(slots=True)
class DeltaResult:
    ok: bool
    reason_code: str = ""
    reason_detail: str = ""
    blob_path: str = ""
    sidecar_path: str = ""
    container_size: int = 0
    header_size: int = 0
    payload_size: int = 0
    width: int = 0
    height: int = 0
    channels: int = 0
    base_pixel_hash: str = ""
    target_pixel_hash: str = ""
    blob_sha256: str = ""
    thumb_bytes: bytes = b""


@dataclass(slots=True)
class MaterializeResult:
    ok: bool
    reason_code: str = ""
    reason_detail: str = ""
    file_sha256: str = ""
    size: int = 0
    pixel_hash: str = ""


@dataclass(slots=True)
class CleanupSummary:
    trashed: int = 0
    moved_failed: int = 0
    kept: int = 0
    errors: list[str] = field(default_factory=list)
    bytes_trashed: int = 0
    bytes_moved: int = 0


@dataclass(slots=True)
class CleanupPlan:
    run_id: int
    trash_count: int = 0
    move_count: int = 0
    keep_count: int = 0
    problem_count: int = 0
    bytes_trash: int = 0
    bytes_move: int = 0
    problems: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PipelineResult:
    run_id: int
    root: str
    cancelled: bool
    phase: str
    stats: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    success: int = 0
    failed: int = 0
    skipped: int = 0
    aliases: int = 0
    groups: int = 0
    delta_assets: int = 0
    delta_saved: int = 0
    elapsed_seconds: float = 0.0


@dataclass(slots=True)
class RunSummary:
    id: int
    root: str
    phase: str
    status: str
    started_at: int
    ended_at: int | None
    config: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    pending_cleanup: int = 0
