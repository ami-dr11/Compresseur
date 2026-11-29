"""Compatibility facade for the historical ``compression_core`` module.

The Streamlit front end imports the four core functions from here.  The
implementation now lives in the :mod:`compressor` package.  Two display helpers
are also exposed for the compressed result panel.
"""

from pathlib import Path

from compressor import (
    CompressionError,
    available_codecs,
    compress_file,
    decompress_file,
)
from compressor.codecs import get_codec
from compressor.container import parse_container
from compressor.preview import preview_image


def native_output(container: bytes) -> tuple[bytes, str]:
    """Return the compressed payload and its native filename.

    For lossy media the payload is the compressed media itself.  For lossless
    files the payload is the codec stream and the codec extension is appended
    to the filename.
    """

    version, metadata, payload = parse_container(container)
    if version == 1:
        return payload, Path(str(metadata["filename"])).name
    name = str(metadata["output_filename"])
    if metadata.get("mode") == "lossless":
        codec = get_codec(str(metadata["codec_id"]))
        if codec is not None:
            name = f"{name}{codec.extension}"
    return payload, Path(name).name


__all__ = [
    "CompressionError",
    "available_codecs",
    "compress_file",
    "decompress_file",
    "native_output",
    "preview_image",
]
