"""Content based media detection.

The extension is only a hint: text files are forced to lossless compression,
then images are detected with Pillow, and audio/video with ffprobe.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from .tools import ffprobe_path, run_command


TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".rst",
    ".csv",
    ".tsv",
    ".json",
    ".xml",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".log",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".java",
    ".cs",
    ".go",
    ".rs",
    ".rb",
    ".php",
    ".sh",
    ".bash",
    ".zsh",
    ".bat",
    ".ps1",
    ".sql",
    ".tex",
    ".svg",
}

IMAGE_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".jpe",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
    ".avif",
    ".jxl",
    ".djvu",
    ".djv",
    ".ico",
    ".ppm",
    ".pgm",
    ".pbm",
}

AUDIO_EXTENSIONS = {
    ".wav",
    ".wave",
    ".mp3",
    ".flac",
    ".aac",
    ".ogg",
    ".oga",
    ".opus",
    ".wma",
    ".ac3",
    ".dts",
    ".amr",
    ".awb",
    ".m4a",
    ".aiff",
    ".aif",
    ".ape",
    ".wv",
}

VIDEO_EXTENSIONS = {
    ".mp4",
    ".m4v",
    ".mkv",
    ".webm",
    ".avi",
    ".mov",
    ".wmv",
    ".flv",
    ".mpg",
    ".mpeg",
    ".ts",
    ".m2ts",
    ".ogv",
    ".3gp",
}

DJVU_EXTENSIONS = {".djvu", ".djv"}
JXL_EXTENSIONS = {".jxl"}


@dataclass
class MediaInfo:
    media_type: str
    format: str | None = None
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    n_frames: int | None = None
    is_animated: bool = False
    has_audio: bool = False
    has_video: bool = False
    warnings: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "media_type": self.media_type,
            "format": self.format,
            "width": self.width,
            "height": self.height,
            "duration": self.duration,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "n_frames": self.n_frames,
            "is_animated": self.is_animated,
            "has_audio": self.has_audio,
            "has_video": self.has_video,
            "warnings": list(self.warnings),
            "details": self.details,
        }


def _is_djvu(data: bytes) -> bool:
    return data.startswith(b"AT&TFORM") and (b"DJVU" in data[:32] or b"DJVM" in data[:32])


def _is_jxl(data: bytes) -> bool:
    if data.startswith(b"\xff\x0a"):
        return True
    return data[:12] == b"\x00\x00\x00\x0cJXL \x0d\x0a\x87\x0a"


def _detect_image(data: bytes) -> MediaInfo | None:
    try:
        with Image.open(BytesIO(data)) as image:
            image_format = (image.format or "").lower() or None
            n_frames = int(getattr(image, "n_frames", 1) or 1)
            return MediaInfo(
                "image",
                format=image_format,
                width=image.width,
                height=image.height,
                n_frames=n_frames,
                is_animated=bool(getattr(image, "is_animated", False)) or n_frames > 1,
                details={"mode": image.mode},
            )
    except (OSError, ValueError, SyntaxError):
        return None


def _parse_duration(value: Any) -> float | None:
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return None
    return duration if duration > 0 else None


def _probe(data: bytes, suffix: str) -> MediaInfo | None:
    executable = ffprobe_path()
    if executable is None:
        return None

    path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix="compresseur-probe-", suffix=suffix or ".bin", delete=False
        ) as stream:
            stream.write(data)
            path = stream.name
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
            timeout=60,
        )
        payload = json.loads(result.stdout.decode("utf-8", "replace"))
    except Exception:
        return None
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass

    streams = payload.get("streams") or []
    format_info = payload.get("format") or {}
    duration = _parse_duration(format_info.get("duration"))
    real_video = [
        stream
        for stream in streams
        if stream.get("codec_type") == "video"
        and not (stream.get("disposition") or {}).get("attached_pic")
    ]
    audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]

    if real_video:
        video = real_video[0]
        return MediaInfo(
            "video",
            format=format_info.get("format_name") or video.get("codec_name"),
            width=video.get("width"),
            height=video.get("height"),
            duration=duration or _parse_duration(video.get("duration")),
            has_audio=bool(audio_streams),
            has_video=True,
            details={
                "video_codec": video.get("codec_name"),
                "audio_codec": audio_streams[0].get("codec_name") if audio_streams else None,
                "format_name": format_info.get("format_name"),
                "nb_frames": video.get("nb_frames"),
            },
        )
    if audio_streams:
        audio = audio_streams[0]
        return MediaInfo(
            "audio",
            format=format_info.get("format_name") or audio.get("codec_name"),
            duration=duration or _parse_duration(audio.get("duration")),
            sample_rate=int(audio["sample_rate"]) if audio.get("sample_rate") else None,
            channels=int(audio["channels"]) if audio.get("channels") else None,
            has_audio=True,
            details={
                "audio_codec": audio.get("codec_name"),
                "format_name": format_info.get("format_name"),
                "bit_rate": format_info.get("bit_rate"),
            },
        )
    return None


def detect(data: bytes, filename: str) -> MediaInfo:
    """Return the best guess for the media type of ``data``."""

    suffix = Path(filename).suffix.lower()

    # Text is a hard rule: a .txt file is never re-encoded with loss.
    if suffix in TEXT_EXTENSIONS:
        return MediaInfo("text", format=suffix.lstrip(".") or "text")

    if _is_djvu(data) or suffix in DJVU_EXTENSIONS:
        return MediaInfo(
            "document",
            format="djvu",
            warnings=["DjVu : seule la première page est traitée."],
        )
    if _is_jxl(data) or suffix in JXL_EXTENSIONS:
        return MediaInfo("image", format="jxl")

    image = _detect_image(data)
    if image is not None:
        return image

    probed = _probe(data, suffix)
    if probed is not None:
        return probed

    if suffix in IMAGE_EXTENSIONS:
        return MediaInfo(
            "image",
            format=suffix.lstrip("."),
            warnings=["Format image déclaré par l'extension mais contenu illisible."],
        )
    if suffix in AUDIO_EXTENSIONS:
        return MediaInfo(
            "audio",
            format=suffix.lstrip("."),
            warnings=["ffprobe n'a pas pu analyser ce fichier audio."],
        )
    if suffix in VIDEO_EXTENSIONS:
        return MediaInfo(
            "video",
            format=suffix.lstrip("."),
            warnings=["ffprobe n'a pas pu analyser ce fichier vidéo."],
        )
    return MediaInfo("binary", format=suffix.lstrip(".") or None)
