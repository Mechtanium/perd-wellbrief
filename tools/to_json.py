"""Make a report archive for PERD's file manager from a folder of well files.

The result is a JSON list of records, one per file, with the fields ``name`` and ``text`` for .txt, .md and .csv files and the fields ``name`` and ``base64`` for .pdf and .docx files. A ``wellbrief.toml`` in the folder is kept as a record of its own. Other files are left out and listed.

Usage::

    python tools/to_json.py path/to/well-files archive.json
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

TEXT = {".txt", ".md", ".csv"}
BINARY = {".pdf", ".docx"}


def records(folder: Path) -> tuple[list[dict[str, str]], list[str]]:
    """The records of the readable files in ``folder``, and the names of the files left out."""
    out: list[dict[str, str]] = []
    left: list[str] = []
    for path in sorted(p for p in folder.iterdir() if p.is_file()):
        suffix = path.suffix.lower()
        if path.name == "wellbrief.toml" or suffix in TEXT:
            out.append({"name": path.name, "text": path.read_text(encoding="utf-8", errors="replace")})
        elif suffix in BINARY:
            out.append({"name": path.name, "base64": base64.b64encode(path.read_bytes()).decode("ascii")})
        else:
            left.append(path.name)
    return out, left


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="the folder of well files")
    parser.add_argument("out", type=Path, help="the JSON file to write")
    args = parser.parse_args(argv)
    if not args.folder.is_dir():
        print(f"{args.folder} is not a folder.", file=sys.stderr)
        return 2
    found, left = records(args.folder)
    if not found:
        print(f"{args.folder} has no .txt, .md, .csv, .pdf or .docx file.", file=sys.stderr)
        return 2
    args.out.write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(found)} records to {args.out}." + (f" Left out: {', '.join(left)}." if left else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
