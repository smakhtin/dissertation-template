#!/usr/bin/env python3
"""Compress a PDF with Ghostscript at print-quality defaults.

Color spaces and page geometry stay unchanged. Defaults are 300 DPI and
JPEG QFactor 0.15. The target size is checked after compression.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_TARGET_MB = 100.0
DEFAULT_QFACTOR = 0.15
DEFAULT_DPI = 300


def find_ghostscript() -> str:
    for name in ("gswin64c", "gswin32c", "gs"):
        found = shutil.which(name)
        if found:
            return found
    fallback = Path.home() / "scoop" / "apps" / "ghostscript" / "current" / "bin" / "gswin64c.exe"
    if fallback.exists():
        return str(fallback)
    raise FileNotFoundError(
        "Ghostscript was not found. Install it with: scoop install ghostscript"
    )


def format_size(num_bytes: int) -> str:
    mib = num_bytes / (1024 * 1024)
    mb = num_bytes / 1_000_000
    return f"{mib:.2f} MiB ({mb:.2f} MB, {num_bytes} bytes)"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compress a PDF at 300 DPI and JPEG QFactor 0.15 by default."
    )
    parser.add_argument("input", type=Path, help="Source PDF")
    parser.add_argument(
        "output",
        type=Path,
        nargs="?",
        help="Output PDF (default: <input>-<target>mb.pdf)",
    )
    parser.add_argument(
        "--target-mb",
        type=float,
        default=DEFAULT_TARGET_MB,
        help="Target size in MiB, using 1 MiB = 1024 KiB (default: 100)",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=DEFAULT_DPI,
        help="Color/gray image resolution (default: 300)",
    )
    parser.add_argument(
        "--qfactor",
        type=float,
        default=DEFAULT_QFACTOR,
        help="JPEG QFactor, lower is higher quality (default: 0.15)",
    )
    return parser.parse_args()


def distiller_params(qfactor: float) -> str:
    q = f"{qfactor:.3f}"
    image_dict = (
        f"<< /QFactor {q} /Blend 1 /HSamples [1 1 1 1] /VSamples [1 1 1 1] >>"
    )
    return (
        f"<< /ColorACSImageDict {image_dict} "
        f"/GrayACSImageDict {image_dict} "
        f"/ColorImageDict {image_dict} "
        f"/GrayImageDict {image_dict} >> setdistillerparams"
    )


def compress_pdf(
    gs: str,
    source: Path,
    dest: Path,
    qfactor: float,
    dpi: int,
) -> int:
    cmd = [
        gs,
        "-dSAFER",
        "-dBATCH",
        "-dNOPAUSE",
        "-dNOCACHE",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.6",
        "-sColorConversionStrategy=LeaveColorUnchanged",
        "-dAutoRotatePages=/None",
        "-dEmbedAllFonts=true",
        "-dSubsetFonts=true",
        "-dCompressFonts=true",
        "-dDetectDuplicateImages=true",
        "-dPassThroughJPEGImages=false",
        "-dAutoFilterColorImages=false",
        "-dAutoFilterGrayImages=false",
        "-dColorImageFilter=/DCTEncode",
        "-dGrayImageFilter=/DCTEncode",
        "-dMonoImageFilter=/CCITTFaxEncode",
        "-dColorImageDownsampleType=/Bicubic",
        "-dGrayImageDownsampleType=/Bicubic",
        "-dMonoImageDownsampleType=/Subsample",
        "-dDownsampleColorImages=true",
        "-dDownsampleGrayImages=true",
        "-dDownsampleMonoImages=true",
        f"-dColorImageResolution={dpi}",
        f"-dGrayImageResolution={dpi}",
        "-dMonoImageResolution=1200",
        "-dColorImageDownsampleThreshold=1.0",
        "-dGrayImageDownsampleThreshold=1.0",
        "-dMonoImageDownsampleThreshold=1.0",
        f"-sOutputFile={dest}",
        "-c",
        distiller_params(qfactor),
        "-f",
        str(source),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0 or not dest.exists():
        detail = (result.stderr or result.stdout or "unknown Ghostscript error").strip()
        raise RuntimeError(f"Ghostscript failed:\n{detail}")
    return dest.stat().st_size


def default_output_path(source: Path, target_mb: float) -> Path:
    label = str(int(target_mb)) if float(target_mb).is_integer() else str(target_mb).replace(".", "p")
    return source.with_name(f"{source.stem}-{label}mb.pdf")


def main() -> int:
    args = parse_args()
    source = args.input.expanduser().resolve()
    if not source.exists():
        print(f"Input PDF not found:\n  {source}", file=sys.stderr)
        return 1
    if args.target_mb <= 0:
        print("--target-mb must be greater than 0.", file=sys.stderr)
        return 1
    if args.dpi <= 0:
        print("--dpi must be greater than 0.", file=sys.stderr)
        return 1
    if args.qfactor <= 0:
        print("--qfactor must be greater than 0.", file=sys.stderr)
        return 1

    output = (
        args.output.expanduser().resolve()
        if args.output
        else default_output_path(source, args.target_mb)
    )
    target_bytes = int(args.target_mb * 1024 * 1024)
    source_size = source.stat().st_size

    print(f"Input:  {source}")
    print(f"        {format_size(source_size)}")
    print(f"Target: {format_size(target_bytes)}")
    print(f"DPI:    {args.dpi}")
    print(f"QFactor: {args.qfactor:.3f}")
    print(f"Output: {output}")
    print()

    try:
        gs = find_ghostscript()
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    output.parent.mkdir(parents=True, exist_ok=True)
    print(f"Compressing at {args.dpi} dpi, QFactor {args.qfactor:.3f} ...", flush=True)
    try:
        compress_pdf(gs, source, output, args.qfactor, args.dpi)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    output_size = output.stat().st_size
    print()
    print("Done:")
    print(f"  {output}")
    print(f"  {format_size(output_size)}")
    print(f"  QFactor {args.qfactor:.3f}, {args.dpi} dpi")

    if output_size > target_bytes:
        print()
        print(
            f"Warning: output is larger than the {args.target_mb:g} MiB target.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
