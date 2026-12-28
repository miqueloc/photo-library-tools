"""Move the originals of Photos libraries into a single YYYY/MM album.

Edited versions (Portrait mode, filters, crops) go next to their original, marked _edited.

Dry-run by default. Files are moved, never deleted or overwritten. See README.md.
"""

from __future__ import annotations

import argparse
import csv
import html
import os
import re
import struct
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO

from photo_dedup import (
    IMAGE_SUFFIXES,
    LIBRARY_SUFFIX,
    VIDEO_SUFFIXES,
    _candidate_files,
    _preview,
    content_dirs,
    find_libraries,
    sha256_of,
)

ALBUM_NAME = "photos-master-album"
# Also the folders left behind by the iPhoto to Photos migration. Only moved from, never deduplicated.
LIBRARY_SUFFIXES = (LIBRARY_SUFFIX, ".migratedphotolibrary", ".photoslibrary_prepare")
EDITED_MARK = "_edited"
UNKNOWN_DIR = "unknown-date"
# Full size edited versions in current Photos libraries, named <UUID of the original>_<...>.<ext>.
RENDERS_DIR = Path("resources/renders")
UUID = re.compile(r"[0-9A-F]{8}-(?:[0-9A-F]{4}-){3}[0-9A-F]{12}", re.IGNORECASE)
# Photos stores the video of a Live Photo as <UUID>_3.mov next to <UUID>.jpeg.
LIVE_VIDEO_MARK = "_3"
# Earlier dates are camera clock defaults (1970, 1980), not capture dates.
MIN_YEAR = 1990
EXIF_IFD_TAG = 0x8769
DATETIME_ORIGINAL_TAG = 0x9003
QUICKTIME_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)
APPLE_DATE = re.compile(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?=[+-]\d{4}|Z)")


@dataclass
class Item:
    library: Path
    source: Path
    size: int
    date: datetime | None
    # exif, video, mtime, unknown, original (edited version) or - (not read: already in the album)
    date_source: str
    dest: Path | None  # None when the file is already in the album
    status: str = "dry-run"
    same: Path | None = None  # the identical file, when dest is None


def _exif_date(tiff: bytes) -> str | None:
    order = "<" if tiff[:2] == b"II" else ">"

    def entries(offset: int) -> dict[int, int]:
        (count,) = struct.unpack_from(order + "H", tiff, offset)
        found: dict[int, int] = {}
        for i in range(count):
            tag, _, _, value = struct.unpack_from(order + "HHII", tiff, offset + 2 + 12 * i)
            found[tag] = value
        return found

    (first,) = struct.unpack_from(order + "I", tiff, 4)
    exif_offset = entries(first).get(EXIF_IFD_TAG)
    if exif_offset is None:
        return None
    offset = entries(exif_offset).get(DATETIME_ORIGINAL_TAG)
    if offset is None:
        return None
    return tiff[offset : offset + 19].decode("ascii")


def _jpeg_date(f: BinaryIO) -> str | None:
    f.seek(2)
    while True:
        header = f.read(4)
        if len(header) < 4 or header[0] != 0xFF or header[1] == 0xDA:
            return None
        data = f.read(struct.unpack(">H", header[2:])[0] - 2)
        if header[1] == 0xE1 and data.startswith(b"Exif\0\0"):
            return _exif_date(data[6:])


def _png_date(f: BinaryIO) -> str | None:
    f.seek(8)
    while True:
        header = f.read(8)
        if len(header) < 8:
            return None
        length, kind = struct.unpack(">I4s", header)
        if kind == b"eXIf":
            return _exif_date(f.read(length))
        f.seek(length + 4, os.SEEK_CUR)


def _image_date(path: Path) -> datetime | None:
    with path.open("rb") as f:
        magic = f.read(8)
        if magic.startswith(b"\xff\xd8"):
            text = _jpeg_date(f)
        elif magic == b"\x89PNG\r\n\x1a\n":
            text = _png_date(f)
        else:
            return None
    return datetime.strptime(text, "%Y:%m:%d %H:%M:%S") if text else None


