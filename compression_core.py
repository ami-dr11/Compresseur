"""Compatibility facade for the historical ``compression_core`` module.

The Streamlit front end imports these four names.  The implementation now
lives in the :mod:`compressor` package.
"""

from compressor import (
    CompressionError,
    available_codecs,
    compress_file,
    decompress_file,
)

__all__ = [
    "CompressionError",
    "available_codecs",
    "compress_file",
    "decompress_file",
]
