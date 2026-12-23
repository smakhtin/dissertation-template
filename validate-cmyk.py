#!/usr/bin/env python3
"""Validate a print PDF produced by to-cmyk.bat.

Checks PDF/X-4, PSO Coated v3, 246 mm page height, embedded fonts,
absence of RGB, K-only text (CMYK 0,0,0,K), minimum type size,
minimum line weight, and 300 DPI images.
"""

from __future__ import annotations

import argparse
import math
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
MIN_FONT_PT = 6.0
MIN_STROKE_PT = 0.25
MIN_IMAGE_DPI = 300
SIZE_TOLERANCE_PT = 0.01
IDENT_MATRIX = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
TOKEN_RE = re.compile(
    rb"/[A-Za-z0-9._]+|"
    rb"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?|"
    rb"\((?:\\.|[^\\)])*\)|"
    rb"\[(?:\\.|[^\]])*\]|"
    rb"[A-Za-z*]+|"
    rb"."
)
SIZE_TOKEN_RE = re.compile(
    rb"/[A-Za-z0-9._+-]+|"
    rb"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?|"
    rb"\((?:\\.|[^\\)])*\)|"
    rb"<(?:[0-9A-Fa-f\s]*)>|"
    rb"\[(?:\\.|[^\]])*\]|"
    rb"[A-Za-z*'\"]+|"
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


def mat_mul(m1: tuple[float, ...], m2: tuple[float, ...]) -> tuple[float, ...]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def vec_len(x: float, y: float) -> float:
    return math.hypot(x, y)


def min_scale(ctm: tuple[float, ...]) -> float:
    a, b, c, d, _, _ = ctm
    trace = a * a + b * b + c * c + d * d
    det = a * d - b * c
    disc = max(0.0, trace * trace - 4.0 * det * det)
    smaller = 0.5 * (trace - math.sqrt(disc))
    return math.sqrt(max(0.0, smaller))


def dict_get(blob: bytes, key: bytes) -> bytes | None:
    match = re.search(
        rb"/"
        + key
        + rb"\s*(\[[^\]]*\]|<<.*?>>|\d+\s+0\s+R|/[A-Za-z0-9._]+|\([^)]*\)|[-+]?\d*\.?\d+)",
        blob,
        re.S,
    )
    return match.group(1) if match else None


def parse_ref_list(blob: bytes) -> list[int]:
    return [int(num) for num in re.findall(rb"(\d+)\s+0\s+R", blob)]


class PdfFile:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = path.read_bytes()
        self.offsets: dict[int, int] = {}
        self.compressed: dict[int, tuple[int, int]] = {}
        self.trailer = b""
        self._read_xref()

    def _read_xref(self) -> None:
        start = self.data.rfind(b"startxref")
        if start < 0:
            raise RuntimeError("startxref not found")
        pos = int(self.data[start + 9 :].split()[0])
        seen: set[int] = set()
        while pos and pos not in seen:
            seen.add(pos)
            if self.data[pos : pos + 4] == b"xref":
                pos = self._read_table_xref(pos)
            else:
                pos = self._read_stream_xref(pos)

    def _read_table_xref(self, pos: int) -> int:
        cursor = pos + 4
        while True:
            while cursor < len(self.data) and self.data[cursor] in b" \t\r\n":
                cursor += 1
            if self.data[cursor : cursor + 7] == b"trailer":
                break
            header = self.data[cursor : cursor + 32].splitlines()[0]
            start_obj, count = [int(part) for part in header.split()[:2]]
            cursor = self.data.find(b"\n", cursor) + 1
            for index in range(count):
                line = self.data[cursor : cursor + 20]
                cursor += 20
                if line[17:18] == b"n":
                    self.offsets[start_obj + index] = int(line[:10])
        trailer_start = self.data.find(b"<<", cursor)
        trailer_end = self.data.find(b">>", trailer_start)
        trailer = self.data[trailer_start : trailer_end + 2]
        self.trailer = trailer
        prev = re.search(rb"/Prev\s+(\d+)", trailer)
        return int(prev.group(1)) if prev else 0

    def _read_stream_xref(self, pos: int) -> int:
        raw = self.obj_at(pos)
        decoded = self._decode_stream_bytes(raw)
        if decoded is None:
            raise RuntimeError(f"Could not decode xref stream at {pos}")
        widths = [
            int(part)
            for part in re.search(rb"/W\s*\[\s*(\d+)\s+(\d+)\s+(\d+)\s*\]", raw).groups()
        ]
        index_blob = re.search(rb"/Index\s*\[(.*?)\]", raw, re.S)
        if index_blob:
            index_nums = [int(part) for part in re.findall(rb"\d+", index_blob.group(1))]
            pairs = list(zip(index_nums[0::2], index_nums[1::2]))
        else:
            size = int(re.search(rb"/Size\s+(\d+)", raw).group(1))
            pairs = [(0, size)]
        cursor = 0
        entry_len = sum(widths)
        for start_obj, count in pairs:
            for index in range(count):
                entry = decoded[cursor : cursor + entry_len]
                cursor += entry_len
                fields = []
                offset = 0
                for width in widths:
                    fields.append(int.from_bytes(entry[offset : offset + width], "big") if width else 0)
                    offset += width
                kind = fields[0] if widths[0] else 1
                obj_num = start_obj + index
                if kind == 1 and obj_num not in self.offsets and obj_num not in self.compressed:
                    self.offsets[obj_num] = fields[1]
                elif kind == 2 and obj_num not in self.offsets and obj_num not in self.compressed:
                    self.compressed[obj_num] = (fields[1], fields[2])
        if not self.trailer:
            self.trailer = raw.split(b"stream")[0]
        prev = re.search(rb"/Prev\s+(\d+)", raw)
        return int(prev.group(1)) if prev else 0

    def obj_at(self, pos: int) -> bytes:
        header_end = self.data.find(b"stream", pos)
        next_endobj = self.data.find(b"endobj", pos)
        if header_end != -1 and (next_endobj == -1 or header_end < next_endobj):
            header = self.data[pos:header_end]
            length = self._stream_length(header)
            data_start = header_end + 6
            if self.data[data_start : data_start + 2] == b"\r\n":
                data_start += 2
            elif self.data[data_start : data_start + 1] in (b"\n", b"\r"):
                data_start += 1
            if length is None:
                end = self.data.find(b"endobj", data_start)
            else:
                end = self.data.find(b"endobj", data_start + length)
            return self.data[pos:end]
        return self.data[pos:next_endobj]

    def _stream_length(self, header: bytes) -> int | None:
        indirect = re.search(rb"/Length\s+(\d+)\s+0\s+R", header)
        if indirect:
            length_raw = self.obj(int(indirect.group(1)))
            match = re.search(rb"(\d+)", length_raw.split(b"obj")[-1])
            return int(match.group(1)) if match else None
        direct = re.search(rb"/Length\s+(\d+)", header)
        return int(direct.group(1)) if direct else None

    def _decode_stream_bytes(self, raw: bytes) -> bytes | None:
        match = re.search(rb"stream\r?\n", raw)
        if not match:
            return None
        start = match.end()
        header = raw.split(b"stream")[0]
        length = self._stream_length(header)
        if length is None:
            end = raw.find(b"endstream", start)
            payload = raw[start:end]
            if payload.endswith(b"\r\n"):
                payload = payload[:-2]
            elif payload.endswith((b"\n", b"\r")):
                payload = payload[:-1]
        else:
            payload = raw[start : start + length]
        if b"/FlateDecode" in header:
            payload = zlib.decompress(payload)
        predictor = re.search(rb"/Predictor\s+(\d+)", header)
        if predictor and int(predictor.group(1)) >= 10:
            columns = int(re.search(rb"/Columns\s+(\d+)", header).group(1))
            payload = self._png_unpredict(payload, columns)
        return payload

    def _png_unpredict(self, data: bytes, columns: int) -> bytes:
        rows = []
        prev = bytearray(columns)
        index = 0
        while index < len(data):
            filt = data[index]
            index += 1
            row = bytearray(data[index : index + columns])
            index += columns
            if filt == 1:
                for col in range(columns):
                    left = row[col - 1] if col else 0
                    row[col] = (row[col] + left) & 255
            elif filt == 2:
                for col in range(columns):
                    row[col] = (row[col] + prev[col]) & 255
            elif filt == 3:
                for col in range(columns):
                    left = row[col - 1] if col else 0
                    row[col] = (row[col] + ((left + prev[col]) // 2)) & 255
            elif filt == 4:
                for col in range(columns):
                    left = row[col - 1] if col else 0
                    up = prev[col]
                    up_left = prev[col - 1] if col else 0
                    estimate = left + up - up_left
                    dist_left = abs(estimate - left)
                    dist_up = abs(estimate - up)
                    dist_up_left = abs(estimate - up_left)
                    if dist_left <= dist_up and dist_left <= dist_up_left:
                        predictor = left
                    elif dist_up <= dist_up_left:
                        predictor = up
                    else:
                        predictor = up_left
                    row[col] = (row[col] + predictor) & 255
            rows.append(bytes(row))
            prev = row
        return b"".join(rows)

    def obj(self, num: int) -> bytes:
        if num in self.compressed:
            return self._compressed_obj(num)
        return self.obj_at(self.offsets[num])

    def _compressed_obj(self, num: int) -> bytes:
        stream_num, index = self.compressed[num]
        raw = self.obj(stream_num)
        decoded = self.stream_of(raw)
        if decoded is None:
            raise RuntimeError(f"Could not decode object stream {stream_num}")
        count = int(re.search(rb"/N\s+(\d+)", raw).group(1))
        first = int(re.search(rb"/First\s+(\d+)", raw).group(1))
        pairs = [int(part) for part in re.findall(rb"\d+", decoded[:first])]
        offsets = pairs[1::2]
        start = first + offsets[index]
        end = first + offsets[index + 1] if index + 1 < count else len(decoded)
        return decoded[start:end]

    def stream_of(self, raw: bytes) -> bytes | None:
        return self._decode_stream_bytes(raw)

    def resolve(self, token: bytes) -> bytes:
        token = token.strip()
        match = re.fullmatch(rb"(\d+)\s+0\s+R", token)
        if match:
            return self.obj(int(match.group(1)))
        return token


def page_objects(pdf: PdfFile) -> list[int]:
    trailer = pdf.trailer or pdf.data[pdf.data.rfind(b"trailer") :]
    root_ref = dict_get(trailer, b"Root")
    if not root_ref:
        raise RuntimeError("Root not found")
    pages: list[int] = []

    def walk(ref: bytes, inherited_resources: bytes | None = None) -> None:
        obj = pdf.resolve(ref)
        kind = dict_get(obj, b"Type")
        resources = dict_get(obj, b"Resources") or inherited_resources
        if kind == b"/Pages":
            kids = dict_get(obj, b"Kids") or b""
            for kid in parse_ref_list(kids):
                walk(f"{kid} 0 R".encode(), resources)
        elif kind == b"/Page":
            match = re.match(rb"(\d+)\s+0\s+R", ref.strip())
            if match:
                pages.append(int(match.group(1)))

    pages_ref = dict_get(pdf.resolve(root_ref), b"Pages")
    if not pages_ref:
        raise RuntimeError("Pages tree not found")
    walk(pages_ref)
    return pages


def page_resources(pdf: PdfFile, page: bytes) -> bytes:
    resources = dict_get(page, b"Resources")
    if resources:
        return pdf.resolve(resources)
    parent = dict_get(page, b"Parent")
    while parent:
        parent_obj = pdf.resolve(parent)
        resources = dict_get(parent_obj, b"Resources")
        if resources:
            return pdf.resolve(resources)
        parent = dict_get(parent_obj, b"Parent")
    return b""


def page_content_bytes(pdf: PdfFile, page: bytes) -> bytes:
    contents = dict_get(page, b"Contents")
    if not contents:
        return b""
    streams: list[bytes] = []
    if contents.startswith(b"["):
        refs = parse_ref_list(contents)
    elif contents.endswith(b"R"):
        refs = parse_ref_list(contents)
    else:
        return b""
    for ref in refs:
        stream = pdf.stream_of(pdf.obj(ref))
        if stream:
            streams.append(stream)
    return b"\n".join(streams)


class SizeScan:
    def __init__(self) -> None:
        self.font_sizes: Counter[float] = Counter()
        self.stroke_widths: Counter[float] = Counter()
        self.small_fonts: list[tuple[int, float]] = []
        self.thin_strokes: list[tuple[int, float]] = []
        self.hairlines: list[int] = []
        self.thin_fills: list[tuple[int, float]] = []


def analyze_size_content(
    pdf: PdfFile,
    content: bytes,
    resources: bytes,
    page_no: int,
    scan: SizeScan,
    inherited_ctm: tuple[float, ...] = IDENT_MATRIX,
    seen_forms: set[int] | None = None,
) -> None:
    if seen_forms is None:
        seen_forms = set()
    tokens = [token for token in SIZE_TOKEN_RE.findall(content) if token.strip()]
    stack: list[float | bytes | tuple] = []
    gstack: list[tuple] = []
    ctm = inherited_ctm
    line_width = 1.0
    font_size = 0.0
    text_matrix = IDENT_MATRIX
    text_line_matrix = IDENT_MATRIX

    def as_float(token: bytes) -> float | None:
        try:
            return float(token)
        except ValueError:
            return None

    for token in tokens:
        number = as_float(token)
        if number is not None or token.startswith((b"/", b"(", b"<", b"[")):
            stack.append(number if number is not None else token)
            continue
        if token == b"q":
            gstack.append((ctm, line_width, font_size, text_matrix, text_line_matrix))
        elif token == b"Q" and gstack:
            ctm, line_width, font_size, text_matrix, text_line_matrix = gstack.pop()
        elif token == b"cm" and len(stack) >= 6:
            nums = [float(stack.pop()) for _ in range(6)][::-1]
            ctm = mat_mul(tuple(nums), ctm)
        elif token == b"w" and stack:
            line_width = float(stack.pop())
        elif token == b"BT":
            text_matrix = IDENT_MATRIX
            text_line_matrix = IDENT_MATRIX
        elif token == b"Tf" and len(stack) >= 2:
            font_size = float(stack.pop())
            stack.pop()
        elif token == b"Tm" and len(stack) >= 6:
            nums = [float(stack.pop()) for _ in range(6)][::-1]
            text_matrix = tuple(nums)
            text_line_matrix = tuple(nums)
        elif token in {b"Td", b"TD"} and len(stack) >= 2:
            ty = float(stack.pop())
            tx = float(stack.pop())
            text_line_matrix = mat_mul((1, 0, 0, 1, tx, ty), text_line_matrix)
            text_matrix = text_line_matrix
        elif token in {b"Tj", b"'", b'"', b"TJ"}:
            if font_size:
                rendered = mat_mul(text_matrix, ctm)
                size = font_size * vec_len(rendered[2], rendered[3])
                rounded = round(size, 2)
                scan.font_sizes[rounded] += 1
                if size + SIZE_TOLERANCE_PT < MIN_FONT_PT:
                    scan.small_fonts.append((page_no, round(size, 3)))
            stack.clear()
        elif token in {b"S", b"s", b"B", b"B*", b"b", b"b*"}:
            width = line_width * min_scale(ctm)
            scan.stroke_widths[round(width, 3)] += 1
            if line_width == 0:
                scan.hairlines.append(page_no)
            elif width + SIZE_TOLERANCE_PT < MIN_STROKE_PT:
                scan.thin_strokes.append((page_no, round(width, 4)))
        elif token == b"re" and len(stack) >= 4:
            height = float(stack.pop())
            width = float(stack.pop())
            stack.pop()
            stack.pop()
            stack.append(("rect", width, height))
        elif token in {b"f", b"f*", b"F"}:
            for item in stack:
                if isinstance(item, tuple) and item and item[0] == "rect":
                    _, rect_w, rect_h = item
                    scale_x = vec_len(ctm[0], ctm[1])
                    scale_y = vec_len(ctm[2], ctm[3])
                    thickness = min(abs(rect_w) * scale_x, abs(rect_h) * scale_y)
                    length = max(abs(rect_w) * scale_x, abs(rect_h) * scale_y)
                    if length >= 8 and 0 < thickness + SIZE_TOLERANCE_PT < MIN_STROKE_PT:
                        scan.thin_fills.append((page_no, round(thickness, 4)))
            stack.clear()
        elif token == b"Do" and stack:
            name = stack.pop()
            if isinstance(name, bytes) and name.startswith(b"/"):
                xobjects = dict_get(resources, b"XObject")
                if xobjects:
                    xobj_dict = pdf.resolve(xobjects) if xobjects.endswith(b"R") else xobjects
                    ref = dict_get(xobj_dict, name[1:])
                    if ref and ref.endswith(b"R"):
                        form_num = int(ref.split()[0])
                        form = pdf.obj(form_num)
                        if b"/Subtype /Form" in form or b"/Subtype/Form" in form:
                            if form_num not in seen_forms:
                                seen_forms.add(form_num)
                                form_stream = pdf.stream_of(form)
                                form_res = dict_get(form, b"Resources")
                                form_res_obj = pdf.resolve(form_res) if form_res else resources
                                matrix_blob = dict_get(form, b"Matrix")
                                form_ctm = ctm
                                if matrix_blob and matrix_blob.startswith(b"["):
                                    nums = [
                                        float(part)
                                        for part in re.findall(rb"[-+]?\d*\.?\d+", matrix_blob)
                                    ]
                                    if len(nums) == 6:
                                        form_ctm = mat_mul(tuple(nums), ctm)
                                if form_stream:
                                    analyze_size_content(
                                        pdf,
                                        form_stream,
                                        form_res_obj,
                                        page_no,
                                        scan,
                                        form_ctm,
                                        seen_forms,
                                    )
        elif token[:1].isalpha() and token not in {b"m", b"l", b"c", b"v", b"y", b"h", b"re"}:
            stack.clear()


def parse_pdfimages_list(text: str) -> list[tuple[int, str, int, int]]:
    images: list[tuple[int, str, int, int]] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 14 or not parts[0].isdigit():
            continue
        try:
            page = int(parts[0])
            kind = parts[2]
            x_ppi = int(parts[-4])
            y_ppi = int(parts[-3])
        except ValueError:
            continue
        images.append((page, kind, x_ppi, y_ppi))
    return images


def check_image_dpi(pdfimages: str, pdf_path: Path, report: Report) -> None:
    result = run([pdfimages, "-list", str(pdf_path)])
    if result.returncode != 0:
        report.fail(
            f"pdfimages failed: {result.stderr.strip() or result.stdout.strip()}"
        )
        return

    images = parse_pdfimages_list(result.stdout)
    if not images:
        report.warn("No images found while checking 300 DPI")
        return

    low: list[tuple[int, str, int]] = []
    lowest = None
    for page, kind, x_ppi, y_ppi in images:
        dpi = min(x_ppi, y_ppi)
        lowest = dpi if lowest is None else min(lowest, dpi)
        if dpi < MIN_IMAGE_DPI:
            low.append((page, kind, dpi))

    if low:
        pages_hit = sorted({page for page, _kind, _dpi in low})
        preview = ", ".join(str(page) for page in pages_hit[:12])
        extra = "" if len(pages_hit) <= 12 else ", ..."
        report.fail(
            f"Image resolution {lowest} DPI is below {MIN_IMAGE_DPI} DPI "
            f"on pages {preview}{extra}"
        )
        return

    report.ok(
        f"Lowest image resolution is {lowest} DPI "
        f"(minimum {MIN_IMAGE_DPI} DPI, {len(images)} images)"
    )


def check_type_and_lines(pdf_path: Path, report: Report) -> None:
    try:
        pdf = PdfFile(pdf_path)
        pages = page_objects(pdf)
    except Exception as exc:
        report.fail(f"Could not inspect font sizes and line weights: {exc}")
        return

    scan = SizeScan()
    for index, page_num in enumerate(pages, start=1):
        page = pdf.obj(page_num)
        analyze_size_content(
            pdf,
            page_content_bytes(pdf, page),
            page_resources(pdf, page),
            index,
            scan,
        )

    if not scan.font_sizes:
        report.warn("No text draws found while checking minimum font size")
    else:
        smallest_font = min(scan.font_sizes)
        if scan.small_fonts:
            pages_hit = sorted({page for page, _size in scan.small_fonts})
            preview = ", ".join(str(page) for page in pages_hit[:12])
            extra = "" if len(pages_hit) <= 12 else ", ..."
            report.fail(
                f"Font size {smallest_font:.2f} pt is below {MIN_FONT_PT:.0f} pt "
                f"on pages {preview}{extra}"
            )
        else:
            report.ok(
                f"Smallest font is {smallest_font:.2f} pt "
                f"(minimum {MIN_FONT_PT:.0f} pt)"
            )

    if scan.hairlines:
        pages_hit = sorted(set(scan.hairlines))
        preview = ", ".join(str(page) for page in pages_hit[:12])
        extra = "" if len(pages_hit) <= 12 else ", ..."
        report.fail(f"Hairline strokes found on pages {preview}{extra}")
    if scan.thin_strokes:
        smallest = min(width for _page, width in scan.thin_strokes)
        pages_hit = sorted({page for page, _width in scan.thin_strokes})
        preview = ", ".join(str(page) for page in pages_hit[:12])
        extra = "" if len(pages_hit) <= 12 else ", ..."
        report.fail(
            f"Line weight {smallest:.3f} pt is below {MIN_STROKE_PT:.2f} pt "
            f"on pages {preview}{extra}"
        )
    if scan.thin_fills:
        smallest = min(width for _page, width in scan.thin_fills)
        pages_hit = sorted({page for page, _width in scan.thin_fills})
        preview = ", ".join(str(page) for page in pages_hit[:12])
        extra = "" if len(pages_hit) <= 12 else ", ..."
        report.fail(
            f"Filled rule {smallest:.3f} pt is below {MIN_STROKE_PT:.2f} pt "
            f"on pages {preview}{extra}"
        )
    if scan.stroke_widths and not scan.hairlines and not scan.thin_strokes and not scan.thin_fills:
        smallest_stroke = min(scan.stroke_widths)
        report.ok(
            f"Smallest line weight is {smallest_stroke:.3f} pt "
            f"(minimum {MIN_STROKE_PT:.2f} pt)"
        )
    elif not scan.stroke_widths and not scan.thin_fills and not scan.hairlines:
        report.warn("No stroked lines found while checking minimum line weight")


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
    pdfimages = find_tool("pdfimages")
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
    if not pdfimages:
        report.fail("pdfimages was not found")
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
    print("Checking font sizes and line weights on all pages")
    check_type_and_lines(pdf_path, report)
    print("Checking image resolution on all pages")
    check_image_dpi(pdfimages, pdf_path, report)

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
