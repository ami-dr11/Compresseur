"""Audio codecs driven by ffmpeg: Opus, WMA, AC-3, DTS and AMR."""

from __future__ import annotations

import io
import json
import math
import os
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np

from .detect import MediaInfo
from .models import Candidate, CompressionOptions
from .tools import ffmpeg_encoders, ffmpeg_path, ffprobe_path, run_command


AUDIO_SPECS: dict[str, dict[str, Any]] = {
    "opus": {
        "encoder": "libopus",
        "extension": ".opus",
        "codec_name": "opus",
        "rate": 48000,
        "channels": 2,
        "label": "Opus",
    },
    "wma": {
        "encoder": "wmav2",
        "extension": ".wma",
        "codec_name": "wmav2",
        "rate": 48000,
        "channels": 2,
        "label": "WMA",
    },
    "ac3": {
        "encoder": "ac3",
        "extension": ".ac3",
        "codec_name": "ac3",
        "rate": 48000,
        "channels": 2,
        "label": "AC-3",
    },
    "dts": {
        "encoder": "dca",
        "extension": ".dts",
        "codec_name": "dts",
        "rate": 48000,
        "channels": 2,
        "label": "DTS",
    },
    "amr-nb": {
        "encoder": "libopencore_amrnb",
        "extension": ".amr",
        "codec_name": "amr_nb",
        "rate": 8000,
        "channels": 1,
        "label": "AMR-NB",
        "format": "amr",
    },
    "amr-wb": {
        "encoder": "libvo_amrwbenc",
        "extension": ".awb",
        "codec_name": "amr_wb",
        "rate": 16000,
        "channels": 1,
        "label": "AMR-WB",
        "format": "amr",
    },
}


def audio_available() -> bool:
    return bool(ffmpeg_path() and ffprobe_path())


def _has_encoder(name: str) -> bool:
    return name in ffmpeg_encoders()


def audio_codec_status() -> dict[str, bool]:
    return {
        codec_id: audio_available() and _has_encoder(spec["encoder"])
        for codec_id, spec in AUDIO_SPECS.items()
    }


ANALYSIS_RATE = 48000
SAMPLE_SECONDS = 10.0
MAX_LAG_SECONDS = 1.0
LAG_WINDOW_SECONDS = 10.0


def _decode_to_wav(path: str, timeout: float, seconds: float | None = None) -> bytes:
    executable = ffmpeg_path()
    if executable is None:
        raise RuntimeError("ffmpeg n'est pas installé.")
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        path,
    ]
    if seconds is not None:
        command.extend(["-t", f"{seconds:g}"])
    command.extend(
        [
            "-vn",
            "-ac",
            "2",
            "-ar",
            str(ANALYSIS_RATE),
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            "pipe:1",
        ]
    )
    result = run_command(command, timeout=timeout)
    return result.stdout


def _wav_samples(data: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(data), "rb") as stream:
        if stream.getsampwidth() != 2:
            raise ValueError("Format WAV inattendu.")
        channels = max(1, stream.getnchannels())
        frames = stream.readframes(stream.getnframes())
    if len(frames) % 2:
        frames = frames[: len(frames) // 2 * 2]
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float64)
    if channels > 1 and samples.size % channels == 0:
        samples = samples.reshape(-1, channels)
    return samples


def _mono(samples: np.ndarray) -> np.ndarray:
    if samples.ndim == 1:
        return samples
    return samples.mean(axis=1)


