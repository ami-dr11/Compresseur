"""Backend compression engine for the file compression platform."""

from .errors import CompressionError
from .models import AnalysisResult, Candidate, CompressionOptions, QualityThresholds
from .pipeline import (
    analyze_file,
    available_codecs,
    available_media_codecs,
    compress_file,
    decompress_file,
)

__all__ = [
    "AnalysisResult",
    "Candidate",
    "CompressionError",
    "CompressionOptions",
    "QualityThresholds",
    "analyze_file",
    "available_codecs",
    "available_media_codecs",
    "compress_file",
    "decompress_file",
]
