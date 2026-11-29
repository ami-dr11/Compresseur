"""Tests for the multi-codec backend: media codecs and container versions."""

from __future__ import annotations

import hashlib
import json
import math
import struct
import subprocess
import tempfile
import unittest
import wave
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image

from compressor import (
    CompressionError,
    CompressionOptions,
    analyze_file,
    compress_file,
    decompress_file,
)
from compressor.audio import audio_codec_status
from compressor.codecs import get_codec
from compressor.container import MAGIC_V1
from compressor.images import image_codec_status
from compressor.tools import ffmpeg_path
from compressor.video import video_codec_status
from compression_core import native_output, preview_image


def make_image(size: tuple[int, int] = (96, 96)) -> bytes:
    image = Image.new("RGB", size)
    pixels = image.load()
    width, height = size
    for y in range(height):
        for x in range(width):
            pixels[x, y] = (
                (x * 255) // max(1, width - 1),
                (y * 255) // max(1, height - 1),
                ((x + y) * 255) // max(1, width + height - 2),
            )
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def make_wav(seconds: float = 1.0, rate: int = 48000) -> bytes:
    timeline = np.arange(int(rate * seconds)) / rate
    tone = (12000 * np.sin(2 * math.pi * 440 * timeline)).astype(np.int16)
    stereo = np.column_stack([tone, tone])
    buffer = BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes(stereo.tobytes())
    return buffer.getvalue()


class ContainerTests(unittest.TestCase):
    def test_v2_lossless_text_round_trip(self):
        data = ("La compression sans perte reste obligatoire. " * 300).encode()
        container, metadata = compress_file(data, "notes.txt")

        self.assertEqual(metadata["format_version"], 2)
        self.assertEqual(metadata["mode"], "lossless")
        self.assertEqual(metadata["media_type"], "text")
        self.assertIn("(sans perte)", metadata["codec"])
        self.assertNotIn("(sans perte) (sans perte)", metadata["codec"])
        self.assertLessEqual(len(metadata["codec_short"]), 20)
        self.assertIn(metadata["codec_short"], metadata["codec"])
        self.assertGreater(metadata["compressed_size"], 0)

        restored, filename = decompress_file(container)
        self.assertEqual(restored, data)
        self.assertEqual(filename, "notes.txt")

        native, native_name = native_output(container)
        self.assertTrue(native_name.startswith("notes.txt."))
        self.assertEqual(get_codec(metadata["codec_id"]).decompress(native), data)

    def test_v1_container_is_still_readable(self):
        data = b"legacy payload" * 100
        codec = get_codec("xz")
        payload = codec.compress(data)
        metadata = {
            "codec": "xz",
            "filename": "legacy.txt",
            "sha256": hashlib.sha256(data).hexdigest(),
            "original_size": len(data),
        }
        encoded = json.dumps(metadata, separators=(",", ":")).encode("utf-8")
        container = (
            MAGIC_V1 + struct.pack(">I", len(encoded)) + encoded + payload
        )

        restored, filename = decompress_file(container)
        self.assertEqual(restored, data)
        self.assertEqual(filename, "legacy.txt")

    def test_corrupted_v2_payload_is_rejected(self):
        container, _ = compress_file(b"x" * 1000, "data.bin")
        corrupted = container[:-1] + bytes([container[-1] ^ 0xFF])
        with self.assertRaises(CompressionError):
            decompress_file(corrupted)

    def test_empty_file_round_trip(self):
        container, metadata = compress_file(b"", "empty.bin")
        self.assertEqual(metadata["mode"], "lossless")
        restored, filename = decompress_file(container)
        self.assertEqual(restored, b"")
        self.assertEqual(filename, "empty.bin")

    def test_lossless_mode_never_uses_media_codecs(self):
        data = make_image()
        options = CompressionOptions(mode="lossless")
        result = analyze_file(data, "gradient.png", options)
        self.assertEqual(result.metadata["mode"], "lossless")
        self.assertEqual(result.metadata["media_type"], "image")
        restored, filename = decompress_file(result.container)
        self.assertEqual(restored, data)
        self.assertEqual(filename, "gradient.png")


class ImageCodecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = make_image()

    def _analyze(self, codec: str, **kwargs):
        options = CompressionOptions(
            mode="lossy",
            include_generic=False,
            codecs=(codec,),
            preferred_codec=codec,
            **kwargs,
        )
        return analyze_file(self.image, "gradient.png", options)

    @unittest.skipUnless(image_codec_status()["avif"], "AVIF indisponible")
    def test_avif_is_lossy_and_restores_avif(self):
        result = self._analyze("avif", image_quality_levels=(50,))
        self.assertEqual(result.selected.codec_id, "avif")
        metadata = result.metadata
        self.assertEqual(metadata["mode"], "lossy")
        self.assertEqual(metadata["output_filename"], "gradient.avif")
        self.assertIn("(avec perte)", metadata["codec"])
        self.assertEqual(metadata["codec_short"], "AVIF q50")
        self.assertGreater(metadata["metrics"]["psnr"], 30.0)

        restored, filename = decompress_file(result.container)
        self.assertEqual(filename, "gradient.avif")
        self.assertEqual(restored, result.selected.payload)
        self.assertNotEqual(restored, self.image)
        self.assertEqual(restored[4:12], b"ftypavif")

        native, native_name = native_output(result.container)
        self.assertEqual(native, result.selected.payload)
        self.assertEqual(native_name, "gradient.avif")

    def test_png8_restores_a_png(self):
        result = self._analyze("png-8")
        self.assertEqual(result.selected.codec_id, "png-8")
        self.assertEqual(result.metadata["output_filename"], "gradient.png")

        restored, filename = decompress_file(result.container)
        self.assertEqual(filename, "gradient.png")
        self.assertEqual(restored, result.selected.payload)
        self.assertTrue(restored.startswith(b"\x89PNG\r\n\x1a\n"))

    @unittest.skipUnless(image_codec_status()["jpeg-xl"], "JPEG XL indisponible")
    def test_jpeg_xl_lossless_pixels_are_labelled(self):
        result = self._analyze(
            "jpeg-xl",
            jxl_quality_levels=(100,),
            include_jxl_lossless=False,
        )
        self.assertEqual(result.selected.codec_id, "jpeg-xl")
        metadata = result.metadata
        self.assertIn("(pixels identiques)", metadata["codec"])
        self.assertNotIn("(avec perte)", metadata["codec"])
        self.assertIsNone(metadata["metrics"]["psnr"])
        self.assertEqual(metadata["metrics"]["ssim"], 1.0)

        restored, filename = decompress_file(result.container)
        self.assertEqual(filename, "gradient.jxl")
        self.assertTrue(restored.startswith(b"\xff\x0a") or b"JXL " in restored[:16])

    @unittest.skipUnless(image_codec_status()["jpeg-xl"], "JPEG XL indisponible")
    def test_jxl_preview_is_a_png(self):
        result = self._analyze(
            "jpeg-xl",
            jxl_quality_levels=(100,),
            include_jxl_lossless=False,
        )
        restored, filename = decompress_file(result.container)
        preview = preview_image(restored, filename)
        self.assertIsNotNone(preview)
        with Image.open(BytesIO(preview)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (96, 96))

    @unittest.skipUnless(image_codec_status()["djvu"], "DjVu indisponible")
    def test_djvu_restores_a_djvu(self):
        result = self._analyze("djvu")
        self.assertEqual(result.selected.codec_id, "djvu")
        self.assertEqual(result.metadata["output_filename"], "gradient.djvu")

        restored, filename = decompress_file(result.container)
        self.assertEqual(filename, "gradient.djvu")
        self.assertTrue(restored.startswith(b"AT&TFORM"))


class AudioCodecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audio = make_wav()

    @unittest.skipUnless(audio_codec_status().get("opus"), "Opus indisponible")
    def test_opus_is_lossy_and_restores_opus(self):
        options = CompressionOptions(
            mode="lossy",
            include_generic=False,
            codecs=("opus",),
            preferred_codec="opus",
            audio_bitrates={"opus": (64,)},
        )
        result = analyze_file(self.audio, "tone.wav", options)
        self.assertEqual(result.selected.codec_id, "opus")

        metadata = result.metadata
        self.assertEqual(metadata["mode"], "lossy")
        self.assertEqual(metadata["output_filename"], "tone.opus")
        self.assertIn("(avec perte)", metadata["codec"])
        self.assertGreater(metadata["metrics"]["psnr"], 30.0)

        restored, filename = decompress_file(result.container)
        self.assertEqual(filename, "tone.opus")
        self.assertEqual(restored, result.selected.payload)
        self.assertTrue(restored.startswith(b"OggS"))

    @unittest.skipUnless(audio_codec_status().get("opus"), "Opus indisponible")
    def test_audio_quality_analysis_can_be_disabled(self):
        options = CompressionOptions(
            mode="lossy",
            include_generic=False,
            codecs=("opus",),
            preferred_codec="opus",
            audio_bitrates={"opus": (64,)},
            quality_analysis="off",
        )
        result = analyze_file(self.audio, "tone.wav", options)
        self.assertEqual(result.selected.metrics, {})
        self.assertTrue(result.selected.passed)
        self.assertTrue(
            any("Analyse qualité désactivée" in item for item in result.warnings)
        )


class VideoCodecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.video: bytes | None = None
        executable = ffmpeg_path()
        if executable is None or not video_codec_status().get("vp8"):
            return
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.mp4"
            subprocess.run(
                [
                    executable,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=duration=0.6:size=64x64:rate=10",
                    "-c:v",
                    "mpeg4",
                    "-q:v",
                    "5",
                    "-pix_fmt",
                    "yuv420p",
                    str(path),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=60,
            )
            cls.video = path.read_bytes()

    @unittest.skipUnless(video_codec_status().get("vp8"), "VP8 indisponible")
    def test_vp8_is_lossy_and_restores_webm(self):
        if self.video is None:
            self.skipTest("Impossible de générer la vidéo de test.")
        options = CompressionOptions(
            mode="lossy",
            include_generic=False,
            codecs=("vp8",),
            preferred_codec="vp8",
            video_crfs={"vp8": (50,)},
        )
        result = analyze_file(self.video, "sample.mp4", options)
        self.assertEqual(result.selected.codec_id, "vp8")

        metadata = result.metadata
        self.assertEqual(metadata["mode"], "lossy")
        self.assertEqual(metadata["output_filename"], "sample.webm")
        self.assertIn("(avec perte)", metadata["codec"])
        self.assertIn("psnr", metadata["metrics"])

        restored, filename = decompress_file(result.container)
        self.assertEqual(filename, "sample.webm")
        self.assertEqual(restored, result.selected.payload)
        self.assertTrue(restored.startswith(b"\x1aE\xdf\xa3"))


if __name__ == "__main__":
    unittest.main()
