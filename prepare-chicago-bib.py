"""Normalize a Zotero BibLaTeX export for Chicago author-date output.

Zotero often stores webpage addresses in `howpublished`. Pandoc maps that
field to publisher, so Chicago prints `Https://...` and drops the access
date. This script moves those addresses into `url`.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

HOWPUBLISHED_RE = re.compile(
    r"^(\s*)howpublished\s*=\s*\{((?:https?://)[^}]*)\}\s*,?\s*$",
    re.IGNORECASE,
)
URL_FIELD_RE = re.compile(r"^\s*url\s*=", re.IGNORECASE)
ENTRY_START_RE = re.compile(r"^@\w+\{")


def unescape_url(url: str) -> str:
    return url.replace(r"\_", "_").replace(r"\&", "&").strip()


def normalize_bib(text: str) -> str:
    lines = text.splitlines(keepends=True)
    entries: list[list[str]] = []
    current: list[str] = []

    for line in lines:
        if ENTRY_START_RE.match(line) and current:
            entries.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        entries.append(current)

    normalized: list[str] = []
    for entry in entries:
        has_url = any(URL_FIELD_RE.match(line) for line in entry)
        rewritten: list[str] = []
        for line in entry:
            match = HOWPUBLISHED_RE.match(line.rstrip("\r\n"))
            if not match:
                rewritten.append(line)
                continue
            if has_url:
                continue
            newline = "\n" if line.endswith("\n") else ""
            rewritten.append(f"{match.group(1)}url = {{{unescape_url(match.group(2))}}},{newline}")
            has_url = True
        normalized.extend(rewritten)

    return "".join(normalized)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, nargs="?")
    args = parser.parse_args()

    destination = args.destination or args.source
    destination.write_text(
        normalize_bib(args.source.read_text(encoding="utf-8")),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
