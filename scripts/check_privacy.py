"""Scan everything in this repository for an unmasked Aadhaar number.

Text files, databases, page images, PDFs and file names are all checked. Images and rendered
PDF pages are read with OCR at every right angle, and any QR code is decoded, so the check
sees what a person looking at the file would see.

``data/raw/`` and ``data/holdout/raw/`` are the deliberate exceptions. Those PDFs are *inputs*,
standing in for documents a bank receives, and a real Aadhaar document contains the full
number. The rule ClauseIQ enforces is about what it *produces*. The test files are skipped too.
They, and the holdout, only use numbers that start with 0 or 1, which UIDAI never issues.

``website/node_modules`` is skipped too, and named in the output. It holds only the installed
third-party tools that build the site. Git ignores it and nothing in it is on the site's allowlist.
Only that one folder is skipped: any other ``node_modules`` is checked like the rest.

``data/privacy_false_alarms.json`` lists hits that were looked at and are not Aadhaar numbers. They
are ignored only while the file, its SHA-256 and every hit's place and count match the list, and
they are printed every time. Anything else in a listed file fails, as it does anywhere else.

Exit code 1 means a leak, or a file that could not be checked. A check that was unable to
look is not a pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from clauseiq.privacy import find_aadhaar, mask_in_name, scan_for_leaks  # noqa: E402

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache"}
SKIP_PATHS = ("data/raw", "data/holdout/raw")
SKIP_TOOLS = "website/node_modules"
REVIEWED = "data/privacy_false_alarms.json"
TEXT = {".json", ".jsonl", ".py", ".md", ".txt", ".yaml", ".yml", ".toml", ".csv", ".html", ".log",
        ".example", "",
        ".js", ".mjs", ".ts", ".tsx", ".css", ".svg", ".jsonc", ".map"}      # the website's own code
IMAGES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
DATABASES = {".db", ".sqlite", ".sqlite3"}
# Cache entries and index folders are named by hash. Twelve digits in a row are common there.
HASH_NAME = re.compile(r"[0-9a-f]{16,}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def show(path: Path) -> str:
    """How a path is printed: relative to the repository, and masked itself."""
    path = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path
    return mask_in_name(str(path))


def files_to_check(root: Path) -> Iterator[Path]:
    """Every file under ``root`` that ClauseIQ could have produced."""
    for path in sorted(root.iterdir()):
        relative = path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else ""
        if path.name in SKIP_DIRS or relative in (*SKIP_PATHS, SKIP_TOOLS) or path.is_symlink():
            continue
        if path.is_dir():
            yield from files_to_check(path)
        elif not (path.name.startswith("test_") and path.suffix == ".py"):
            yield path


def check_text(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".json":
        try:
            # Parsed, so that the decimals of a timing are not mistaken for a number.
            return [f"{where[1:]}: {value}" for where, value in scan_for_leaks(json.loads(text))]
        except json.JSONDecodeError:
            pass
    return [f"line {text.count(chr(10), 0, m.start) + 1}: {m.masked}" for m in find_aadhaar(text)]


def check_database(path: Path) -> list[str]:
    # Read-only, so that looking never changes the audit log's file. A database in WAL mode
    # that nobody has open can only be read this way as an immutable one.
    live = path.with_name(path.name + "-wal").exists()
    connection = sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=ro{'' if live else '&immutable=1'}", uri=True
    )
    connection.text_factory = lambda raw: raw.decode("utf-8", "replace")
    found = []
    try:
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        for (table,) in tables:
            for row in connection.execute(f'SELECT * FROM "{table}"'):   # noqa: S608
                for value in row:
                    found += [f"{table}: {v}" for _, v in scan_for_leaks(value)]
    finally:
        connection.close()
    return found


def check_image(path: Path) -> list[str]:
    from PIL import Image

    from clauseiq.ingest.masking import locate_numbers

    with Image.open(path) as image:
        return [f"{place}: {value}" for place, value in locate_numbers(image)]


def check_pdf(path: Path) -> list[str]:
    """Check everything a PDF can carry a number in, not only what its pages show."""
    import pymupdf
    from PIL import Image

    from clauseiq.ingest.masking import locate_numbers

    raw = path.read_bytes()
    try:
        document = pymupdf.open(stream=raw, filetype="pdf")
    except Exception as exc:
        # A stub has no page to show anybody. Anything with page content that will not open
        # is a file nobody has checked.
        if any(mark in raw for mark in (b"/Page", b"/Image", b"stream")):
            raise RuntimeError(f"it could not be opened ({type(exc).__name__})") from exc
        print(f"note: {show(path)} is not a readable PDF and has no pages ({len(raw)} bytes)")
        return [value for _, value in scan_for_leaks(raw.decode("latin-1"))]
    try:
        if document.needs_pass:
            raise RuntimeError("it is password-protected")
        parts: dict[str, object] = {
            "metadata": document.metadata, "xml": document.get_xml_metadata(),
            "outline": document.get_toc(),
        }
        for name in document.embfile_names():
            parts[f"attachment {name}"] = document.embfile_get(name).decode("latin-1")
        found = []
        for number, page in enumerate(document, 1):
            parts[f"page {number}"] = page.get_text()
            parts[f"page {number} comments"] = [a.info for a in page.annots()]
            parts[f"page {number} form"] = [w.field_value for w in page.widgets()]
            pixels = page.get_pixmap(dpi=200)
            image = Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)
            found += [f"page {number}, as shown, {place}: {v}" for place, v in locate_numbers(image)]
        return [f"{where[2:]}: {value}" for where, value in scan_for_leaks(parts)] + found
    finally:
        document.close()


def checker(path: Path):
    """The check for this kind of file, or None when it cannot hold readable text."""
    suffix = path.suffix.lower()
    if suffix in TEXT:
        return check_text
    if suffix in DATABASES:
        return check_database
    if suffix in IMAGES:
        return check_image
    return check_pdf if suffix == ".pdf" else None


def check(path: Path) -> tuple[Path, list[str], str | None]:
    """Returns ``(path, leaks, problem)``."""
    leaks = []
    for part in path.relative_to(REPO_ROOT).parts if path.is_relative_to(REPO_ROOT) else (path.name,):
        stem = Path(part).stem
        if not HASH_NAME.fullmatch(stem) and mask_in_name(part) != part:
            leaks.append(f"in its name: {mask_in_name(part)}")
    look = checker(path)
    try:
        return path, leaks + (look(path) if look else []), None
    except Exception as exc:
        return path, leaks, mask_in_name(str(exc)) or type(exc).__name__


def load_reviewed() -> dict[str, dict]:
    """The reviewed false alarms, by file. An entry that is not complete stops the check."""
    path = REPO_ROOT / REVIEWED
    if not path.exists():
        return {}
    entries: dict[str, dict] = {}
    for entry in json.loads(path.read_text(encoding="utf-8"))["files"]:
        missing = {"file", "sha256", "hits", "found", "reason"} - entry.keys()
        if missing or not entry["reason"].strip():
            raise ValueError(f"{REVIEWED}: an entry has no {', '.join(sorted(missing)) or 'reason'}")
        if entry["file"] in entries:
            raise ValueError(f"{REVIEWED}: a file is listed twice")
        if entry["hits"] < 1 or sum(hit["times"] for hit in entry["found"]) != entry["hits"]:
            raise ValueError(f"{REVIEWED}: the number of hits does not match the hits listed")
        entries[entry["file"]] = entry
    return entries


def why_not_ignored(path: Path, leaks: list[str], entry: dict) -> str | None:
    """What differs from the reviewed list, or None when everything matches.

    All or nothing: with one hit too many, none of the file's hits is ignored, because nobody has
    looked at the file as it is now.
    """
    if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
        return "the file has changed since it was reviewed"
    listed = Counter({f"{hit['where']}: {hit['shown']}": hit["times"] for hit in entry["found"]})
    if Counter(leaks) != listed:
        return f"it has {len(leaks)} hit(s) that do not all match the {entry['hits']} reviewed"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Scan for unmasked Aadhaar numbers.")
    ap.add_argument("paths", nargs="*", type=Path, help="files or folders (default: everything)")
    args = ap.parse_args()

    started = time.perf_counter()
    reviewed = load_reviewed()
    targets = [p.resolve() for p in args.paths] or [REPO_ROOT]
    files = [f for t in targets for f in (files_to_check(t) if t.is_dir() else [t])]
    kinds: dict[str, int] = {}
    for f in files:
        look = checker(f)
        label = {check_text: "text", check_database: "databases", check_image: "images",
                 check_pdf: "PDFs", None: "names only"}[look]
        kinds[label] = kinds.get(label, 0) + 1
    print("checking " + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items())), flush=True)

    # Each image is read at several angles in parallel already, so a few at a time is plenty.
    # Separate processes are worth starting only when there are many to get through.
    many = kinds.get("images", 0) + kinds.get("PDFs", 0) > 12
    with (ProcessPoolExecutor if many else ThreadPoolExecutor)(max_workers=3) as pool:
        results = list(pool.map(check, files))

    leaks, ignored, differs = [], [], []
    for p, found, _ in results:
        inside = p.is_relative_to(REPO_ROOT)
        entry = reviewed.get(p.relative_to(REPO_ROOT).as_posix()) if inside else None
        problem = why_not_ignored(p, found, entry) if found and entry else None
        if problem:
            differs.append((show(p), problem))
        kept = ignored if found and entry and not problem else leaks
        kept += [(show(p), leak, entry["reason"] if entry else "") for leak in found]
    unchecked = [(show(p), problem) for p, _, problem in results if problem]
    print(f"done in {time.perf_counter() - started:.0f}s. Not checked: {' and '.join(SKIP_PATHS)} "
          "(input documents, which legitimately contain the number) and the test files")
    tools = REPO_ROOT / SKIP_TOOLS
    if tools.is_dir() and any(t in tools.parents for t in targets):
        count = sum(1 for p in tools.rglob("*") if p.is_file())
        print(f"SKIPPED: {SKIP_TOOLS} ({count:,} files of installed third-party tools, which are "
              "never committed or published)")
    if ignored:
        print(f"\nIGNORED: {len(ignored)} reviewed false alarm(s), listed in {REVIEWED}:")
        for where, leak, reason in ignored:
            print(f"  {where} {leak}\n    {reason}")
    if leaks:
        print(f"\nFAIL: {len(leaks)} unmasked Aadhaar number(s) found:")
        for where, leak, _ in leaks[:25]:
            print(f"  {where} {leak}")
        for where, problem in differs:
            print(f"  {where} is on the reviewed list, but {problem}")
    if unchecked:
        print(f"\nFAIL: {len(unchecked)} file(s) could not be checked:")
        for where, problem in unchecked[:25]:
            print(f"  {where}: {problem}")
    if not leaks and not unchecked:
        print("\nPASS: no unmasked Aadhaar number in text, databases, images, PDFs or file names"
              + (f", apart from the {len(ignored)} reviewed false alarm(s) above." if ignored else "."))
    return 1 if leaks or unchecked else 0


if __name__ == "__main__":
    raise SystemExit(main())
