"""Image codecs: AVIF, JPEG XL, PNG-8 and DjVu."""

from __future__ import annotations

import os
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, features

from .metrics import image_metrics
from .models import Candidate, CompressionOptions
from .tools import cjxl_path, djxl_path, djvu_tools, run_command


def _stem(filename: str) -> str:
    stem = Path(filename).stem
    return stem or "fichier"


def _output_name(filename: str, extension: str) -> str:
    return f"{_stem(filename)}{extension}"


def avif_available() -> bool:
    try:
        return bool(features.check("avif"))
    except Exception:
        return False


def jxl_available() -> bool:
    return bool(cjxl_path() and djxl_path())


def djvu_available() -> bool:
    return all(djvu_tools().values())


def png8_available() -> bool:
    return True


def image_codec_status() -> dict[str, bool]:
    return {
        "avif": avif_available(),
        "png-8": png8_available(),
        "jpeg-xl": jxl_available(),
        "djvu": djvu_available(),
    }


def _decode_jxl(data: bytes, timeout: float) -> Image.Image:
    executable = djxl_path()
    if executable is None:
        raise RuntimeError("djxl n'est pas installé.")
    with tempfile.TemporaryDirectory(prefix="compresseur-jxl-") as directory:
        source = os.path.join(directory, "payload.jxl")
        output = os.path.join(directory, "decoded.png")
        with open(source, "wb") as stream:
            stream.write(data)
        run_command([executable, source, output, "--quiet"], timeout=timeout)
        image = Image.open(output)
        image.load()
        return image.copy()


def _decode_djvu(data: bytes, timeout: float) -> Image.Image:
    tools = djvu_tools()
    executable = tools.get("ddjvu")
    if not executable:
        raise RuntimeError("ddjvu n'est pas installé.")
    with tempfile.TemporaryDirectory(prefix="compresseur-djvu-") as directory:
        source = os.path.join(directory, "payload.djvu")
        output = os.path.join(directory, "decoded.ppm")
        with open(source, "wb") as stream:
            stream.write(data)
        run_command(
            [executable, "-format=ppm", "-page=1", source, output],
            timeout=timeout,
        )
        image = Image.open(output)
        image.load()
        return image.copy()


def load_image(data: bytes, media_format: str | None, timeout: float = 120) -> Image.Image:
    """Decode the input image, including JXL and DjVu inputs."""

    try:
        image = Image.open(BytesIO(data))
        image.load()
        return image
    except (OSError, ValueError, SyntaxError):
        if media_format == "jxl":
            return _decode_jxl(data, timeout)
        if media_format == "djvu":
            return _decode_djvu(data, timeout)
        raise


def _prepare(image: Image.Image) -> Image.Image:
    """Apply EXIF orientation and make the mode encodable."""

    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGB", "RGBA", "L", "LA"):
        return image
    if image.mode == "P":
        return image.convert("RGBA" if "transparency" in image.info else "RGB")
    return image.convert("RGB")


def _make_candidate(
    *,
    codec_id: str,
    display: str,
    payload: bytes,
    output_filename: str,
    params: dict[str, Any],
    original: Image.Image,
    decoded: Image.Image,
    elapsed: float,
    warnings: list[str] | None = None,
    pixel_lossless: bool = False,
) -> Candidate:
    metrics = image_metrics(original, decoded)
    return Candidate(
        codec_id=codec_id,
        display=display,
        mode="lossy",
        payload=payload,
        output_filename=output_filename,
        params=params,
        metrics=metrics,
        media={
            "width": original.width,
            "height": original.height,
            "format": codec_id,
        },
        warnings=warnings or [],
        elapsed=elapsed,
        passed=True,
        pixel_lossless=pixel_lossless,
    )


