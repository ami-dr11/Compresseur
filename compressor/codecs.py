"""Lossless, format-independent codecs (7-Zip, XZ, Bzip2, Brotli, LZ4)."""

from __future__ import annotations

import bz2
import lzma
import os
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from typing import Callable

from .tools import seven_zip_path


DEFAULT_ERRORS = (
    OSError,
    EOFError,
    ValueError,
    zlib.error,
    lzma.LZMAError,
    subprocess.CalledProcessError,
    subprocess.TimeoutExpired,
)


@dataclass(frozen=True)
class GenericCodec:
    name: str
    display: str
    extension: str
    compress: Callable[[bytes], bytes]
    decompress: Callable[[bytes], bytes]
    errors: tuple[type[Exception], ...] = DEFAULT_ERRORS


def _seven_zip_codec(executable: str) -> GenericCodec:
    """Build a codec backed by the optional 7-Zip command line program."""

    def compress(data: bytes) -> bytes:
        with tempfile.TemporaryDirectory(prefix="compresseur-") as directory:
            source = os.path.join(directory, "payload")
            archive = os.path.join(directory, "payload.7z")
            with open(source, "wb") as stream:
                stream.write(data)
            subprocess.run(
                [executable, "a", "-t7z", "-mx=9", "-bd", "-y", archive, "payload"],
                cwd=directory,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=600,
            )
            with open(archive, "rb") as stream:
                return stream.read()

    def decompress(data: bytes) -> bytes:
        with tempfile.TemporaryDirectory(prefix="compresseur-") as directory:
            archive = os.path.join(directory, "payload.7z")
            with open(archive, "wb") as stream:
                stream.write(data)
            result = subprocess.run(
                [executable, "x", "-so", "-bd", "-y", archive, "payload"],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=600,
            )
            return result.stdout

    return GenericCodec(
        "7-zip",
        "7-Zip (LZMA2)",
        ".7z",
        compress,
        decompress,
        (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError),
    )


def _brotli_codec() -> GenericCodec | None:
    try:
        import brotli
    except ImportError:
        return None

    def compress(data: bytes) -> bytes:
        # Quality 11 is slow on incompressible data.  Use 9 for large inputs
        # to keep the interactive pipeline responsive.
        quality = 9 if len(data) > 8 * 1024 * 1024 else 11
        return brotli.compress(data, quality=quality)

    return GenericCodec(
        "brotli",
        "Brotli",
        ".br",
        compress,
        brotli.decompress,
        (brotli.error,),
    )


def _lz4_codec() -> GenericCodec | None:
    try:
        import lz4.frame
    except ImportError:
        return None

    return GenericCodec(
        "lz4",
        "LZ4",
        ".lz4",
        lz4.frame.compress,
        lz4.frame.decompress,
        (RuntimeError,),
    )


def _build_codecs() -> list[GenericCodec]:
    codecs = [
        GenericCodec("xz", "XZ", ".xz", lzma.compress, lzma.decompress),
        GenericCodec("bzip2", "Bzip2", ".bz2", bz2.compress, bz2.decompress),
        GenericCodec("deflate", "Deflate", ".zlib", zlib.compress, zlib.decompress),
    ]
    brotli = _brotli_codec()
    if brotli:
        codecs.append(brotli)
    lz4 = _lz4_codec()
    if lz4:
        codecs.append(lz4)
    seven_zip = seven_zip_path()
    if seven_zip:
        codecs.append(_seven_zip_codec(seven_zip))
    return codecs


def generic_codecs() -> list[GenericCodec]:
    return _build_codecs()


def available_codecs() -> list[str]:
    """Return the names of the universally applicable lossless codecs."""

    return [codec.name for codec in _build_codecs()]


def get_codec(name: str) -> GenericCodec | None:
    return next((codec for codec in _build_codecs() if codec.name == name), None)