def _estimate_lag(original: np.ndarray, compressed: np.ndarray) -> int:
    """Estimate the codec delay by cross-correlating a central window."""

    a = _mono(original)
    b = _mono(compressed)
    if a.size == 0 or b.size == 0:
        return 0

    window = int(LAG_WINDOW_SECONDS * ANALYSIS_RATE)
    start = max(0, (min(a.size, b.size) - window) // 2)
    a = a[start : start + window]
    b = b[start : start + window]
    if a.size == 0 or b.size == 0:
        return 0

    size = 1 << (a.size + b.size - 1).bit_length()
    correlation = np.fft.irfft(
        np.fft.rfft(a, size) * np.conj(np.fft.rfft(b, size)), size
    )
    lags = np.arange(size)
    lags = np.where(lags > size // 2, lags - size, lags)
    max_lag = min(
        int(MAX_LAG_SECONDS * ANALYSIS_RATE),
        a.size - 1,
        b.size - 1,
    )
    if max_lag <= 0:
        return 0
    valid = np.abs(lags) <= max_lag
    return int(lags[np.argmax(np.where(valid, correlation, -np.inf))])


def _aligned_mse(
    original: np.ndarray, compressed: np.ndarray, lag: int
) -> tuple[float, int] | None:
    if lag >= 0:
        count = min(original.shape[0] - lag, compressed.shape[0])
        if count <= 0:
            return None
        left = original[lag : lag + count]
        right = compressed[:count]
    else:
        count = min(original.shape[0], compressed.shape[0] + lag)
        if count <= 0:
            return None
        left = original[:count]
        right = compressed[-lag : -lag + count]
    difference = left - right
    return float(np.mean(difference * difference)), count


def _audio_psnr(original_wav: bytes, compressed_wav: bytes) -> dict[str, Any]:
    """Compare decoded audio after compensating the codec delay.

    Lossy audio codecs insert a variable number of samples at the beginning of
    the decoded stream (encoder/decoder delay).  Comparing sample zero to sample
    zero makes a perfect codec look terrible, so the best alignment is searched
    around zero and the PSNR is computed on the overlapping part.
    """

    original = _wav_samples(original_wav)
    compressed = _wav_samples(compressed_wav)
    if original.size == 0 or compressed.size == 0:
        return {}

    lag = _estimate_lag(original, compressed)
    shortest = min(original.shape[0], compressed.shape[0])
    best: tuple[float, int, int] | None = None
    for candidate_lag in (lag, -lag, 0):
        result = _aligned_mse(original, compressed, candidate_lag)
        if result is None:
            continue
        mse, count = result
        if count < shortest * 0.5:
            continue
        if best is None or mse < best[0]:
            best = (mse, candidate_lag, count)

    if best is None:
        return {}

    mse, lag, _count = best
    if mse == 0:
        return {"psnr": None, "mse": 0.0, "offset_ms": round(lag / 48, 3)}
    psnr = 10 * math.log10((32767 * 32767) / mse)
    return {
        "psnr": round(psnr, 4),
        "mse": round(mse, 6),
        "offset_ms": round(lag / 48, 3),
    }


def _probe_audio(path: str, timeout: float) -> dict[str, Any]:
    executable = ffprobe_path()
    if executable is None:
        raise RuntimeError("ffprobe n'est pas installé.")
    result = run_command(
        [
            executable,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            path,
        ],
        timeout=timeout,
    )
    payload = json.loads(result.stdout.decode("utf-8", "replace"))
    streams = [
        stream
        for stream in payload.get("streams") or []
        if stream.get("codec_type") == "audio"
    ]
    if not streams:
        raise ValueError("Aucun flux audio dans la sortie.")
    stream = streams[0]
    format_info = payload.get("format") or {}
    duration = None
    for value in (format_info.get("duration"), stream.get("duration")):
        try:
            candidate = float(value)
        except (TypeError, ValueError):
            continue
        if candidate > 0:
            duration = candidate
            break
    return {
        "codec_name": stream.get("codec_name"),
        "sample_rate": int(stream["sample_rate"]) if stream.get("sample_rate") else None,
        "channels": int(stream["channels"]) if stream.get("channels") else None,
        "duration": duration,
    }


def _encode_audio(
    source: str,
    destination: str,
    codec_id: str,
    bitrate: float,
    timeout: float,
) -> None:
    executable = ffmpeg_path()
    if executable is None:
        raise RuntimeError("ffmpeg n'est pas installé.")
    spec = AUDIO_SPECS[codec_id]
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        source,
        "-vn",
        "-c:a",
        spec["encoder"],
        "-b:a",
        f"{bitrate:g}k",
        "-ar",
        str(spec["rate"]),
        "-ac",
        str(spec["channels"]),
    ]
    if codec_id == "dts":
        command[command.index("-c:a") : command.index("-c:a")] = ["-strict", "-2"]
    if spec.get("format"):
        command.extend(["-f", spec["format"]])
    command.append(destination)
    run_command(command, timeout=timeout)


def audio_candidates(
    data: bytes,
    filename: str,
    info: MediaInfo,
    options: CompressionOptions,
) -> list[Candidate]:
    """Encode the input with every available audio codec and bitrate."""

    if not audio_available():
        return []

    candidates: list[Candidate] = []
    suffix = Path(filename).suffix.lower() or ".audio"
    stem = Path(filename).stem or "fichier"
    analysis = options.quality_analysis
    if analysis not in ("auto", "full", "sample", "off"):
        analysis = "auto"
    sample_seconds = None
    if analysis == "sample" or (
        analysis == "auto" and (info.duration or 0) > 60
    ):
        sample_seconds = SAMPLE_SECONDS

    source_path = None
    original_wav: bytes | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix="compresseur-audio-", suffix=suffix, delete=False
        ) as stream:
            stream.write(data)
            source_path = stream.name
        if analysis != "off":
            original_wav = _decode_to_wav(
                source_path, options.timeout, seconds=sample_seconds
            )
    except Exception as error:
        if source_path:
            try:
                os.unlink(source_path)
            except OSError:
                pass
        return [
            Candidate(
                codec_id="audio",
                display="Codecs audio",
                mode="lossy",
                payload=b"",
                output_filename=filename,
                error=f"Audio illisible : {error}",
                passed=False,
            )
        ]

    try:
        for codec_id, spec in AUDIO_SPECS.items():
            if not options.allowed(codec_id) or not _has_encoder(spec["encoder"]):
                continue
            for bitrate in options.audio_bitrates.get(codec_id, ()):
                started = time.perf_counter()
                destination = os.path.join(
                    os.path.dirname(source_path),
                    f"output-{codec_id}-{bitrate:g}{spec['extension']}",
                )
                try:
                    _encode_audio(
                        source_path,
                        destination,
                        codec_id,
                        bitrate,
                        options.timeout,
                    )
                    with open(destination, "rb") as stream:
                        payload = stream.read()
                    probe = _probe_audio(destination, options.timeout)
                    if probe["codec_name"] != spec["codec_name"]:
                        raise ValueError(
                            f"Codec inattendu : {probe['codec_name']} "
                            f"au lieu de {spec['codec_name']}."
                        )
                    warnings: list[str] = []
                    if original_wav is None:
                        metrics: dict[str, Any] = {}
                        passed = True
                        warnings.append(
                            "Analyse qualité désactivée : seuils non vérifiés."
                        )
                    else:
                        compressed_wav = _decode_to_wav(
                            destination,
                            options.timeout,
                            seconds=sample_seconds,
                        )
                        metrics = _audio_psnr(original_wav, compressed_wav)
                        if metrics:
                            metrics["analysis"] = (
                                f"sample ({SAMPLE_SECONDS:g} s)"
                                if sample_seconds is not None
                                else "complete"
                            )
                            psnr = metrics.get("psnr")
                            passed = psnr is None or psnr >= options.audio_psnr_min
                        else:
                            passed = False
                            warnings.append(
                                "Qualité audio non mesurable : seuils non vérifiés."
                            )
                    if info.channels and info.channels > 2:
                        warnings.append("Plus de deux canaux : mixage en stéréo.")
                    if (
                        info.duration
                        and probe["duration"]
                        and abs(info.duration - probe["duration"])
                        > max(0.5, info.duration * 0.02)
                    ):
                        warnings.append(
                            "Durée de sortie différente de l'original "
                            f"({probe['duration']:.2f} s contre {info.duration:.2f} s)."
                        )
                    candidates.append(
                        Candidate(
                            codec_id=codec_id,
                            display=f"{spec['label']} {bitrate:g} kbps",
                            mode="lossy",
                            payload=payload,
                            output_filename=f"{stem}{spec['extension']}",
                            params={
                                "bitrate_kbps": bitrate,
                                "encoder": spec["encoder"],
                            },
                            metrics=metrics,
                            media={
                                "duration": probe["duration"],
                                "sample_rate": probe["sample_rate"],
                                "channels": probe["channels"],
                                "codec": probe["codec_name"],
                            },
                            warnings=warnings,
                            elapsed=time.perf_counter() - started,
                            passed=passed,
                        )
                    )
                except Exception as error:
                    candidates.append(
                        Candidate(
                            codec_id=codec_id,
                            display=f"{spec['label']} {bitrate:g} kbps",
                            mode="lossy",
                            payload=b"",
                            output_filename=f"{stem}{spec['extension']}",
                            params={"bitrate_kbps": bitrate},
                            error=f"{type(error).__name__}: {error}",
                            passed=False,
                        )
                    )
                finally:
                    try:
                        os.unlink(destination)
                    except OSError:
                        pass
    finally:
        if source_path:
            try:
                os.unlink(source_path)
            except OSError:
                pass
    return candidates