def _video_date(path: Path) -> datetime | None:
    size = path.stat().st_size
    pos = 0
    with path.open("rb") as f:
        while pos + 8 <= size:
            f.seek(pos)
            header = f.read(16)
            length, kind = struct.unpack(">I4s", header[:8])
            if length == 1:
                (length,) = struct.unpack(">Q", header[8:16])
            elif length == 0:
                length = size - pos
            if length < 8:
                return None
            if kind == b"moov":
                f.seek(pos)
                return _moov_date(f.read(length))
            pos += length
    return None


def _moov_date(moov: bytes) -> datetime | None:
    # Apple's own tag is the local time of capture; mvhd is UTC.
    if match := APPLE_DATE.search(moov):
        return datetime.strptime(match[0].decode(), "%Y-%m-%dT%H:%M:%S")
    at = moov.find(b"mvhd")
    if at < 0:
        return None
    (seconds,) = struct.unpack_from(">Q" if moov[at + 4] else ">I", moov, at + 8)
    if seconds == 0:
        return None
    return (QUICKTIME_EPOCH + timedelta(seconds=seconds)).astimezone().replace(tzinfo=None)


def _plausible(date: datetime | None) -> bool:
    return date is not None and date.year >= MIN_YEAR and date <= datetime.now() + timedelta(days=1)


def date_of(path: Path) -> tuple[datetime | None, str]:
    """Return the best available date and where it came from."""
    is_video = path.suffix.lower() in VIDEO_SUFFIXES
    try:
        date = _video_date(path) if is_video else _image_date(path)
    except (ValueError, struct.error, IndexError, OverflowError):
        date = None  # malformed metadata: fall back to the file date
    if _plausible(date):
        return date, "video" if is_video else "exif"
    modified = datetime.fromtimestamp(path.stat().st_mtime)
    if _plausible(modified):
        return modified, "mtime"
    return None, "unknown"


def _group_live_photos(paths: list[Path]) -> list[list[Path]]:
    """Group each photo with its Live Photo video; the photo goes first and sets the date."""
    groups: dict[tuple[Path, str], list[Path]] = defaultdict(list)
    for path in paths:
        stem = path.stem
        if path.suffix.lower() in VIDEO_SUFFIXES:
            stem = stem.removesuffix(LIVE_VIDEO_MARK)
        groups[(path.parent, stem)].append(path)
    return [
        sorted(group, key=lambda p: (p.suffix.lower() in VIDEO_SUFFIXES, p))
        for _, group in sorted(groups.items())
    ]


def _dest(album: Path, path: Path, date: datetime | None, n: int) -> Path:
    suffix = f"_{n}" if n > 1 else ""
    if date is None:
        return album / UNKNOWN_DIR / f"{path.stem}{suffix}{path.suffix}"
    name = f"{date:%Y-%d-%m}_{path.stem}{suffix}{path.suffix}"
    return album / f"{date:%Y}" / f"{date:%m}" / name


class _Contents:
    """Files in the album, present or planned, to find identical ones."""

    def __init__(self, folder: Path) -> None:
        self._by_size: dict[int, list[tuple[Path, int]]] = defaultdict(list)
        self._hashes: dict[int, str] = {}  # by inode: old libraries hard link the same files
        for path in _candidate_files(folder):  # empty if the folder does not exist
            self.add(path)

    def _hash(self, path: Path, inode: int) -> str:
        if inode not in self._hashes:
            self._hashes[inode] = sha256_of(path)
        return self._hashes[inode]

    def find(self, path: Path) -> Path | None:
        st = path.stat()
        same_size = self._by_size.get(st.st_size, [])
        for other, inode in same_size:
            if inode == st.st_ino:
                return other
        for other, inode in same_size:
            if self._hash(other, inode) == self._hash(path, st.st_ino):
                return other
        return None

    def add(self, path: Path) -> None:
        st = path.stat()
        self._by_size[st.st_size].append((path, st.st_ino))


