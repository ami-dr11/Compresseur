"""Video codecs driven by ffmpeg: VP8, VP9 and H.265."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from .detect import MediaInfo
from .models import Candidate, CompressionOptions
from .tools import ffmpeg_encoders, ffmpeg_path, ffprobe_path, run_command


VIDEO_SPECS: dict[str, dict[str, Any]] = {
    "vp8": {
        "encoder": "libvpx",
        "extension": ".webm",
        "codec_name": "vp8",
        "audio_encoder": "libopus",
        "audio_bitrate": 64,
        "label": "VP8",
    },
    "vp9": {
        "encoder": "libvpx-vp9",
        "extension": ".webm",
        "codec_name": "vp9",
        "audio_encoder": "libopus",
        "audio_bitrate": 64,
        "label": "VP9",
    },
    "h265": {
        "encoder": "libx265",
        "extension": ".mp4",
        "codec_name": "hevc",
        "audio_encoder": "aac",
        "audio_bitrate": 128,
        "label": "H.265",
    },
}


def video_available() -> bool:
    return bool(ffmpeg_path() and ffprobe_path())


def video_codec_status() -> dict[str, bool]:
    encoders = ffmpeg_encoders()
    return {
        codec_id: video_available() and spec["encoder"] in encoders
        for codec_id, spec in VIDEO_SPECS.items()
    }


def _probe_video(path: str, timeout: float) -> dict[str, Any]:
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
    streams = payload.get("streams") or []
    video_streams = [
        stream
        for stream in streams
        if stream.get("codec_type") == "video"
        and not (stream.get("disposition") or {}).get("attached_pic")
    ]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
    if not video_streams:
        raise ValueError("Aucun flux vidéo dans la sortie.")
    video = video_streams[0]
    format_info = payload.get("format") or {}
    duration = None
    for value in (format_info.get("duration"), video.get("duration")):
        try:
            candidate = float(value)
        except (TypeError, ValueError):
            continue
        if candidate > 0:
            duration = candidate
            break
    return {
        "codec_name": video.get("codec_name"),
        "width": video.get("width"),
        "height": video.get("height"),
        "duration": duration,
        "has_audio": bool(audio_streams),
        "audio_codec": audio_streams[0].get("codec_name") if audio_streams else None,
        "format_name": format_info.get("format_name"),
    }


def _encode_video(
    source: str,
    destination: str,
    codec_id: str,
    crf: int,
    timeout: float,
) -> None:
    executable = ffmpeg_path()
    if executable is None:
        raise RuntimeError("ffmpeg n'est pas installé.")
    spec = VIDEO_SPECS[codec_id]
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        source,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-sn",
        "-dn",
        "-vf",
        "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-c:v",
        spec["encoder"],
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        spec["audio_encoder"],
        "-b:a",
        f"{spec['audio_bitrate']}k",
    ]
    if codec_id == "vp8":
        command.extend(
            ["-crf", str(crf), "-b:v", "0", "-deadline", "good", "-cpu-used", "4"]
        )
    elif codec_id == "vp9":
        command.extend(
            [
                "-crf",
                str(crf),
                "-b:v",
                "0",
                "-deadline",
                "good",
                "-cpu-used",
                "4",
                "-row-mt",
                "1",
            ]
        )
    else:
        command.extend(
            [
                "-crf",
                str(crf),
                "-preset",
                "fast",
                "-tag:v",
                "hvc1",
                "-movflags",
                "+faststart",
            ]
        )
    command.append(destination)
    run_command(command, timeout=timeout)


def _parse_metric(output: str, pattern: str) -> float | None:
    match = re.search(pattern, output)
    if not match:
        return None
    value = match.group(1)
    if value.lower() in ("inf", "infinite", "nan"):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _video_metrics(
    original: str,
    compressed: str,
    info: MediaInfo,
    options: CompressionOptions,
) -> dict[str, Any]:
    if options.quality_analysis == "off":
        return {}
    if not info.width or not info.height:
        return {}

    executable = ffmpeg_path()
    if executable is None:
        return {}

    sample = options.quality_analysis == "sample" or (
        options.quality_analysis == "auto"
        and (info.duration or 0) > 60
    )
    width = max(2, int(info.width) // 2 * 2)
    height = max(2, int(info.height) // 2 * 2)

    def run_filter(name: str) -> str:
        command = [executable, "-hide_banner", "-loglevel", "info"]
        if sample:
            command.extend(["-t", "10"])
        command.extend(["-i", original])
        if sample:
            command.extend(["-t", "10"])
        command.extend(
            [
                "-i",
                compressed,
                "-an",
                "-lavfi",
                (
                    f"[0:v]scale={width}:{height}:flags=bicubic,format=yuv420p[a];"
                    f"[1:v]scale={width}:{height}:flags=bicubic,format=yuv420p[b];"
                    f"[a][b]{name}"
                ),
                "-f",
                "null",
                "-",
            ]
        )
        result = run_command(command, timeout=options.timeout)
        return result.stderr.decode("utf-8", "replace")

    metrics: dict[str, Any] = {}
    try:
        output = run_filter("psnr")
        psnr = _parse_metric(output, r"average:(\S+)")
        metrics["psnr"] = None if psnr is None else round(psnr, 4)
    except Exception:
        pass
    try:
        output = run_filter("ssim")
        ssim = _parse_metric(output, r"All:([0-9.]+)")
        metrics["ssim"] = None if ssim is None else round(ssim, 6)
    except Exception:
        pass
    if sample:
        metrics["analysis"] = "sample (10 s)"
    elif metrics:
        metrics["analysis"] = "complete"
    return metrics


def video_candidates(
    data: bytes,
    filename: str,
    info: MediaInfo,
    options: CompressionOptions,
) -> list[Candidate]:
    """Encode the input with every available video codec and CRF."""

    if not video_available():
        return []

    candidates: list[Candidate] = []
    suffix = Path(filename).suffix.lower() or ".video"
    stem = Path(filename).stem or "fichier"
    source_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix="compresseur-video-", suffix=suffix, delete=False
        ) as stream:
            stream.write(data)
            source_path = stream.name
    except OSError as error:
        return [
            Candidate(
                codec_id="video",
                display="Codecs vidéo",
                mode="lossy",
                payload=b"",
                output_filename=filename,
                error=f"Vidéo illisible : {error}",
                passed=False,
            )
        ]

    try:
        for codec_id, spec in VIDEO_SPECS.items():
            if not options.allowed(codec_id):
                continue
            if spec["encoder"] not in ffmpeg_encoders():
                continue
            for crf in options.video_crfs.get(codec_id, ()):
                started = time.perf_counter()
                destination = os.path.join(
                    os.path.dirname(source_path),
                    f"output-{codec_id}-{crf}{spec['extension']}",
                )
                try:
                    _encode_video(
                        source_path,
                        destination,
                        codec_id,
                        crf,
                        options.timeout,
                    )
                    with open(destination, "rb") as stream:
                        payload = stream.read()
                    probe = _probe_video(destination, options.timeout)
                    if probe["codec_name"] != spec["codec_name"]:
                        raise ValueError(
                            f"Codec inattendu : {probe['codec_name']} "
                            f"au lieu de {spec['codec_name']}."
                        )
                    metrics = _video_metrics(
                        source_path, destination, info, options
                    )
                    warnings: list[str] = []
                    if (
                        info.duration
                        and probe["duration"]
                        and abs(info.duration - probe["duration"])
                        > max(1.0, info.duration * 0.02)
                    ):
                        warnings.append(
                            "Durée de sortie différente de l'original "
                            f"({probe['duration']:.2f} s contre {info.duration:.2f} s)."
                        )
                    if info.has_audio and not probe["has_audio"]:
                        warnings.append("La piste audio n'a pas été conservée.")
                    if metrics:
                        passed = options.video_thresholds.accepts(metrics)
                    else:
                        passed = options.quality_analysis == "off"
                        warnings.append(
                            "Analyse qualité désactivée : seuils non vérifiés."
                            if passed
                            else "Qualité vidéo non mesurable : seuils non vérifiés."
                        )
                    candidates.append(
                        Candidate(
                            codec_id=codec_id,
                            display=f"{spec['label']} CRF {crf}",
                            mode="lossy",
                            payload=payload,
                            output_filename=f"{stem}{spec['extension']}",
                            params={
                                "crf": crf,
                                "encoder": spec["encoder"],
                                "audio_encoder": spec["audio_encoder"],
                            },
                            metrics=metrics,
                            media={
                                "width": probe["width"],
                                "height": probe["height"],
                                "duration": probe["duration"],
                                "codec": probe["codec_name"],
                                "has_audio": probe["has_audio"],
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
                            display=f"{spec['label']} CRF {crf}",
                            mode="lossy",
                            payload=b"",
                            output_filename=f"{stem}{spec['extension']}",
                            params={"crf": crf},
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