def _avif_candidate(
    image: Image.Image,
    filename: str,
    quality: int,
    timeout: float,
) -> Candidate:
    started = time.perf_counter()
    work = _prepare(image)
    if work.mode not in ("RGB", "RGBA", "L", "LA"):
        work = work.convert("RGB")
    buffer = BytesIO()
    try:
        work.save(buffer, format="AVIF", quality=quality, speed=6)
    except TypeError:
        buffer = BytesIO()
        work.save(buffer, format="AVIF", quality=quality)
    payload = buffer.getvalue()
    decoded = Image.open(BytesIO(payload))
    decoded.load()
    warnings = []
    if work.mode in ("RGBA", "LA") and decoded.mode not in ("RGBA", "LA"):
        warnings.append("La transparence n'est pas conservée par AVIF.")
    return _make_candidate(
        codec_id="avif",
        display=f"AVIF q{quality}",
        payload=payload,
        output_filename=_output_name(filename, ".avif"),
        params={"quality": quality, "speed": 6},
        original=work,
        decoded=decoded,
        elapsed=time.perf_counter() - started,
        warnings=warnings,
    )


def _png8_candidate(image: Image.Image, filename: str) -> Candidate:
    started = time.perf_counter()
    work = _prepare(image)
    warnings = []
    if work.mode in ("RGBA", "LA"):
        rgba = work.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        work = background
        warnings.append("Transparence aplatie sur fond blanc pour PNG-8.")
    elif work.mode not in ("RGB", "L"):
        work = work.convert("RGB")

    palette = getattr(Image, "Palette", Image).ADAPTIVE
    quantized = work.convert("P", palette=palette, colors=256)
    buffer = BytesIO()
    quantized.save(buffer, format="PNG", optimize=True)
    payload = buffer.getvalue()
    decoded = Image.open(BytesIO(payload))
    decoded.load()
    return _make_candidate(
        codec_id="png-8",
        display="PNG-8 (256 couleurs)",
        payload=payload,
        output_filename=_output_name(filename, ".png"),
        params={"colors": 256},
        original=work,
        decoded=decoded,
        elapsed=time.perf_counter() - started,
        warnings=warnings,
    )


def _jxl_candidate(
    image: Image.Image,
    filename: str,
    quality: int,
    timeout: float,
) -> Candidate:
    started = time.perf_counter()
    encoder = cjxl_path()
    decoder = djxl_path()
    if encoder is None or decoder is None:
        raise RuntimeError("cjxl/djxl ne sont pas installés.")
    work = _prepare(image)
    with tempfile.TemporaryDirectory(prefix="compresseur-jxl-") as directory:
        source = os.path.join(directory, "input.png")
        output = os.path.join(directory, "output.jxl")
        decoded_path = os.path.join(directory, "decoded.png")
        work.save(source, format="PNG")
        run_command(
            [encoder, source, output, "-q", str(quality)],
            timeout=timeout,
        )
        with open(output, "rb") as stream:
            payload = stream.read()
        run_command([decoder, output, decoded_path, "--quiet"], timeout=timeout)
        decoded = Image.open(decoded_path)
        decoded.load()
        decoded = decoded.copy()
    warnings = []
    if quality >= 100:
        warnings.append("Pixels identiques à l'original, mais fichier non identique.")
    return _make_candidate(
        codec_id="jpeg-xl",
        display="JPEG XL sans perte" if quality >= 100 else f"JPEG XL q{quality}",
        payload=payload,
        output_filename=_output_name(filename, ".jxl"),
        params={"quality": quality, "pixel_lossless": quality >= 100},
        original=work,
        decoded=decoded,
        elapsed=time.perf_counter() - started,
        warnings=warnings,
        pixel_lossless=quality >= 100,
    )


