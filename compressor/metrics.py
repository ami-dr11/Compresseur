"""Image quality metrics (MSE, PSNR, SSIM, MAE) without extra dependencies."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from PIL import Image, ImageOps


def _rgb(image: Image.Image) -> Image.Image:
    """Return an RGB image, compositing transparency on white."""

    if image.mode in ("RGBA", "LA") or (
        image.mode == "P" and "transparency" in image.info
    ):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def _luma(array: np.ndarray) -> np.ndarray:
    return (
        0.299 * array[..., 0]
        + 0.587 * array[..., 1]
        + 0.114 * array[..., 2]
    )


def _box_mean(values: np.ndarray, radius: int) -> np.ndarray:
    """Mean over a square window using an integral image."""

    if radius <= 0:
        return values
    padded = np.pad(values, radius, mode="reflect")
    integral = padded.cumsum(0).cumsum(1)
    integral = np.pad(integral, ((1, 0), (1, 0)), mode="constant")
    window = 2 * radius + 1
    total = (
        integral[window:, window:]
        - integral[:-window, window:]
        - integral[window:, :-window]
        + integral[:-window, :-window]
    )
    return total / (window * window)


def ssim(original: np.ndarray, compressed: np.ndarray) -> float:
    """Structural similarity on 2D luminance arrays (Wang et al.)."""

    if original.shape != compressed.shape:
        raise ValueError("Les images n'ont pas la même taille.")
    if original.size == 0:
        return 1.0
    if min(original.shape) < 3:
        return 1.0 if np.array_equal(original, compressed) else 0.0

    radius = 5 if min(original.shape) >= 11 else max(1, (min(original.shape) - 1) // 2)
    mu_a = _box_mean(original, radius)
    mu_b = _box_mean(compressed, radius)
    sigma_a = _box_mean(original * original, radius) - mu_a * mu_a
    sigma_b = _box_mean(compressed * compressed, radius) - mu_b * mu_b
    sigma_ab = _box_mean(original * compressed, radius) - mu_a * mu_b
    sigma_a = np.maximum(sigma_a, 0.0)
    sigma_b = np.maximum(sigma_b, 0.0)

    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    numerator = (2 * mu_a * mu_b + c1) * (2 * sigma_ab + c2)
    denominator = (mu_a * mu_a + mu_b * mu_b + c1) * (sigma_a + sigma_b + c2)
    return float(np.mean(numerator / denominator))


def image_metrics(original: Image.Image, compressed: Image.Image) -> dict[str, Any]:
    """Compare two images and return MSE, PSNR, SSIM and MAE."""

    original = ImageOps.exif_transpose(original)
    compressed = ImageOps.exif_transpose(compressed)
    if original.size != compressed.size:
        raise ValueError(
            f"Tailles différentes : {original.size} contre {compressed.size}."
        )

    original_rgb = _rgb(original)
    compressed_rgb = _rgb(compressed)
    a = np.asarray(original_rgb, dtype=np.float64)
    b = np.asarray(compressed_rgb, dtype=np.float64)
    difference = a - b
    mse = float(np.mean(difference * difference))
    mae = float(np.mean(np.abs(difference)))
    psnr = None if mse == 0 else 10 * math.log10((255 * 255) / mse)
    ssim_value = 1.0 if mse == 0 else ssim(_luma(a), _luma(b))
    return {
        "mse": round(mse, 6),
        "psnr": None if psnr is None else round(psnr, 4),
        "ssim": round(ssim_value, 6),
        "mae": round(mae, 6),
    }


def format_metrics(metrics: dict[str, Any]) -> str:
    if not metrics:
        return "N/A"
    parts = []
    if metrics.get("mse") is not None:
        parts.append(f"MSE {metrics['mse']:.2f}")
    if "psnr" in metrics:
        psnr = metrics["psnr"]
        parts.append("PSNR ∞" if psnr is None else f"PSNR {psnr:.2f} dB")
    if metrics.get("ssim") is not None:
        parts.append(f"SSIM {metrics['ssim']:.4f}")
    if metrics.get("mae") is not None:
        parts.append(f"MAE {metrics['mae']:.2f}")
    return " | ".join(parts)
