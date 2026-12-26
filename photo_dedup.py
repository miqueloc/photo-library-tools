"""Find and delete byte-identical duplicates inside the originals/ of Photos libraries.

Dry-run by default. See CLAUDE.md for the deletion rule.
"""

from __future__ import annotations

import argparse
import csv
import filecmp
import hashlib
import html
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

LIBRARY_SUFFIX = ".photoslibrary"
ORIGINALS = "originals"
# Edit sidecars: identical content can belong to different photos, so they are never deduplicated.
EXCLUDED_SUFFIXES = {".aae"}
CHUNK = 1024 * 1024
# Previews in the HTML report. HEIC renders in Safari only.
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".heic", ".heif", ".webp", ".tif", ".tiff"}
VIDEO_SUFFIXES = {".mov", ".mp4", ".m4v"}


@dataclass(frozen=True)
class DuplicateGroup:
    sha256: str
    size: int
    keep: Path
    duplicates: tuple[Path, ...]


@dataclass
class ApplyResult:
    deleted: list[tuple[DuplicateGroup, Path]]
    skipped: list[tuple[DuplicateGroup, Path, str]]


def find_libraries(root: Path) -> list[Path]:
    """Return root if it is a library, else every library below it (not nested inside one)."""
    if root.name.endswith(LIBRARY_SUFFIX):
        return [root]
    found: list[Path] = []
    for dirpath, dirnames, _ in os.walk(root):
        for name in sorted(dirnames):
            if name.endswith(LIBRARY_SUFFIX):
                found.append(Path(dirpath) / name)
        dirnames[:] = [d for d in dirnames if not d.endswith(LIBRARY_SUFFIX)]
    return sorted(found)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _candidate_files(originals: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, _, filenames in os.walk(originals):
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix.lower() in EXCLUDED_SUFFIXES:
                continue
            files.append(path)
    return files


def scan_library(library: Path) -> list[DuplicateGroup]:
    originals = library / ORIGINALS
    if not originals.is_dir():
        raise ValueError(f"not a Photos library (no {ORIGINALS}/): {library}")

    by_size: dict[int, list[Path]] = defaultdict(list)
    for path in _candidate_files(originals):
        size = path.stat().st_size
        if size > 0:
            by_size[size].append(path)

    groups: list[DuplicateGroup] = []
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash: dict[str, list[Path]] = defaultdict(list)
        for path in paths:
            by_hash[sha256_of(path)].append(path)
        for digest, same in by_hash.items():
            if len(same) < 2:
                continue
            ordered = sorted(same)
            groups.append(DuplicateGroup(digest, size, ordered[0], tuple(ordered[1:])))
    return sorted(groups, key=lambda g: g.keep)


def _check_before_delete(group: DuplicateGroup, dup: Path, originals: Path) -> str | None:
    """Return a reason to skip, or None if dup is safe to delete."""
    if dup == group.keep:
        return "duplicate is the kept copy"
    if originals.resolve() not in dup.resolve().parents:
        return "outside originals/"
    for path in (group.keep, dup):
        if path.is_symlink() or not path.is_file():
            return f"missing or not a regular file: {path}"
        if path.stat().st_size != group.size:
            return f"size changed since scan: {path}"
    if not filecmp.cmp(group.keep, dup, shallow=False):
        return "content differs from kept copy"
    return None


def apply_deletions(library: Path, groups: list[DuplicateGroup]) -> ApplyResult:
    originals = library / ORIGINALS
    result = ApplyResult(deleted=[], skipped=[])
    for group in groups:
        for dup in group.duplicates:
            reason = _check_before_delete(group, dup, originals)
            if reason:
                result.skipped.append((group, dup, reason))
                continue
            dup.unlink()
            result.deleted.append((group, dup))
    return result


def write_log(
    path: Path, library: Path, groups: list[DuplicateGroup], result: ApplyResult | None
) -> None:
    status: dict[Path, str] = {}
    if result:
        status.update({dup: "deleted" for _, dup in result.deleted})
        status.update({dup: f"skipped: {reason}" for _, dup, reason in result.skipped})
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        if new:
            w.writerow(["library", "sha256", "size", "duplicate", "kept", "status"])
        for g in groups:
            for dup in g.duplicates:
                w.writerow(
                    [
                        library,
                        g.sha256,
                        g.size,
                        dup.relative_to(library),
                        g.keep.relative_to(library),
                        status.get(dup, "dry-run"),
                    ]
                )


def _preview(path: Path) -> str:
    uri = html.escape(path.resolve().as_uri())
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return f'<img src="{uri}" loading="lazy" alt="">'
    if suffix in VIDEO_SUFFIXES:
        return f'<video src="{uri}" preload="none" controls></video>'
    return f'<div class="nopreview">{html.escape(suffix or "no extension")}</div>'


def _file_card(library: Path, path: Path, role: str) -> str:
    rel = html.escape(str(path.relative_to(library)))
    uri = html.escape(path.resolve().as_uri())
    return (
        f'<figure class="{role}">{_preview(path)}'
        f'<figcaption><b>{role}</b> <a href="{uri}">{rel}</a></figcaption></figure>'
    )


def write_html_report(path: Path, scans: list[tuple[Path, list[DuplicateGroup]]]) -> None:
    """Write a dry-run report showing each duplicate group side by side for visual review."""
    total_copies = sum(len(g.duplicates) for _, groups in scans for g in groups)
    total_bytes = sum(g.size * len(g.duplicates) for _, groups in scans for g in groups)
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        "<title>Duplicate report (dry-run)</title>",
        "<style>",
        "body{font:14px -apple-system,sans-serif;margin:2em;color:#222}",
        ".group{border:1px solid #ddd;border-radius:6px;padding:.8em;margin:1em 0}",
        ".group header{font-family:ui-monospace,monospace;font-size:12px;color:#666}",
        ".files{display:flex;flex-wrap:wrap;gap:.8em}",
        "figure{margin:0;width:220px}",
        "figure img,figure video,.nopreview{width:220px;height:165px;object-fit:contain;"
        "background:#f3f3f3;display:flex;align-items:center;justify-content:center}",
        "figcaption{font-size:11px;word-break:break-all}",
        "figure.keep{outline:3px solid #2a2}figure.delete{outline:3px solid #c33}",
        "</style></head><body>",
        "<h1>Duplicate report (dry-run)</h1>",
        f"<p>Nothing was deleted. {total_copies} extra copies, {total_bytes / 1e9:.2f} GB "
        "would be freed with <code>--apply</code>. Green is kept, red would be deleted.</p>",
    ]
    for library, groups in scans:
        copies = sum(len(g.duplicates) for g in groups)
        size = sum(g.size * len(g.duplicates) for g in groups)
        parts.append(
            f"<h2>{html.escape(str(library))}</h2>"
            f"<p>{len(groups)} groups, {copies} extra copies, {size / 1e9:.2f} GB</p>"
        )
        for g in groups:
            cards = [_file_card(library, g.keep, "keep")]
            cards += [_file_card(library, dup, "delete") for dup in g.duplicates]
            parts.append(
                f'<section class="group"><header>sha256 {g.sha256} · {g.size:,} bytes</header>'
                f'<div class="files">{"".join(cards)}</div></section>'
            )
    parts.append("</body></html>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "path",
        nargs="?",
        default=os.environ.get("PHOTO_ROOT"),
        help="a .photoslibrary or a folder containing them (default: $PHOTO_ROOT)",
    )
    parser.add_argument("--apply", action="store_true", help="delete duplicates (default: dry-run)")
    parser.add_argument(
        "--log",
        type=Path,
        help="TSV log path (default: logs/dedup-<timestamp>.tsv); "
        "dry-run also writes an HTML report next to it",
    )
    args = parser.parse_args(argv)

    if not args.path:
        parser.error("no path given and PHOTO_ROOT is not set")
    root = Path(args.path)
    libraries = find_libraries(root)
    if not libraries:
        print(f"no {LIBRARY_SUFFIX} found in {root}", file=sys.stderr)
        return 1

    log = args.log or Path("logs") / f"dedup-{datetime.now():%Y%m%d-%H%M%S}.tsv"
    mode = "APPLY" if args.apply else "dry-run"
    total_copies = total_bytes = 0
    scans: list[tuple[Path, list[DuplicateGroup]]] = []
    for library in libraries:
        try:
            groups = scan_library(library)
        except ValueError as e:
            print(f"[{mode}] skipped: {e}", file=sys.stderr)
            continue
        copies = sum(len(g.duplicates) for g in groups)
        size = sum(g.size * len(g.duplicates) for g in groups)
        result = apply_deletions(library, groups) if args.apply else None
        write_log(log, library, groups, result)
        scans.append((library, groups))
        line = (
            f"[{mode}] {library}: {len(groups)} groups, {copies} extra copies, {size / 1e9:.2f} GB"
        )
        if result:
            line += f" | deleted {len(result.deleted)}, skipped {len(result.skipped)}"
        print(line)
        total_copies += copies
        total_bytes += size
    print(f"[{mode}] total: {total_copies} extra copies, {total_bytes / 1e9:.2f} GB. Log: {log}")
    if not args.apply:
        report = log.with_suffix(".html")
        write_html_report(report, scans)
        print(f"[{mode}] report: {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
