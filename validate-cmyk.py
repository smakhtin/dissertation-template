#!/usr/bin/env python3
"""Validate a print PDF produced by to-cmyk.bat.

Checks PDF/X-4, PSO Coated v3, 246 mm page height, embedded fonts,
absence of RGB, and K-only text (CMYK 0,0,0,K).
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
from collections import Counter
from pathlib import Path

TARGET_HEIGHT_MM = 246.0
HEIGHT_TOLERANCE_MM = 0.2
K_BLACK = (0.0, 0.0, 0.0, 1.0)
COLOR_TOLERANCE = 0.002

STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
TOKEN_RE = re.compile(
    rb"/[A-Za-z0-9._]+|"
    rb"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?|"
    rb"\((?:\\.|[^\\)])*\)|"
    rb"\[(?:\\.|[^\]])*\]|"
    rb"[A-Za-z*]+|"
    rb"."
)


class Report:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.warnings: list[str] = []
        self.passes: list[str] = []

    def ok(self, message: str) -> None:
        self.passes.append(message)
        print(f"PASS  {message}")

    def warn(self, message: str) -> None:
        self.warnings.append(message)
        print(f"WARN  {message}")

    def fail(self, message: str) -> None:
        self.failures.append(message)
        print(f"FAIL  {message}")


def find_tool(name: str, fallback: Path | None = None) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    if fallback and fallback.exists():
        return str(fallback)
    return None


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def pts_to_mm(points: float) -> float:
    return points * 25.4 / 72.0


def parse_pdfinfo(text: str) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        info[key.strip()] = value.strip()
    return info


def parse_page_size(value: str) -> tuple[float, float] | None:
    match = re.search(r"([0-9.]+)\s+x\s+([0-9.]+)\s+pts", value)
    if not match:
        return None
    return float(match.group(1)), float(match.group(2))


def inflate_streams(data: bytes) -> list[bytes]:
    streams: list[bytes] = []
    for match in STREAM_RE.finditer(data):
        raw = match.group(1)
        try:
            streams.append(zlib.decompress(raw))
        except zlib.error:
            streams.append(raw)
    return streams


def is_image_stream(stream: bytes) -> bool:
    if stream.startswith(b"\xff\xd8") or stream.startswith(b"\x89PNG"):
        return True
    if b"BT" in stream or b"Tj" in stream or b"TJ" in stream or b" re" in stream:
        return False
    sample = stream[:2048]
    if not sample:
        return False
    binary = sum(1 for byte in sample if byte < 9 or (13 < byte < 32) or byte > 126)
    return binary / len(sample) > 0.30


def content_streams(data: bytes) -> list[bytes]:
    return [stream for stream in inflate_streams(data) if not is_image_stream(stream)]


def image_colorspaces(data: bytes) -> Counter[str]:
    counts: Counter[str] = Counter()
    blobs = [data, *inflate_streams(data)]
    for blob in blobs:
        for match in re.finditer(rb"/Subtype\s*/Image.{0,400}", blob, re.S):
            block = match.group()
            if b"/DeviceRGB" in block or b"/CalRGB" in block:
                counts["RGB"] += 1
            elif b"/DeviceCMYK" in block:
                counts["CMYK"] += 1
            elif b"/DeviceGray" in block:
                counts["Gray"] += 1
            else:
                counts["Other"] += 1
    return counts


def format_fill(fill: tuple[float, ...]) -> str:
    values = ",".join(f"{component:.3f}" for component in fill)
    if len(fill) == 4:
        return f"CMYK {values}"
    if len(fill) == 3:
        return f"RGB {values}"
    if len(fill) == 1:
        return f"Gray {values}"
    return values


def almost_equal(a: float, b: float) -> bool:
    return abs(a - b) <= COLOR_TOLERANCE


def is_k_black(color: tuple[float, ...]) -> bool:
    return len(color) == 4 and all(almost_equal(c, e) for c, e in zip(color, K_BLACK))


def is_k_only(color: tuple[float, ...]) -> bool:
    if len(color) != 4:
        return False
    c, m, y, k = color
    return (
        almost_equal(c, 0.0)
        and almost_equal(m, 0.0)
        and almost_equal(y, 0.0)
        and k >= -COLOR_TOLERANCE
        and k <= 1.0 + COLOR_TOLERANCE
    )


def is_rich_black(color: tuple[float, ...]) -> bool:
    if len(color) != 4:
        return False
    c, m, y, k = color
    return k >= 0.95 and (c > COLOR_TOLERANCE or m > COLOR_TOLERANCE or y > COLOR_TOLERANCE)


def scan_document(data: bytes, report: Report) -> None:
    blobs = [data, *content_streams(data)]
    joined = b"\n".join(blobs)
    images = image_colorspaces(data)

    if b"/OutputIntents" in data or b"/OutputIntents" in joined:
        report.ok("OutputIntents entry is present")
    else:
        report.fail("OutputIntents entry is missing")

    if b"PDF/X-4" in joined or b"GTS_PDFX" in joined:
        report.ok("PDF/X output intent marker is present")
    else:
        report.fail("PDF/X output intent marker is missing")

    if b"PSO Coated v3" in joined:
        report.ok("PSO Coated v3 output intent is present")
    else:
        report.fail("PSO Coated v3 output intent is missing")

    rgb_hits = joined.count(b"/DeviceRGB") + joined.count(b"/CalRGB")
    rgb_ops = len(re.findall(rb"[-0-9.]+ [-0-9.]+ [-0-9.]+ rg\b", joined))
    rgb_ops += len(re.findall(rb"[-0-9.]+ [-0-9.]+ [-0-9.]+ RG\b", joined))
    if rgb_hits or rgb_ops:
        report.fail(
            f"RGB remains in the file ({rgb_hits} RGB color spaces, {rgb_ops} RGB operators)"
        )
    else:
        report.ok("No DeviceRGB/CalRGB color spaces or RGB paint operators found")

    if b"/DeviceCMYK" in joined or re.search(rb"[-0-9.]+ [-0-9.]+ [-0-9.]+ [-0-9.]+ k\b", joined):
        report.ok("CMYK paint is present")
    else:
        report.fail("No CMYK color space or CMYK paint operators found")

    if images["RGB"]:
        report.fail(f"{images['RGB']} images are still RGB")
    elif images["CMYK"] or images["Gray"]:
        report.ok(
            f"Images are CMYK or gray ({images['CMYK']} CMYK, {images['Gray']} gray)"
        )


def check_fonts(pdffonts: str, pdf_path: Path, report: Report) -> None:
    result = run([pdffonts, str(pdf_path)])
    if result.returncode != 0:
        report.fail(f"pdffonts failed: {result.stderr.strip() or result.stdout.strip()}")
        return

    lines = [line for line in result.stdout.splitlines() if line.strip()]
    font_lines = lines[2:] if len(lines) >= 2 else []
    if not font_lines:
        report.warn("No fonts listed; the file may be image-only")
        return

    unembedded = []
    for line in font_lines:
        parts = line.split()
        if len(parts) < 5:
            continue
        # name type encoding emb sub uni object
        embedded = parts[-5] if parts[-1].isdigit() else parts[3]
        if embedded.lower() != "yes":
            unembedded.append(parts[0])

    if unembedded:
        report.fail("Unembedded fonts: " + ", ".join(unembedded[:8]))
    else:
        report.ok(f"All {len(font_lines)} listed fonts are embedded")


def sample_pages(page_count: int, scan_all: bool) -> list[int]:
    if scan_all:
        return list(range(1, page_count + 1))
    pages = {1, 2, 3, page_count, max(1, page_count // 2)}
    if page_count >= 10:
        pages.add(max(1, page_count // 4))
        pages.add(max(1, (3 * page_count) // 4))
    if page_count >= 19:
        pages.add(19)
    return sorted(p for p in pages if 1 <= p <= page_count)


def extract_page(gs: str, pdf_path: Path, page: int, output: Path) -> None:
    cmd = [
        gs,
        "-dSAFER",
        "-dBATCH",
        "-dNOPAUSE",
        f"-dFirstPage={page}",
        f"-dLastPage={page}",
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.4",
        "-dCompressPages=false",
        "-dShowAnnots=false",
        "-dPreserveAnnots=false",
        f"-sOutputFile={output}",
        str(pdf_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if not output.exists() or output.stat().st_size < 8 or not output.read_bytes().startswith(b"%PDF"):
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "Ghostscript failed")


def page_content(pdf_bytes: bytes) -> bytes:
    streams = content_streams(pdf_bytes)
    return b"\n".join(streams) if streams else pdf_bytes


def analyze_page_text(content: bytes) -> dict[str, object]:
    tokens = [tok for tok in TOKEN_RE.findall(content) if tok.strip()]
    stack: list[bytes] = []
    gstack: list[tuple[tuple[float, ...], tuple[float, ...]]] = []
    fill: tuple[float, ...] = (0.0,)
    stroke: tuple[float, ...] = (0.0,)
    in_text = False
    text_fills: Counter[tuple[float, ...]] = Counter()
    rgb_ops = 0
    gray_text = 0
    rich_black_text = 0
    k_black_text = 0
    k_gray_text = 0
    other_text = 0

    def as_floats(values: list[bytes]) -> tuple[float, ...] | None:
        try:
            return tuple(float(v) for v in values)
        except ValueError:
            return None

    for token in tokens:
        if token == b"q":
            gstack.append((fill, stroke))
            stack.clear()
            continue
        if token == b"Q":
            if gstack:
                fill, stroke = gstack.pop()
            stack.clear()
            continue
        if token == b"BT":
            in_text = True
            stack.clear()
            continue
        if token == b"ET":
            in_text = False
            stack.clear()
            continue
        if token in {b"g", b"G", b"rg", b"RG", b"k", b"K"}:
            needed = {b"g": 1, b"G": 1, b"rg": 3, b"RG": 3, b"k": 4, b"K": 4}[token]
            nums = as_floats(stack[-needed:]) if len(stack) >= needed else None
            if token in {b"rg", b"RG"}:
                rgb_ops += 1
            if nums is not None:
                if token in {b"g", b"rg", b"k"}:
                    fill = nums
                else:
                    stroke = nums
            stack.clear()
            continue
        if token in {b"Tj", b"TJ", b"'", b'"'}:
            if in_text:
                text_fills[fill] += 1
                if len(fill) == 3:
                    other_text += 1
                elif len(fill) == 1:
                    if almost_equal(fill[0], 0.0):
                        gray_text += 1
                    else:
                        other_text += 1
                elif is_k_black(fill):
                    k_black_text += 1
                elif is_k_only(fill):
                    k_gray_text += 1
                elif is_rich_black(fill):
                    rich_black_text += 1
                else:
                    other_text += 1
            stack.clear()
            continue
        if re.fullmatch(rb"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?", token):
            stack.append(token)
            continue
        if token.startswith(b"/") or token.startswith(b"(") or token.startswith(b"["):
            stack.append(token)
            continue
        stack.clear()

    return {
        "rgb_ops": rgb_ops,
        "gray_text": gray_text,
        "rich_black_text": rich_black_text,
        "k_black_text": k_black_text,
        "k_gray_text": k_gray_text,
        "other_text": other_text,
        "text_fills": text_fills,
    }


def check_pages(
    gs: str,
    pdf_path: Path,
    pages: list[int],
    report: Report,
) -> None:
    total_k = 0
    total_k_gray = 0
    total_gray = 0
    total_rich = 0
    total_rgb = 0
    total_other = 0

    with tempfile.TemporaryDirectory(prefix="validate-cmyk-") as tmp:
        tmp_dir = Path(tmp)
        for page in pages:
            out = tmp_dir / f"page-{page}.pdf"
            try:
                extract_page(gs, pdf_path, page, out)
            except RuntimeError as exc:
                report.fail(f"Could not extract page {page}: {exc}")
                continue
            analysis = analyze_page_text(page_content(out.read_bytes()))
            total_k += int(analysis["k_black_text"])
            total_k_gray += int(analysis["k_gray_text"])
            total_gray += int(analysis["gray_text"])
            total_rich += int(analysis["rich_black_text"])
            total_rgb += int(analysis["rgb_ops"])
            total_other += int(analysis["other_text"])

            problems = []
            if analysis["rgb_ops"]:
                problems.append(f"{analysis['rgb_ops']} RGB operators")
            if analysis["gray_text"]:
                problems.append(f"{analysis['gray_text']} gray-black text draws")
            if analysis["rich_black_text"]:
                problems.append(f"{analysis['rich_black_text']} rich-black text draws")
            if analysis["other_text"]:
                other_fills = [
                    format_fill(fill)
                    for fill, _count in analysis["text_fills"].most_common()
                    if not is_k_only(fill)
                ]
                detail = f"{analysis['other_text']} non-K text draws"
                if other_fills:
                    detail += " (" + "; ".join(other_fills) + ")"
                problems.append(detail)
            if problems:
                report.fail(f"Page {page}: " + ", ".join(problems))
            elif analysis["k_black_text"] or analysis["k_gray_text"]:
                parts = []
                if analysis["k_black_text"]:
                    parts.append(f"{analysis['k_black_text']} K-black draws")
                if analysis["k_gray_text"]:
                    parts.append(f"{analysis['k_gray_text']} K-gray draws")
                report.ok(f"Page {page}: text is K-only CMYK ({', '.join(parts)})")
            else:
                report.ok(f"Page {page}: no text draws to check")

    if total_k == 0 and (total_k_gray or total_gray or total_rich or total_rgb or total_other):
        report.fail("No K-only black text was found on the inspected pages")
    elif total_k:
        report.ok(
            f"Inspected pages contain {total_k} K-black text draws"
            + (f" and {total_k_gray} K-gray text draws" if total_k_gray else "")
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate a CMYK print PDF from to-cmyk.bat"
    )
    parser.add_argument("pdf", help="Path to the converted PDF")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Inspect every page instead of a sample",
    )
    args = parser.parse_args()

    pdf_path = Path(args.pdf).expanduser().resolve()
    report = Report()

    print(f"Validating {pdf_path}")
    if not pdf_path.exists():
        report.fail("PDF not found")
        return 1

    pdfinfo = find_tool("pdfinfo")
    pdffonts = find_tool("pdffonts")
    gs = find_tool(
        "gswin64c",
        Path.home() / "scoop" / "apps" / "ghostscript" / "current" / "bin" / "gswin64c.exe",
    )
    if not gs:
        gs = find_tool("gs")

    if not pdfinfo:
        report.fail("pdfinfo was not found")
        return 1
    if not pdffonts:
        report.fail("pdffonts was not found")
        return 1
    if not gs:
        report.fail("Ghostscript was not found")
        return 1

    info_result = run([pdfinfo, str(pdf_path)])
    if info_result.returncode != 0:
        report.fail(f"pdfinfo failed: {info_result.stderr.strip()}")
        return 1
    info = parse_pdfinfo(info_result.stdout)

    subtype = info.get("PDF subtype", "")
    if "PDF/X-4" in subtype or "PDF/X-4" in info_result.stdout:
        report.ok("File is PDF/X-4")
    else:
        report.fail(f"File is not PDF/X-4 ({subtype or 'no subtype'})")

    try:
        page_count = int(info.get("Pages", "0"))
    except ValueError:
        page_count = 0
    if page_count < 1:
        report.fail("Could not read the page count")
        return 1
    report.ok(f"{page_count} pages")

    size = parse_page_size(info.get("Page size", ""))
    if not size:
        report.fail(f"Could not read page size ({info.get('Page size', '')})")
    else:
        width_mm = pts_to_mm(size[0])
        height_mm = pts_to_mm(size[1])
        if abs(height_mm - TARGET_HEIGHT_MM) <= HEIGHT_TOLERANCE_MM:
            report.ok(f"Page height is {height_mm:.2f} mm")
        else:
            report.fail(
                f"Page height is {height_mm:.2f} mm, expected {TARGET_HEIGHT_MM:.0f} mm"
            )
        report.ok(f"Page width is {width_mm:.2f} mm")

    check_fonts(pdffonts, pdf_path, report)
    scan_document(pdf_path.read_bytes(), report)

    pages = sample_pages(page_count, args.all)
    print("Inspecting pages: " + ", ".join(str(p) for p in pages))
    check_pages(gs, pdf_path, pages, report)

    print()
    print(
        f"{len(report.passes)} passed, "
        f"{len(report.warnings)} warnings, "
        f"{len(report.failures)} failed"
    )
    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
