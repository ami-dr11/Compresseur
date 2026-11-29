"""Compression pipeline: detection, candidate generation, selection, container."""

from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from typing import Any

from .audio import audio_candidates, audio_codec_status
from .codecs import available_codecs, generic_codecs, get_codec
from .container import build_container, parse_container
from .detect import MediaInfo, detect
from .errors import CompressionError
from .images import image_candidates, image_codec_status
from .models import AnalysisResult, Candidate, CompressionOptions
from .video import video_candidates, video_codec_status


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _generic_candidates(
    data: bytes, filename: str, options: CompressionOptions
) -> list[Candidate]:
    candidates: list[Candidate] = []
    for codec in generic_codecs():
        if not options.allowed(codec.name):
            continue
        started = time.perf_counter()
        try:
            payload = codec.compress(data)
            if codec.decompress(payload) != data:
                raise ValueError("La vérification sans perte a échoué.")
            candidates.append(
                Candidate(
                    codec_id=codec.name,
                    display=codec.display,
                    mode="lossless",
                    payload=payload,
                    output_filename=filename,
                    params={"codec": codec.name},
                    elapsed=time.perf_counter() - started,
                    passed=True,
                )
            )
        except (MemoryError, KeyboardInterrupt):
            raise
        except Exception as error:
            candidates.append(
                Candidate(
                    codec_id=codec.name,
                    display=codec.display,
                    mode="lossless",
                    payload=b"",
                    output_filename=filename,
                    params={"codec": codec.name},
                    error=f"{type(error).__name__}: {error}",
                    elapsed=time.perf_counter() - started,
                    passed=False,
                )
            )
    return candidates


def _apply_thresholds(
    candidate: Candidate, info: MediaInfo, options: CompressionOptions
) -> bool:
    if candidate.error is not None or not candidate.payload:
        return False
    if candidate.mode == "lossless":
        return True
    if info.media_type in ("image", "document"):
        return bool(candidate.metrics) and options.image_thresholds.accepts(
            candidate.metrics
        )
    if info.media_type == "audio":
        if not candidate.metrics:
            return candidate.passed
        if candidate.metrics.get("mse") is None:
            return False
        psnr = candidate.metrics.get("psnr")
        return psnr is None or psnr >= options.audio_psnr_min
    if info.media_type == "video":
        if not candidate.metrics:
            # Quality analysis was explicitly disabled; keep the candidate
            # selectable but the warning is already attached.
            return candidate.passed
        return options.video_thresholds.accepts(candidate.metrics)
    return False


def _selection_key(candidate: Candidate) -> tuple[Any, ...]:
    psnr = candidate.metrics.get("psnr") if candidate.metrics else None
    ssim = candidate.metrics.get("ssim") if candidate.metrics else None
    return (
        candidate.size,
        0 if candidate.mode == "lossless" else 1,
        -(psnr if psnr is not None else 0),
        -(ssim if ssim is not None else 0),
    )


def _select_candidate(
    candidates: list[Candidate],
    options: CompressionOptions,
) -> tuple[Candidate, list[str]]:
    valid = [c for c in candidates if c.error is None and c.payload]
    if not valid:
        raise CompressionError("Aucun codec n'a pu compresser ce fichier.")

    warnings: list[str] = []
    if options.preferred_codec:
        matches = [c for c in valid if c.codec_id == options.preferred_codec]
        if not matches:
            raise CompressionError(
                f"Codec demandé indisponible : {options.preferred_codec}."
            )
        passed_matches = [c for c in matches if c.passed]
        if passed_matches:
            return min(passed_matches, key=_selection_key), warnings
        warnings.append(
            "Codec sélectionné manuellement : les seuils de qualité ne sont pas respectés."
        )
        return min(matches, key=_selection_key), warnings

    passed = [c for c in valid if c.passed]
    if passed:
        return min(passed, key=_selection_key), warnings

    lossless = [c for c in valid if c.mode == "lossless"]
    if lossless:
        warnings.append(
            "Aucun candidat avec perte ne respecte les seuils ; repli sans perte."
        )
        return min(lossless, key=_selection_key), warnings

    warnings.append(
        "Aucun candidat ne respecte les seuils ; le plus petit fichier avec perte est proposé."
    )
    return min(valid, key=_selection_key), warnings


