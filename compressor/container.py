"""Binary container format for compressed payloads.

Version 1 is the historical lossless-only format.  Version 2 adds media type,
mode, output filename, output hash and quality metrics.
"""

from __future__ import annotations

import json
import struct
from typing import Any

from .errors import CompressionError


MAGIC_V1 = b"CPRSBIN1"
MAGIC_V2 = b"CPRSBIN2"
HEADER_LENGTH = struct.Struct(">I")
MAX_METADATA_LENGTH = 4 * 1024 * 1024


def build_container(metadata: dict[str, Any], payload: bytes) -> bytes:
    """Wrap ``payload`` and its metadata in a version 2 container."""

    encoded = json.dumps(
        metadata, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    if len(encoded) > MAX_METADATA_LENGTH:
        raise CompressionError("Métadonnées de compression trop volumineuses.")
    return MAGIC_V2 + HEADER_LENGTH.pack(len(encoded)) + encoded + payload


def parse_container(container: bytes) -> tuple[int, dict[str, Any], bytes]:
    """Return ``(version, metadata, payload)`` for a v1 or v2 container."""

    if not isinstance(container, (bytes, bytearray)):
        raise CompressionError("Fichier .bin invalide ou non reconnu.")
    data = bytes(container)
    if data.startswith(MAGIC_V2):
        version = 2
        prefix = len(MAGIC_V2)
    elif data.startswith(MAGIC_V1):
        version = 1
        prefix = len(MAGIC_V1)
    else:
        raise CompressionError("Fichier .bin invalide ou non reconnu.")

    header_end = prefix + HEADER_LENGTH.size
    if len(data) < header_end:
        raise CompressionError("En-tête de compression incomplet.")

    metadata_length = HEADER_LENGTH.unpack(data[prefix:header_end])[0]
    if metadata_length == 0 or metadata_length > MAX_METADATA_LENGTH:
        raise CompressionError("En-tête de compression incomplet.")
    metadata_end = header_end + metadata_length
    if metadata_end > len(data):
        raise CompressionError("En-tête de compression incomplet.")

    try:
        metadata = json.loads(data[header_end:metadata_end].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CompressionError("Métadonnées de compression invalides.") from error
    if not isinstance(metadata, dict):
        raise CompressionError("Métadonnées de compression invalides.")
    return version, metadata, data[metadata_end:]
