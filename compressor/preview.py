"""Helpers to display compressed results in the Streamlit front end."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image

from .images import load_image


def preview_image(data: bytes, filename: str) -> bytes | None:
    """Return displayable image bytes for a restored file.

    Pillow reads most formats directly.  JPEG XL and DjVu need their command
    line decoder, which is used here to produce a PNG preview.  ``None`` is
    returned when no preview can be generated.
    """

    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
        return data
    except Exception:
        pass

    suffix = Path(filename).suffix.lower()
    if suffix not in (".jxl", ".djvu", ".djv"):
        return None
    media_format = "jxl" if suffix == ".jxl" else "djvu"
    try:
        image = load_image(data, media_format, timeout=30)
        buffer = BytesIO()
        image.convert("RGB").save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:
        return None
