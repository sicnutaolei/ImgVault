from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    quality: int = 95
    method: int = 4
    similarity_threshold: int = 8
    delta_enabled: bool = True
    generate_thumbnails: bool = True
    delta_ratio: float = 0.90
    delta_min_saving: int = 4096
    workers: int = field(default_factory=lambda: max(1, min(4, os.cpu_count() or 1)))
    delta_workers: int = 2
    max_file_bytes: int = 1_500_000_000
    max_pixels: int = 200_000_000

    def clipped(self) -> "PipelineConfig":
        return PipelineConfig(
            quality=max(1, min(100, int(self.quality))),
            method=max(0, min(6, int(self.method))),
            similarity_threshold=max(0, min(24, int(self.similarity_threshold))),
            delta_enabled=bool(self.delta_enabled),
            generate_thumbnails=bool(self.generate_thumbnails),
            delta_ratio=max(0.30, min(0.99, float(self.delta_ratio))),
            delta_min_saving=max(0, int(self.delta_min_saving)),
            workers=max(1, min(16, int(self.workers))),
            delta_workers=max(1, min(4, int(self.delta_workers))),
            max_file_bytes=max(1, int(self.max_file_bytes)),
            max_pixels=max(1, int(self.max_pixels)),
        )


@dataclass(frozen=True, slots=True)
class DeltaLimits:
    max_pixels: int = 24_000_000
    max_workers: int = 2
