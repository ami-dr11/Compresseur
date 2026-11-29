"""Command line interface for the compression engine.

Examples::

    python -m compressor methods
    python -m compressor compress photo.jpg --json
    python -m compressor compress audio.wav --codec opus
    python -m compressor restore photo.jpg.bin
    python -m compressor inspect photo.jpg.bin
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .codecs import get_codec
from .container import parse_container
from .models import Candidate, CompressionOptions
from .pipeline import analyze_file, available_media_codecs, decompress_file


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("o", "Ko", "Mo", "Go"):
        if value < 1024 or unit == "Go":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} o"


def _metrics_text(candidate: Candidate) -> str:
    metrics = candidate.metrics
    if not metrics:
        return "N/A"
    parts = []
    if "mse" in metrics and metrics["mse"] is not None:
        parts.append(f"MSE {metrics['mse']:.2f}")
    if "psnr" in metrics:
        parts.append(
            "PSNR ∞" if metrics["psnr"] is None else f"PSNR {metrics['psnr']:.2f} dB"
        )
    if metrics.get("ssim") is not None:
        parts.append(f"SSIM {metrics['ssim']:.4f}")
    if metrics.get("mae") is not None:
        parts.append(f"MAE {metrics['mae']:.2f}")
    if metrics.get("analysis"):
        parts.append(f"({metrics['analysis']})")
    return " | ".join(parts)


def _print_candidates(candidates: list[Candidate], original_size: int) -> None:
    header = (
        f"{'Codec':32} {'Mode':10} {'Taille':>10} {'Ratio':>7} "
        f"{'Temps':>8} {'Qualité':44} Statut"
    )
    print(header)
    print("-" * len(header))
    for candidate in candidates:
        if candidate.error:
            status = "ERREUR"
            quality = candidate.error
        else:
            status = "OK" if candidate.passed else "REJETÉ"
            quality = _metrics_text(candidate)
        ratio = (
            f"{candidate.size / original_size * 100:.1f}%"
            if original_size
            else "—"
        )
        mode = "sans perte" if candidate.mode == "lossless" else "avec perte"
        print(
            f"{candidate.display[:32]:32} {mode:10} "
            f"{_format_size(candidate.size):>10} {ratio:>7} "
            f"{candidate.elapsed:7.2f}s {quality[:44]:44} {status}"
        )


def _print_methods() -> None:
    status = available_media_codecs()
    print("Codecs génériques sans perte :")
    for name in status["generic"]:
        print(f"  - {name}")
    print("\nCodecs image :")
    for name, available in status["image"].items():
        print(f"  - {name:10} {'disponible' if available else 'indisponible'}")
    print("\nCodecs audio :")
    for name, available in status["audio"].items():
        print(f"  - {name:10} {'disponible' if available else 'indisponible'}")
    print("\nCodecs vidéo :")
    for name, available in status["video"].items():
        print(f"  - {name:10} {'disponible' if available else 'indisponible'}")


def _command_compress(args: argparse.Namespace) -> int:
    path = Path(args.file)
    try:
        data = path.read_bytes()
    except OSError as error:
        print(f"Erreur de lecture : {error}", file=sys.stderr)
        return 2

    options = CompressionOptions(mode=args.mode)
    if args.codec:
        options.preferred_codec = args.codec
    if args.no_generic:
        options.include_generic = False
    if args.quality:
        try:
            level = int(args.quality)
        except ValueError:
            print("Erreur : --quality doit être un entier entre 0 et 100.", file=sys.stderr)
            return 2
        if not 0 <= level <= 100:
            print("Erreur : --quality doit être un entier entre 0 et 100.", file=sys.stderr)
            return 2
        options.image_quality_levels = (level,)
        options.jxl_quality_levels = (level,)

    try:
        result = analyze_file(data, path.name, options)
    except Exception as error:
        print(f"Erreur de compression : {error}", file=sys.stderr)
        return 1

    print(f"Fichier : {path.name} ({_format_size(len(data))})")
    print(f"Type détecté : {result.media_info.get('media_type')}")
    print()
    _print_candidates(result.candidates, len(data))
    print()
    if result.selected is None:
        print("Aucun candidat sélectionné.", file=sys.stderr)
        return 1
    selected = result.selected
    ratio = f"{selected.size / len(data) * 100:.1f}%" if data else "—"
    print(
        f"Sélection : {result.metadata['codec']} — "
        f"{_format_size(selected.size)} ({ratio})"
    )
    if result.warnings:
        for warning in result.warnings:
            print(f"  ! {warning}")

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    native_name = selected.output_filename
    if selected.mode == "lossless":
        codec = get_codec(selected.codec_id)
        if codec is not None:
            native_name = f"{native_name}{codec.extension}"
    native_path = output_dir / native_name
    native_path.write_bytes(selected.payload)
    container_path = output_dir / f"{path.name}.bin"
    container_path.write_bytes(result.container)
    print(f"\nFichier compressé : {native_path}")
    print(f"Conteneur .bin    : {container_path}")
    if args.json:
        print(json.dumps(result.metadata, indent=2, ensure_ascii=False))
    return 0


def _command_restore(args: argparse.Namespace) -> int:
    path = Path(args.file)
    try:
        container = path.read_bytes()
        restored, filename = decompress_file(container)
    except Exception as error:
        print(f"Erreur de restauration : {error}", file=sys.stderr)
        return 1
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / Path(filename).name
    destination.write_bytes(restored)
    print(f"Fichier restauré : {destination} ({_format_size(len(restored))})")
    return 0


def _command_inspect(args: argparse.Namespace) -> int:
    try:
        data = Path(args.file).read_bytes()
        version, metadata, payload = parse_container(data)
    except Exception as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1
    metadata = dict(metadata)
    metadata["compressed_size"] = len(data)
    print(f"Version du conteneur : {version}")
    print(f"Taille du payload    : {_format_size(len(payload))}")
    print(json.dumps(metadata, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m compressor",
        description="Moteur de compression multi-codecs (sans perte et avec perte).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    methods = subparsers.add_parser("methods", help="Lister les codecs disponibles.")
    methods.set_defaults(func=lambda _args: (_print_methods(), 0)[1])

    compress = subparsers.add_parser("compress", help="Compresser un fichier.")
    compress.add_argument("file", help="Fichier à compresser.")
    compress.add_argument(
        "--mode",
        choices=("auto", "lossless", "lossy"),
        default="auto",
        help="Mode de compression (auto par défaut).",
    )
    compress.add_argument(
        "--codec",
        help="Codec préféré (ex. avif, opus, vp9, xz).",
    )
    compress.add_argument(
        "--quality",
        help="Niveau de qualité image/JPEG XL (remplace les niveaux automatiques).",
    )
    compress.add_argument(
        "--no-generic",
        action="store_true",
        help="Ne pas essayer les codecs génériques sans perte.",
    )
    compress.add_argument(
        "--output",
        default=".",
        help="Répertoire de sortie (défaut : répertoire courant).",
    )
    compress.add_argument(
        "--json",
        action="store_true",
        help="Afficher les métadonnées JSON complètes.",
    )
    compress.set_defaults(func=_command_compress)

    restore = subparsers.add_parser("restore", help="Restaurer un conteneur .bin.")
    restore.add_argument("file", help="Fichier .bin.")
    restore.add_argument(
        "--output",
        default=".",
        help="Répertoire de sortie (défaut : répertoire courant).",
    )
    restore.set_defaults(func=_command_restore)

    inspect = subparsers.add_parser("inspect", help="Inspecter un conteneur .bin.")
    inspect.add_argument("file", help="Fichier .bin.")
    inspect.set_defaults(func=_command_inspect)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