def plan_album(libraries: list[Path], album: Path) -> list[Item]:
    contents = _Contents(album)
    taken: set[str] = set()  # lower case: macOS volumes are usually case-insensitive
    items: list[Item] = []
    for library in libraries:
        paths = [p for d in content_dirs(library) for p in _candidate_files(d) if p.name[0] != "."]
        for group in _group_live_photos(paths):
            new: list[Item] = []
            for path in group:
                size = path.stat().st_size
                item = Item(library, path, size, None, "-", None)
                items.append(item)
                if same := contents.find(path):
                    item.same = same
                    item.status = f"skipped: identical to {same}"
                    continue
                contents.add(path)
                new.append(item)
            if not new:
                continue
            date, date_source = date_of(group[0])
            # One number for the whole group, so a photo and its video keep matching names.
            n = 1
            while any(
                str(d).lower() in taken or d.exists()
                for d in (_dest(album, i.source, date, n) for i in new)
            ):
                n += 1
            for item in new:
                item.date, item.date_source = date, date_source
                item.dest = _dest(album, item.source, date, n)
                taken.add(str(item.dest).lower())
    return items


def _uuid_of(path: Path) -> str | None:
    match = UUID.search(path.stem)
    return match[0].upper() if match else None


def plan_edited(libraries: list[Path], album: Path, originals: list[Item]) -> list[Item]:
    """Plan the edited versions, each one named after its original in the album."""
    contents = _Contents(album)
    # UUID -> original in the album, planned now or moved in an earlier run. Photos before videos,
    # so the edited version of a Live Photo is named after the photo.
    planned = {i.source: i.dest for i in originals if i.dest}
    found = [(i.source, i.dest or planned.get(i.same, i.same), i.date) for i in originals]
    found += [(p, p, None) for p in _candidate_files(album) if EDITED_MARK not in p.stem]
    found.sort(key=lambda f: f[0].suffix.lower() in VIDEO_SUFFIXES)
    by_uuid: dict[str, tuple[Path, datetime | None]] = {}
    for source, dest, date in found:
        if (uuid := _uuid_of(source)) and dest:
            by_uuid.setdefault(uuid, (dest, date))

    taken = {str(dest).lower() for dest in planned.values()}
    items: list[Item] = []
    for library in libraries:
        for path in sorted(_candidate_files(library / RENDERS_DIR)):
            if path.suffix.lower() not in IMAGE_SUFFIXES | VIDEO_SUFFIXES:
                continue
            item = Item(library, path, path.stat().st_size, None, "-", None)
            items.append(item)
            if same := contents.find(path):
                item.same = same
                item.status = f"skipped: identical to {same}"
                continue
            contents.add(path)
            original = by_uuid.get(_uuid_of(path) or "")
            if original:
                base, item.date = original
                item.date_source = "original"
            else:
                item.date, item.date_source = date_of(path)
                base = _dest(album, path, item.date, 1)
            n = 1
            while True:
                suffix = f"_{n}" if n > 1 else ""
                dest = base.with_name(f"{base.stem}{EDITED_MARK}{suffix}{path.suffix}")
                if str(dest).lower() not in taken and not dest.exists():
                    break
                n += 1
            item.dest = dest
            taken.add(str(dest).lower())
    return items


def _move(item: Item) -> str:
    source, dest = item.source, item.dest
    assert dest is not None
    if source.is_symlink() or not source.is_file():
        return "skipped: source missing or not a regular file"
    before = source.stat()
    if before.st_size != item.size:
        return "skipped: size changed since scan"
    if os.path.lexists(dest):
        return "skipped: destination exists"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Same volume only (checked in main): a rename does not rewrite the content.
        os.rename(source, dest)
        after = dest.stat()
    except OSError as e:
        return f"error: {e}"
    if (after.st_ino, after.st_size) != (before.st_ino, before.st_size):
        return "error: moved file does not match the original"
    return "moved"


