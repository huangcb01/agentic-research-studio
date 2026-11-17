#!/usr/bin/env python3
"""Extract text from a PDF using PyMuPDF when it is installed."""

from __future__ import annotations

import argparse
import sys


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pdf")
    ap.add_argument("--output")
    args = ap.parse_args()
    try:
        import fitz
    except ImportError as exc:
        raise SystemExit("PyMuPDF is required: uv add PyMuPDF") from exc
    doc = fitz.open(args.pdf)
    text = "\n\n".join(page.get_text("text") for page in doc)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
