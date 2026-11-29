"""Data structures shared by the compression pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class QualityThresholds:
    """Acceptance thresholds for a lossy candidate."""

    mse_max: float | None = 35.0
    psnr_min: float | None = 35.0
    ssim_min: float | None = 0.95
    mae_max: float | None = None

    def accepts(self, metrics: dict[str, Any]) -> bool:
        if not metrics:
            return False
        if self.mse_max is not None:
            mse = metrics.get("mse")
            if mse is None or mse > self.mse_max:
                return False
        if self.psnr_min is not None:
            psnr = metrics.get("psnr")
            if psnr is not None and psnr < self.psnr_min:
                return False
        if self.ssim_min is not None:
            ssim = metrics.get("ssim")
            if ssim is None or ssim < self.ssim_min:
                return False
        if self.mae_max is not None:
            mae = metrics.get("mae")
            if mae is None or mae > self.mae_max:
                return False
        return True


@dataclass
class CompressionOptions:
    """Options for one compression run.

    ``mode`` is ``auto`` (lossy allowed for media), ``lossless`` (generic
    codecs only) or ``lossy`` (media codecs enabled; generic candidates are
    still included when ``include_generic`` is true).
    """

    mode: str = "auto"
    codecs: tuple[str, ...] | None = None
    preferred_codec: str | None = None
    include_generic: bool = True
    image_quality_levels: tuple[int, ...] = (30, 50, 70, 85)
    jxl_quality_levels: tuple[int, ...] = (70, 85, 95)
    include_jxl_lossless: bool = True
    audio_bitrates: dict[str, tuple[float, ...]] = field(
        default_factory=lambda: {
            "opus": (32, 64, 96, 128),
            "wma": (64, 128, 192),
            "ac3": (128, 192, 256),
            "dts": (384, 768, 1536),
            "amr-nb": (12.2,),
            "amr-wb": (23.85,),
        }
    )
    video_crfs: dict[str, tuple[int, ...]] = field(
        default_factory=lambda: {
            "vp8": (30, 40, 50),
            "vp9": (28, 32, 36, 40),
            "h265": (26, 30, 34),
        }
    )
    image_thresholds: QualityThresholds = field(
        default_factory=lambda: QualityThresholds(
            mse_max=35.0, psnr_min=35.0, ssim_min=0.95
        )
    )
    video_thresholds: QualityThresholds = field(
        default_factory=lambda: QualityThresholds(
            mse_max=None, psnr_min=35.0, ssim_min=0.95
        )
    )
    audio_psnr_min: float = 30.0
    quality_analysis: str = "auto"  # auto, full, sample, off
    max_input_size: int = 500 * 1024 * 1024
    timeout: float = 600.0

    def allowed(self, codec_id: str) -> bool:
        if self.codecs is None:
            return True
        return codec_id in self.codecs


@dataclass
class Candidate:
    """One compressed candidate produced by a codec."""

    codec_id: str
    display: str
    mode: str
    payload: bytes
    output_filename: str
    params: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    media: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    elapsed: float = 0.0
    passed: bool = True
    error: str | None = None
    pixel_lossless: bool = False

    @property
    def size(self) -> int:
        return len(self.payload)

    def summary(self) -> dict[str, Any]:
        return {
            "codec_id": self.codec_id,
            "display": self.display,
            "mode": self.mode,
            "size": self.size,
            "elapsed": round(self.elapsed, 3),
            "params": self.params,
            "metrics": self.metrics,
            "media": self.media,
            "warnings": self.warnings,
            "passed": self.passed,
            "error": self.error,
            "pixel_lossless": self.pixel_lossless,
        }


@dataclass
class AnalysisResult:
    """All candidates for a file plus the selected one."""

    filename: str
    media_info: dict[str, Any]
    candidates: list[Candidate]
    selected: Candidate | None
    warnings: list[str] = field(default_factory=list)
    container: bytes = b""
    metadata: dict[str, Any] = field(default_factory=dict)
