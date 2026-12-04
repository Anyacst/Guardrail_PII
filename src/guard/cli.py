"""Command line: `guard scan FILE` and `guard mask FILE` (text, PDF, DOCX or image; `-` = stdin),
`guard redact FILE` (sanitised copy of a PDF, JPG or PNG)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from guard.core.errors import GuardBlocked
from guard.extract.loader import TEXT_TYPES
from guard.sdk import Guard


def _read(path: str) -> str:
    return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="guard", description="India-first PII guardrail")
    parser.add_argument("--config", help="path to guard.yaml")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="report personal data found (counts only)")
    scan.add_argument("file", help="text file, or - for stdin")
    scan.add_argument("--text", action="store_true", help="readable privacy receipt, not JSON")

    mask = sub.add_parser("mask", help="print the text with personal data masked")
    mask.add_argument("file", help="text file, or - for stdin")
    mask.add_argument("-o", "--output", help="write to this file instead of stdout")

    explain = sub.add_parser("explain", help="show each detection: type, text, score, source")
    explain.add_argument("text", help="text to check, or a path to a text file")

    redact = sub.add_parser(
        "redact", help="write a sanitised copy of a PDF (`sanitize` extra), JPG or PNG"
    )
    redact.add_argument("file", help="PDF, JPG or PNG file")
    redact.add_argument("-o", "--output", help="output path (default: NAME.sanitized.EXT)")
    redact.add_argument(
        "--images", choices=["redact", "drop"], default="redact",
        help="redact: box PII, QR codes and faces in images; drop: cover every image",
    )  # fmt: skip

    sub.add_parser("demo", help="open the Streamlit demo (needs the `demo` extra)")

    args = parser.parse_args(argv)
    if args.command == "demo":
        return _run_demo()
    guard = Guard(args.config)
    if args.command == "explain":
        return _explain(guard, args.text)
    if args.command == "redact":
        return _redact(guard, args.file, args.output, args.images)
    is_file_doc = args.file != "-" and Path(args.file).suffix.lower() not in TEXT_TYPES

    try:
        if is_file_doc:  # PDF or image: extract (incl. hidden parts), then mask
            prepared = guard.prepare_document(args.file)
            receipt, masked = prepared.receipt, prepared.masked_text
        else:
            text = _read(args.file)
            if args.command == "scan":
                rc = guard.scan(text).receipt
                print(rc.to_text() if args.text else json.dumps(rc.to_dict(), indent=2))
                return 0
            m = guard.mask(text)
            receipt, masked = m.receipt, m.text
    except GuardBlocked as exc:
        print(f"guard: {exc}", file=sys.stderr)
        return 2

    if args.command == "scan":
        print(receipt.to_text() if args.text else json.dumps(receipt.to_dict(), indent=2))
        return 0
    if args.output:
        Path(args.output).write_text(masked, encoding="utf-8")
    else:
        sys.stdout.write(masked)
    return 0


def _explain(guard: Guard, arg: str) -> int:
    """Developer view: prints the detected values themselves, so use it on your own machine."""
    path = Path(arg)
    text = path.read_text(encoding="utf-8") if path.is_file() else arg
    result = guard.scan(text)
    if not result.decisions:
        print("nothing found")
    for d in result.decisions:
        e = d.entity
        print(
            f"{e.type:13s} {e.value!r:32s} score {e.score:.2f}  {e.source:14s} -> {d.action.value}"
        )
    print(f"decision: {result.action.value}")
    return 0


IMAGE_TYPES = {".jpg", ".jpeg", ".png"}


def _redact(guard: Guard, file: str, output: str | None, images: str) -> int:
    from guard.sanitize import SanitizeError, SanitizeOptions, sanitize_image, sanitize_pdf

    src = Path(file)
    suffix = src.suffix.lower()
    if suffix != ".pdf" and suffix not in IMAGE_TYPES:
        print("guard: redact takes a PDF, JPG or PNG file", file=sys.stderr)
        return 2
    out = Path(output) if output else src.with_name(f"{src.stem}.sanitized{suffix}")
    opts = SanitizeOptions(images=images)
    try:
        if suffix == ".pdf":
            result = sanitize_pdf(guard, src, options=opts)
            extra = {"pages": result.pages}
        else:
            result = sanitize_image(guard, src, options=opts)
            extra = {"format": result.format}
    except ImportError:
        print("guard: PDFs need PyMuPDF: pip install 'guard-pii[sanitize]'", file=sys.stderr)
        return 1
    except (GuardBlocked, SanitizeError) as exc:
        print(f"guard: {exc}", file=sys.stderr)
        return 2
    result.save(out)
    counts = {"masked": result.masked, "removed": result.removed, **extra}
    print(json.dumps(counts, indent=2), file=sys.stderr)
    print(out)
    return 0


def _run_demo() -> int:
    import subprocess

    app = Path(__file__).parent / "demo" / "app.py"
    try:
        import streamlit  # noqa: F401
    except ImportError:
        print("guard: the demo needs Streamlit: pip install 'guard-pii[demo]'", file=sys.stderr)
        return 1
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app)])


if __name__ == "__main__":
    raise SystemExit(main())
