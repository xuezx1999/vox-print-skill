#!/usr/bin/env python3
"""Apply a restrained editorial halftone print treatment to photographs."""
from __future__ import annotations

import argparse
import math
import random
import sys
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageOps

SUPPORTED = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}
RESAMPLING = Image.Resampling


def parse_hex(value: str) -> tuple[int, int, int]:
    value = value.strip().lstrip("#")
    if len(value) != 6:
        raise argparse.ArgumentTypeError("Color must be a 6-digit hex value, e.g. #20201D")
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Invalid hex color") from exc


def auto_dot_pitch(size: tuple[int, int]) -> int:
    """Choose a modest screen pitch relative to the longest image edge."""
    longest = max(size)
    return max(5, min(11, int(round(longest / 320))))


def add_grain(image: Image.Image, amount: float, seed: int = 2026) -> Image.Image:
    """Add subtle, deterministic luminance noise without changing image dimensions."""
    if amount <= 0:
        return image
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, amount, size=(rgb.shape[0], rgb.shape[1], 1))
    out = np.clip(rgb + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def make_dot_layer(
    luminance: Image.Image,
    pitch: int,
    angle: float,
    ink: tuple[int, int, int],
    strength: float = 1.0,
) -> Image.Image:
    """Create an RGBA AM-style circular dot screen from a luminance image.

    Darker source cells receive larger dots. The image is temporarily rotated so
    the sampling grid can be drawn axis-aligned, then the transparent ink layer
    is rotated back to the photograph's original orientation.
    """
    w, h = luminance.size
    rotated = luminance.rotate(
        angle,
        resample=RESAMPLING.BICUBIC,
        expand=False,
        fillcolor=255,
    )

    cols = max(1, math.ceil(w / pitch))
    rows = max(1, math.ceil(h / pitch))
    samples = rotated.resize((cols, rows), resample=RESAMPLING.BOX)
    values = np.asarray(samples, dtype=np.float32)

    # Render a single-channel mask at 2x resolution for smooth circles while
    # avoiding the memory cost of a 4-channel supersampled overlay.
    scale = 2
    mask = Image.new("L", (w * scale, h * scale), 0)
    draw = ImageDraw.Draw(mask)
    max_radius = pitch * 0.475 * scale
    alpha = max(0, min(255, int(round(255 * strength))))

    for row in range(rows):
        cy = (row + 0.5) * pitch * scale
        for col in range(cols):
            darkness = 1.0 - float(values[row, col]) / 255.0
            if darkness <= 0.012:
                continue
            # AM screening: circle area, rather than diameter, follows tone.
            radius = max_radius * math.sqrt(max(0.0, min(1.0, darkness)))
            if radius < 0.45 * scale:
                continue
            cx = (col + 0.5) * pitch * scale
            box = (cx - radius, cy - radius, cx + radius, cy + radius)
            draw.ellipse(box, fill=alpha)

    mask = mask.resize((w, h), resample=RESAMPLING.LANCZOS)
    mask = mask.rotate(
        -angle,
        resample=RESAMPLING.BICUBIC,
        expand=False,
        fillcolor=0,
    )
    overlay = Image.new("RGBA", (w, h), (*ink, 255))
    overlay.putalpha(mask)
    return overlay


def editorial_process(
    source: Image.Image,
    pitch: int,
    angle: float,
    strength: float,
    contrast: float,
    grain: float,
    ink: tuple[int, int, int],
) -> Image.Image:
    rgba = source.convert("RGBA")
    alpha = rgba.getchannel("A")
    rgb = rgba.convert("RGB")

    # A restrained contrast adjustment gives the screen more readable tonal separation.
    base = ImageEnhance.Contrast(rgb).enhance(contrast)
    luminance = ImageOps.grayscale(base)
    dots = make_dot_layer(luminance, pitch, angle, ink, strength)
    result = Image.alpha_composite(base.convert("RGBA"), dots).convert("RGB")
    result = add_grain(result, grain)

    # Keep any original transparency intact.
    if source.mode in ("RGBA", "LA") or "transparency" in source.info:
        result.putalpha(alpha)
    return result


def newsprint_process(
    source: Image.Image,
    pitch: int,
    angle: float,
    contrast: float,
    grain: float,
    ink: tuple[int, int, int],
    paper: tuple[int, int, int],
) -> Image.Image:
    rgb = source.convert("RGB")
    luminance = ImageOps.grayscale(rgb)
    luminance = ImageEnhance.Contrast(luminance).enhance(contrast)

    dots = make_dot_layer(luminance, pitch, angle, ink, 1.0)
    background = Image.new("RGBA", source.size, (*paper, 255))
    result = Image.alpha_composite(background, dots).convert("RGB")
    return add_grain(result, grain)


def make_comparison(before: Image.Image, after: Image.Image, destination: Path) -> None:
    """Save a simple, unlabelled side-by-side comparison without modifying either image."""
    left = before.convert("RGB")
    right = after.convert("RGB")
    if right.size != left.size:
        right = right.resize(left.size, resample=RESAMPLING.LANCZOS)
    w, h = left.size
    gap = max(8, min(24, w // 100))
    canvas = Image.new("RGB", (w * 2 + gap, h), (235, 233, 226))
    canvas.paste(left, (0, 0))
    canvas.paste(right, (w + gap, 0))
    canvas.save(destination, format="JPEG", quality=92, optimize=True)


def process_one(input_path: Path, output_path: Path, args: argparse.Namespace) -> Path:
    with Image.open(input_path) as opened:
        # Retain an embedded profile only when the source profile describes an
        # RGB/grayscale image. A CMYK profile must not be attached to RGB output.
        icc_profile = opened.info.get("icc_profile") if opened.mode in {"RGB", "RGBA", "L", "LA"} else None
        original = ImageOps.exif_transpose(opened).copy()

    pitch = auto_dot_pitch(original.size) if args.dot_size == "auto" else int(args.dot_size)
    if pitch < 2 or pitch > 80:
        raise ValueError("--dot-size must be 'auto' or an integer from 2 to 80")

    if args.preset == "vox-editorial":
        result = editorial_process(
            original, pitch, args.angle, args.strength, args.contrast,
            args.grain, args.ink,
        )
    else:
        result = newsprint_process(
            original, pitch, args.angle, args.contrast,
            args.grain, args.ink, args.paper,
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    save_kwargs = {"format": "PNG", "optimize": True}
    if icc_profile:
        save_kwargs["icc_profile"] = icc_profile
    result.save(output_path, **save_kwargs)

    if args.compare:
        compare_path = output_path.with_name(output_path.stem + "_compare.jpg")
        make_comparison(original, result, compare_path)
        print(f"Comparison: {compare_path}")

    print(f"Saved: {output_path}  [{result.width}x{result.height}, preset={args.preset}, dot_pitch={pitch}px]")
    return output_path


def collect_inputs(path: Path) -> list[Path]:
    if path.is_file():
        if path.suffix.lower() not in SUPPORTED:
            raise ValueError(f"Unsupported image format: {path.suffix}")
        return [path]
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.is_file())
        supported = [p for p in files if p.suffix.lower() in SUPPORTED]
        skipped = [p.name for p in files if p.suffix.lower() not in SUPPORTED]
        for name in skipped:
            print(f"Skipped unsupported file: {name}", file=sys.stderr)
        return supported
    raise FileNotFoundError(f"Input not found: {path}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Add VOX-inspired editorial halftone print texture to photos."
    )
    parser.add_argument("input", type=Path, help="Input image or folder of images")
    parser.add_argument("--preset", choices=("vox-editorial", "newsprint"), default="vox-editorial")
    parser.add_argument("--output", type=Path, help="Output PNG path for a single input image")
    parser.add_argument("--output-dir", type=Path, help="Output directory for folder input")
    parser.add_argument("--dot-size", default="auto", help="Screen-cell pitch in pixels, or 'auto'")
    parser.add_argument("--angle", type=float, default=45.0, help="Halftone screen angle in degrees")
    parser.add_argument("--strength", type=float, default=0.38, help="Dot overlay opacity for vox-editorial (0–1)")
    parser.add_argument("--contrast", type=float, default=None, help="Contrast multiplier")
    parser.add_argument("--grain", type=float, default=None, help="Fine grain intensity; 0 disables")
    parser.add_argument("--ink", type=parse_hex, default="#20201D", help="Ink color, hex")
    parser.add_argument("--paper", type=parse_hex, default="#F1EEE6", help="Paper color, hex (newsprint)")
    parser.add_argument("--compare", action="store_true", help="Also save a side-by-side comparison JPEG")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not 0.0 <= args.strength <= 1.0:
        parser.error("--strength must be between 0 and 1")
    if not 0.0 <= args.angle <= 180.0:
        parser.error("--angle must be between 0 and 180")
    if args.contrast is None:
        args.contrast = 1.10 if args.preset == "vox-editorial" else 1.12
    if args.grain is None:
        args.grain = 1.0 if args.preset == "vox-editorial" else 1.4

    try:
        inputs = collect_inputs(args.input)
        if not inputs:
            print(f"No supported images found in {args.input}", file=sys.stderr)
            return 2

        if len(inputs) > 1 and args.output:
            parser.error("Use --output-dir, not --output, when processing multiple files")

        for source_path in inputs:
            if args.output:
                destination = args.output
            elif args.input.is_dir():
                out_dir = args.output_dir or (args.input / "processed")
                destination = out_dir / f"{source_path.stem}_vox-print.png"
            elif args.output_dir:
                destination = args.output_dir / f"{source_path.stem}_vox-print.png"
            else:
                destination = source_path.with_name(f"{source_path.stem}_vox-print.png")

            process_one(source_path, destination, args)
        return 0
    except Exception as exc:  # surface useful errors to the calling agent
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