def _rich_display(candidate: Candidate) -> str:
    if candidate.mode == "lossless":
        mode = "sans perte"
    elif candidate.pixel_lossless:
        mode = "pixels identiques"
    else:
        mode = "avec perte"
    label = f"{candidate.display} ({mode})"
    parts: list[str] = []
    psnr = candidate.metrics.get("psnr") if candidate.metrics else None
    ssim = candidate.metrics.get("ssim") if candidate.metrics else None
    if psnr is not None:
        parts.append(f"PSNR {psnr:.1f} dB")
    elif candidate.metrics and "psnr" in candidate.metrics:
        parts.append("PSNR ∞")
    if ssim is not None:
        parts.append(f"SSIM {ssim:.3f}")
    if parts:
        label += " — " + ", ".join(parts)
    return label


def _short_display(candidate: Candidate) -> str:
    """Compact label that fits in a narrow Streamlit metric tile."""

    return candidate.display


def _metadata(
    *,
    selected: Candidate,
    info: MediaInfo,
    filename: str,
    original: bytes,
    warnings: list[str],
) -> dict[str, Any]:
    all_warnings = list(dict.fromkeys([*info.warnings, *selected.warnings, *warnings]))
    return {
        "format_version": 2,
        "mode": selected.mode,
        "media_type": info.media_type,
        "codec_id": selected.codec_id,
        "codec": _rich_display(selected),
        "codec_short": _short_display(selected),
        "filename": filename,
        "output_filename": selected.output_filename,
        "original_size": len(original),
        "original_sha256": _sha256(original),
        "output_size": len(selected.payload),
        "output_sha256": _sha256(selected.payload),
        "params": selected.params,
        "metrics": selected.metrics,
        "media": selected.media,
        "warnings": all_warnings,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def analyze_file(
    data: bytes,
    filename: str,
    options: CompressionOptions | None = None,
) -> AnalysisResult:
    """Run all applicable codecs and select the best candidate."""

    if not isinstance(data, (bytes, bytearray)):
        raise CompressionError("Le contenu à compresser doit être binaire.")
    data = bytes(data)
    if not isinstance(filename, str) or not filename:
        raise CompressionError("Le nom du fichier est invalide.")
    options = options or CompressionOptions()
    if options.mode not in ("auto", "lossless", "lossy"):
        raise CompressionError(f"Mode de compression inconnu : {options.mode}.")
    if len(data) > options.max_input_size:
        raise CompressionError(
            "Fichier trop volumineux : "
            f"{len(data)} octets (limite {options.max_input_size})."
        )

    info = detect(data, filename)
    candidates: list[Candidate] = []
    if options.include_generic:
        candidates.extend(_generic_candidates(data, filename, options))

    media_candidates: list[Candidate] = []
    if options.mode != "lossless":
        if info.media_type in ("image", "document"):
            if info.is_animated:
                info.warnings.append(
                    "Image animée : les codecs image sont ignorés, "
                    "compression sans perte uniquement."
                )
            else:
                media_candidates = image_candidates(
                    data, filename, info.format, options
                )
        elif info.media_type == "audio":
            media_candidates = audio_candidates(data, filename, info, options)
        elif info.media_type == "video":
            media_candidates = video_candidates(data, filename, info, options)
    candidates.extend(media_candidates)

    for candidate in candidates:
        candidate.passed = _apply_thresholds(candidate, info, options)

    selected, selection_warnings = _select_candidate(candidates, options)
    metadata = _metadata(
        selected=selected,
        info=info,
        filename=filename,
        original=data,
        warnings=selection_warnings,
    )
    container = build_container(metadata, selected.payload)
    metadata["compressed_size"] = len(container)
    return AnalysisResult(
        filename=filename,
        media_info=info.to_dict(),
        candidates=candidates,
        selected=selected,
        warnings=metadata["warnings"],
        container=container,
        metadata=metadata,
    )


def compress_file(
    data: bytes,
    filename: str,
    options: CompressionOptions | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Compatibility API used by the Streamlit front end."""

    result = analyze_file(data, filename, options)
    return result.container, result.metadata


def _validate_metadata(metadata: dict[str, Any], version: int) -> None:
    required = (
        ("codec", "filename", "sha256", "original_size")
        if version == 1
        else (
            "mode",
            "codec_id",
            "filename",
            "output_filename",
            "original_size",
            "original_sha256",
            "output_size",
            "output_sha256",
        )
    )
    for key in required:
        if key not in metadata:
            raise CompressionError("Métadonnées de compression invalides.")
    if version == 2 and metadata.get("mode") not in ("lossless", "lossy"):
        raise CompressionError("Métadonnées de compression invalides.")
    for key in ("filename", "codec_id", "output_filename"):
        if version == 2 and not isinstance(metadata.get(key), str):
            raise CompressionError("Métadonnées de compression invalides.")
    if version == 1 and not isinstance(metadata.get("filename"), str):
        raise CompressionError("Métadonnées de compression invalides.")


def decompress_file(container: bytes) -> tuple[bytes, str]:
    """Restore a lossless original or extract a lossy compressed media."""

    version, metadata, payload = parse_container(container)
    _validate_metadata(metadata, version)

    if version == 1:
        codec_name = metadata["codec"]
        if not isinstance(codec_name, str):
            raise CompressionError("Métadonnées de compression invalides.")
        codec = get_codec(codec_name)
        if codec is None:
            raise CompressionError(
                f"Codec non disponible pour la décompression : {codec_name}."
            )
        try:
            restored = codec.decompress(payload)
        except (MemoryError, KeyboardInterrupt):
            raise
        except Exception as error:
            raise CompressionError("Données compressées endommagées.") from error
        expected_size = metadata["original_size"]
        expected_hash = metadata["sha256"]
        if not isinstance(expected_hash, str):
            raise CompressionError("Métadonnées de compression invalides.")
        if len(restored) != expected_size or _sha256(restored) != expected_hash:
            raise CompressionError(
                "La vérification d'intégrité du fichier a échoué."
            )
        return restored, metadata["filename"]

    expected_output_size = metadata["output_size"]
    expected_output_hash = metadata["output_sha256"]
    if not isinstance(expected_output_size, int) or expected_output_size < 0:
        raise CompressionError("Métadonnées de compression invalides.")
    if not isinstance(expected_output_hash, str):
        raise CompressionError("Métadonnées de compression invalides.")
    if len(payload) != expected_output_size or _sha256(payload) != expected_output_hash:
        raise CompressionError("La vérification d'intégrité du fichier a échoué.")

    if metadata["mode"] == "lossy":
        return payload, metadata["output_filename"]

    codec_id = metadata["codec_id"]
    if not isinstance(codec_id, str):
        raise CompressionError("Métadonnées de compression invalides.")
    codec = get_codec(codec_id)
    if codec is None:
        raise CompressionError(
            f"Codec non disponible pour la décompression : {codec_id}."
        )
    try:
        restored = codec.decompress(payload)
    except (MemoryError, KeyboardInterrupt):
        raise
    except Exception as error:
        raise CompressionError("Données compressées endommagées.") from error
    expected_size = metadata["original_size"]
    expected_hash = metadata["original_sha256"]
    if not isinstance(expected_size, int) or not isinstance(expected_hash, str):
        raise CompressionError("Métadonnées de compression invalides.")
    if len(restored) != expected_size or _sha256(restored) != expected_hash:
        raise CompressionError("La vérification d'intégrité du fichier a échoué.")
    return restored, metadata["filename"]


def available_media_codecs() -> dict[str, Any]:
    """Return the availability of every supported codec family."""

    return {
        "generic": available_codecs(),
        "image": image_codec_status(),
        "audio": audio_codec_status(),
        "video": video_codec_status(),
    }