def _djvu_candidate(image: Image.Image, filename: str, timeout: float) -> Candidate:
    started = time.perf_counter()
    tools = djvu_tools()
    if not all(tools.values()):
        raise RuntimeError("Les outils DjVu (cjb2, c44, ddjvu) ne sont pas installés.")
    work = _prepare(image)
    warnings = []
    if work.mode in ("RGBA", "LA"):
        rgba = work.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        work = background
        warnings.append("Transparence aplatie sur fond blanc pour DjVu.")

    grayscale = work.convert("L")
    colors = grayscale.getcolors(maxcolors=3)
    bitonal = work.mode == "1" or (colors is not None and len(colors) <= 2)

    with tempfile.TemporaryDirectory(prefix="compresseur-djvu-") as directory:
        source = os.path.join(directory, "input.tif" if bitonal else "input.ppm")
        output = os.path.join(directory, "output.djvu")
        decoded_path = os.path.join(directory, "decoded.ppm")
        if bitonal:
            work.convert("1").save(source, format="TIFF")
            run_command(
                [tools["cjb2"], "-lossy", source, output],
                timeout=timeout,
            )
            encoder = "cjb2"
        else:
            work.convert("RGB").save(source, format="PPM")
            run_command([tools["c44"], source, output], timeout=timeout)
            encoder = "c44"
        with open(output, "rb") as stream:
            payload = stream.read()
        run_command(
            [tools["ddjvu"], "-format=ppm", "-page=1", output, decoded_path],
            timeout=timeout,
        )
        decoded = Image.open(decoded_path)
        decoded.load()
        decoded = decoded.copy()

    return _make_candidate(
        codec_id="djvu",
        display=f"DjVu ({encoder}, avec perte)",
        payload=payload,
        output_filename=_output_name(filename, ".djvu"),
        params={"encoder": encoder},
        original=work,
        decoded=decoded,
        elapsed=time.perf_counter() - started,
        warnings=warnings,
    )


def image_candidates(
    data: bytes,
    filename: str,
    media_format: str | None,
    options: CompressionOptions,
) -> list[Candidate]:
    """Run every available image codec and return its candidates."""

    if not any(
        options.allowed(codec_id)
        for codec_id in ("avif", "png-8", "jpeg-xl", "djvu")
    ):
        return []

    try:
        image = load_image(data, media_format, timeout=options.timeout)
    except Exception as error:
        return [
            Candidate(
                codec_id="image",
                display="Codecs image",
                mode="lossy",
                payload=b"",
                output_filename=filename,
                error=f"Image illisible : {error}",
                passed=False,
            )
        ]

    if getattr(image, "n_frames", 1) > 1 or getattr(image, "is_animated", False):
        return []

    candidates: list[Candidate] = []
    tasks: list[tuple[str, Any]] = []

    if avif_available() and options.allowed("avif"):
        for quality in options.image_quality_levels:
            tasks.append(
                (
                    "avif",
                    lambda quality=quality: _avif_candidate(
                        image, filename, quality, options.timeout
                    ),
                )
            )
    if png8_available() and options.allowed("png-8"):
        tasks.append(("png-8", lambda: _png8_candidate(image, filename)))
    if jxl_available() and options.allowed("jpeg-xl"):
        for quality in options.jxl_quality_levels:
            tasks.append(
                (
                    "jpeg-xl",
                    lambda quality=quality: _jxl_candidate(
                        image, filename, quality, options.timeout
                    ),
                )
            )
        if options.include_jxl_lossless and 100 not in options.jxl_quality_levels:
            tasks.append(
                (
                    "jpeg-xl",
                    lambda: _jxl_candidate(image, filename, 100, options.timeout),
                )
            )
    if djvu_available() and options.allowed("djvu"):
        tasks.append(("djvu", lambda: _djvu_candidate(image, filename, options.timeout)))

    for codec_id, task in tasks:
        try:
            candidates.append(task())
        except Exception as error:
            candidates.append(
                Candidate(
                    codec_id=codec_id,
                    display=codec_id,
                    mode="lossy",
                    payload=b"",
                    output_filename=filename,
                    error=f"{type(error).__name__}: {error}",
                    passed=False,
                )
            )
    return candidates
