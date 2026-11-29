from __future__ import annotations

from dataclasses import dataclass

from imgvault.config import DeltaLimits, PipelineConfig
from imgvault.core.codec import compress_file
from imgvault.core.delta import SIDECAR_ESTIMATE, build_delta
from imgvault.core.models import CompressResult, DeltaResult, ScanItem


def compress_task(item: ScanItem, config: PipelineConfig, staging_dir: str) -> CompressResult:
    return compress_file(item, config, staging_dir)


@dataclass(frozen=True, slots=True)
class DeltaJob:
    asset_id: int
    base_webp: str
    target_webp: str
    target_webp_size: int
    blob_path: str
    ratio: float
    min_saving: int
    max_pixels: int
    level: int = 9


def delta_task(job: DeltaJob) -> tuple[int, DeltaResult]:
    result = build_delta(
        job.base_webp,
        job.target_webp,
        job.target_webp_size,
        job.blob_path,
        limits=DeltaLimits(max_pixels=job.max_pixels),
        ratio=job.ratio,
        min_saving=job.min_saving,
        sidecar_bytes=SIDECAR_ESTIMATE,
        level=job.level,
    )
    return job.asset_id, result