def run(items: list[Item], log: Path, apply: bool) -> None:
    """Move the files if apply is set, logging each one as it happens."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("x", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(["source", "destination", "size", "date", "date_source", "status"])
        for item in items:
            if apply and item.dest:
                item.status = _move(item)
            writer.writerow(
                [
                    item.source,
                    item.dest or "",
                    item.size,
                    item.date or "",
                    item.date_source,
                    item.status,
                ]
            )
            f.flush()


def write_html_report(path: Path, items: list[Item], album: Path, applied: bool) -> None:
    mode = "apply" if applied else "dry-run"
    folders: dict[str, list[Item]] = defaultdict(list)
    for item in items:
        folder = str(item.dest.parent.relative_to(album)) if item.dest else "not moved: identical"
        folders[folder].append(item)
    parts = [
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">',
        f"<title>Album report ({mode})</title><style>",
        "body{font:14px -apple-system,sans-serif;margin:2em;color:#222}",
        "summary{font-size:16px;margin:.6em 0;cursor:pointer}",
        ".files{display:flex;flex-wrap:wrap;gap:.8em}figure{margin:0;width:180px}",
        "figure img,figure video,.nopreview{width:180px;height:135px;object-fit:contain;"
        "background:#f3f3f3}",
        "figcaption{font-size:11px;word-break:break-all}figure.mtime{outline:3px solid #e90}",
        f"</style></head><body><h1>Album report ({mode})</h1>",
        f"<p>{html.escape(str(album))}: {len(items)} files. Orange: no capture date in the file, "
        "dated by its modification time.</p>",
    ]
    for folder, members in sorted(folders.items()):
        cards = []
        for item in sorted(members, key=lambda i: (i.date or datetime.min, i.source)):
            name = (item.dest or item.source).name
            shown = item.dest if item.status == "moved" and item.dest else item.source
            cards.append(
                f'<figure class="{item.date_source}">{_preview(shown)}<figcaption>'
                f"{html.escape(name)}<br>{item.date or 'no date'} ({item.date_source})<br>"
                f"{html.escape(item.status)}</figcaption></figure>"
            )
        parts.append(
            f"<details><summary>{html.escape(folder)} ({len(members)})</summary>"
            f'<div class="files">{"".join(cards)}</div></details>'
        )
    parts.append("</body></html>")
    path.write_text("\n".join(parts), encoding="utf-8")


def _device(path: Path) -> int:
    while not path.exists():
        path = path.parent
    return path.stat().st_dev


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths", nargs="+", type=Path, help=f"{LIBRARY_SUFFIX} libraries or folders with them"
    )
    parser.add_argument(
        "--album", type=Path, help=f"destination folder (default: {ALBUM_NAME} next to $PHOTO_ROOT)"
    )
    parser.add_argument("--apply", action="store_true", help="move the files (default: dry-run)")
    parser.add_argument(
        "--log", type=Path, help="new TSV log (default: logs/album-<timestamp>.tsv)"
    )
    args = parser.parse_args(argv)

    album = args.album
    if album is None:
        if not os.environ.get("PHOTO_ROOT"):
            parser.error("no --album given and PHOTO_ROOT is not set")
        # Next to PHOTO_ROOT, not inside: that folder is emptied after each import.
        album = Path(os.environ["PHOTO_ROOT"]).resolve().parent / ALBUM_NAME
    album = album.resolve()
    if any(p.name.endswith(LIBRARY_SUFFIXES) for p in (album, *album.parents)):
        parser.error("the album cannot be inside a library")
    libraries: list[Path] = []
    for path in args.paths:
        found = find_libraries(path.resolve(), LIBRARY_SUFFIXES)
        if not found:
            parser.error(f"no {LIBRARY_SUFFIX} found in {path}")
        libraries += [library for library in found if library not in libraries]
    for library in libraries:
        try:
            content_dirs(library)
        except ValueError as e:
            parser.error(str(e))
        if _device(library) != _device(album):
            parser.error(f"the album must be on the same volume as {library}")

    mode = "APPLY" if args.apply else "dry-run"
    log = args.log or Path("logs") / f"album-{datetime.now():%Y%m%d-%H%M%S}.tsv"
    originals = plan_album(libraries, album)
    edited = plan_edited(libraries, album, originals)
    items = originals + edited
    run(items, log, args.apply)
    report = log.with_suffix(".html")
    write_html_report(report, items, album, args.apply)

    for library in libraries:
        for kind, group in (("originals", originals), ("edited versions", edited)):
            own = [i for i in group if i.library == library]
            size = sum(i.size for i in own) / 1e9
            print(f"[{mode}] {library}: {len(own)} {kind}, {size:.2f} GB")
    print(f"[{mode}] dates: {dict(Counter(i.date_source for i in items))}")
    print(f"[{mode}] status: {dict(Counter(i.status.split(':')[0] for i in items))}")
    print(f"[{mode}] album: {album}\n[{mode}] log: {log}\n[{mode}] report: {report}")
    return 1 if any(i.status.startswith("error") for i in items) else 0


if __name__ == "__main__":
    sys.exit(main())
