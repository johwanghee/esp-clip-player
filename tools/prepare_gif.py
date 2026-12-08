#!/usr/bin/env python3
"""
Convert MP4/video or large GIF files into lightweight GIFs optimized for
ESP32-C3 SuperMini + ST7735 128x160 SPI LCD.

Supports:
  - ffmpeg (2-pass palettegen/paletteuse): best quality for MP4, MOV, WebM, and GIF
  - Pillow (PIL) fallback: works directly on GIF/WebP inputs without ffmpeg

Examples:
  python3 tools/prepare_gif.py input.mp4 output.gif
  python3 tools/prepare_gif.py big.gif animation.gif --fps 12 --colors 64
  python3 tools/prepare_gif.py clip.mp4 animation.gif --start 2.5 --duration 6 --fit contain
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Optimize MP4/video or GIF for ESP32-C3 ST7735 LCD playback."
    )
    parser.add_argument("input", type=Path, help="Input video (.mp4/.mov/.webm) or .gif file")
    parser.add_argument(
        "output",
        type=Path,
        nargs="?",
        default=None,
        help="Output .gif path (default: <input_stem>_128x160.gif)",
    )
    parser.add_argument("--width", type=int, default=128, help="Target LCD width (default: 128)")
    parser.add_argument("--height", type=int, default=160, help="Target LCD height (default: 160)")
    parser.add_argument(
        "--fps", type=float, default=12.0, help="Target frames per second (recommended: 12-15, default: 12)"
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="Playback speed multiplier (e.g. 2.0 or 3.0 for faster playback, default: 1.0)",
    )
    parser.add_argument(
        "--colors",
        type=int,
        default=96,
        help="Max palette colors 2-256 (lower = smaller file, default: 96)",
    )
    parser.add_argument(
        "--fit",
        choices=["cover", "contain"],
        default="cover",
        help="'cover' center-crops to fill LCD (default); 'contain' letterboxes with black bars",
    )
    parser.add_argument(
        "--start",
        type=float,
        default=None,
        help="Optional start time in seconds (ffmpeg only, e.g. 1.5)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Optional clip duration in seconds (ffmpeg only, e.g. 5.0)",
    )
    parser.add_argument(
        "--dither",
        choices=["bayer", "floyd_steinberg", "none"],
        default="bayer",
        help="Dithering algorithm for ffmpeg paletteuse (default: bayer)",
    )
    parser.add_argument(
        "--backend",
        choices=["auto", "ffmpeg", "pillow"],
        default="auto",
        help="Conversion backend (default: auto)",
    )
    parser.add_argument(
        "--max-kb",
        type=int,
        default=2000,
        help="Warn if output GIF exceeds this size in KB (default: 2000)",
    )
    return parser.parse_args()


def convert_with_ffmpeg(args: argparse.Namespace, output_path: Path) -> None:
    w, h = args.width, args.height
    if args.fit == "cover":
        scale_filter = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={w}:{h}"
        )
    else:
        scale_filter = (
            f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black"
        )

    speed_filter = f"setpts=PTS/{args.speed:g}," if args.speed != 1.0 else ""
    base_vf = f"{speed_filter}fps={args.fps:g},{scale_filter}"

    if args.dither == "bayer":
        dither_opt = "dither=bayer:bayer_scale=3"
    elif args.dither == "floyd_steinberg":
        dither_opt = "dither=floyd_steinberg"
    else:
        dither_opt = "dither=none"

    common_in = []
    if args.start is not None:
        common_in += ["-ss", str(args.start)]
    if args.duration is not None:
        common_in += ["-t", str(args.duration)]

    with tempfile.TemporaryDirectory() as tmpdir:
        palette_path = Path(tmpdir) / "palette.png"

        # Pass 1: generate optimal global/diff palette
        cmd_pal = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            *common_in,
            "-i",
            str(args.input),
            "-vf",
            f"{base_vf},palettegen=max_colors={args.colors}:stats_mode=diff",
            str(palette_path),
        ]
        subprocess.run(cmd_pal, check=True)

        # Pass 2: render optimized GIF using generated palette
        cmd_gif = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            *common_in,
            "-i",
            str(args.input),
            "-i",
            str(palette_path),
            "-lavfi",
            f"{base_vf} [x]; [x][1:v] paletteuse={dither_opt}:diff_mode=rectangle",
            "-loop",
            "0",
            str(output_path),
        ]
        subprocess.run(cmd_gif, check=True)


def fit_image_pillow(img, width: int, height: int, fit: str):
    from PIL import Image, ImageOps

    rgb = img.convert("RGB")
    if fit == "cover":
        return ImageOps.fit(rgb, (width, height), method=Image.Resampling.LANCZOS)
    resized = ImageOps.contain(rgb, (width, height), method=Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (width, height), (0, 0, 0))
    offset = ((width - resized.width) // 2, (height - resized.height) // 2)
    canvas.paste(resized, offset)
    return canvas


def convert_with_pillow(args: argparse.Namespace, output_path: Path) -> None:
    try:
        from PIL import Image, ImageSequence
    except ImportError:
        sys.exit("Error: Pillow is not installed. Run: pip install pillow")

    target_frame_ms = max(20, int(round(1000.0 / args.fps)))
    frames = []

    with Image.open(args.input) as im:
        accum_ms = 0.0
        next_sample_ms = 0.0
        for raw_frame in ImageSequence.Iterator(im):
            frame_dur = float(raw_frame.info.get("duration", 100))
            if frame_dur <= 0:
                frame_dur = 100.0
            frame_dur /= args.speed

            if accum_ms >= next_sample_ms or not frames:
                fitted = fit_image_pillow(raw_frame, args.width, args.height, args.fit)
                quantized = fitted.quantize(
                    colors=args.colors,
                    method=Image.Quantize.MEDIANCUT,
                    dither=Image.Dither.FLOYDSTEINBERG if args.dither != "none" else Image.Dither.NONE,
                )
                frames.append(quantized)
                while next_sample_ms <= accum_ms:
                    next_sample_ms += target_frame_ms

            accum_ms += frame_dur

    if not frames:
        sys.exit("Error: No frames could be decoded from input image.")

    frames[0].save(
        output_path,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=target_frame_ms,
        loop=0,
        optimize=True,
    )


def main() -> None:
    args = parse_args()

    if not args.input.exists():
        sys.exit(f"Error: Input file not found: {args.input}")
    if not (2 <= args.colors <= 256):
        sys.exit("Error: --colors must be between 2 and 256")
    if args.fps <= 0:
        sys.exit("Error: --fps must be greater than 0")
    if args.speed <= 0:
        sys.exit("Error: --speed must be greater than 0")

    output_path = args.output
    if output_path is None:
        output_path = args.input.with_name(f"{args.input.stem}_{args.width}x{args.height}.gif")

    has_ffmpeg = shutil.which("ffmpeg") is not None
    ext = args.input.suffix.lower()
    is_video = ext not in {".gif", ".webp", ".png", ".apng"}

    backend = args.backend
    if backend == "auto":
        if has_ffmpeg:
            backend = "ffmpeg"
        elif not is_video:
            backend = "pillow"
        else:
            sys.exit(
                "Error: ffmpeg is required to convert video files (e.g. MP4).\n"
                "Install ffmpeg (macOS: brew install ffmpeg) and try again."
            )
    elif backend == "ffmpeg" and not has_ffmpeg:
        sys.exit("Error: ffmpeg not found in PATH.")
    elif backend == "pillow" and is_video:
        sys.exit("Error: Pillow backend only supports GIF/image inputs; use ffmpeg for video files.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    print(
        f"[prepare_gif] {args.input.name} -> {output_path.name} "
        f"({args.width}x{args.height}, {args.fps:g}fps, {args.speed:g}x, {args.colors} colors, fit={args.fit}, backend={backend})"
    )

    if backend == "ffmpeg":
        convert_with_ffmpeg(args, output_path)
    else:
        convert_with_pillow(args, output_path)

    in_kb = args.input.stat().st_size / 1024.0
    out_kb = output_path.stat().st_size / 1024.0
    ratio = (out_kb / in_kb * 100.0) if in_kb > 0 else 0.0

    print(f"[prepare_gif] Done! Input: {in_kb:.1f} KB -> Output: {out_kb:.1f} KB ({ratio:.1f}%)")
    if out_kb > args.max_kb:
        print(
            f"[prepare_gif] WARNING: Output ({out_kb:.1f} KB) exceeds {args.max_kb} KB. "
            f"Try lowering --fps (e.g. 10), --colors (e.g. 48), or trimming --duration."
        )


if __name__ == "__main__":
    main()
