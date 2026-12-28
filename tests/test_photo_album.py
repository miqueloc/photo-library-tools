from __future__ import annotations

import csv
import os
import struct
from datetime import datetime
from pathlib import Path

import pytest

import photo_album
from photo_album import main


def jpeg(date: str | None, body: bytes = b"") -> bytes:
    if date is None:
        return b"\xff\xd8\xff\xda" + body
    tiff = b"II*\0" + struct.pack("<I", 8)
    tiff += struct.pack("<HHHIII", 1, 0x8769, 4, 1, 26, 0)
    tiff += struct.pack("<HHHIII", 1, 0x9003, 2, 20, 44, 0)
    tiff += date.encode() + b"\0"
    data = b"Exif\0\0" + tiff
    return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(data) + 2) + data + b"\xff\xda" + body


def mov(payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), b"moov") + payload


def add(library: Path, rel: str, content: bytes, mtime: str = "2020-01-01") -> Path:
    path = library / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    stamp = datetime.fromisoformat(mtime).timestamp()
    os.utime(path, (stamp, stamp))
    return path


@pytest.fixture
def library(tmp_path: Path) -> Path:
    lib = tmp_path / "A.photoslibrary"
    (lib / "originals").mkdir(parents=True)
    return lib


@pytest.fixture
def album(tmp_path: Path) -> Path:
    return tmp_path / "album"


def album_files(album: Path) -> list[str]:
    return sorted(str(p.relative_to(album)) for p in album.rglob("*") if p.is_file())


def run_tool(tmp_path: Path, album: Path, *args: object, log: str = "log.tsv") -> int:
    return main([*map(str, args), "--album", str(album), "--log", str(tmp_path / log)])


def test_dry_run_moves_nothing(tmp_path: Path, library: Path, album: Path) -> None:
    photo = add(library, "originals/0/U.jpeg", jpeg("2024:06:15 18:30:12"))
    assert run_tool(tmp_path, album, library) == 0
    assert photo.exists()
    assert not album.exists()
    assert (tmp_path / "log.html").exists()


def test_apply_moves_by_capture_date_and_logs(tmp_path: Path, library: Path, album: Path) -> None:
    content = jpeg("2024:06:15 18:30:12")
    photo = add(library, "originals/0/U.jpeg", content)
    assert run_tool(tmp_path, album, library, "--apply") == 0
    dest = album / "2024/06/2024-15-06_U.jpeg"
    assert dest.read_bytes() == content
    assert not photo.exists()
    with (tmp_path / "log.tsv").open(newline="") as f:
        (row,) = csv.DictReader(f, delimiter="\t")
    assert (row["source"], row["destination"], row["status"]) == (str(photo), str(dest), "moved")


def test_live_photo_video_follows_the_photo(tmp_path: Path, library: Path, album: Path) -> None:
    add(library, "originals/0/U.jpeg", jpeg("2024:06:30 23:59:59"))
    add(library, "originals/0/U_3.mov", mov(b"2024-07-01T00:00:01+0200"))
    run_tool(tmp_path, album, library, "--apply")
    assert album_files(album) == ["2024/06/2024-30-06_U.jpeg", "2024/06/2024-30-06_U_3.mov"]


def test_video_dates(tmp_path: Path, library: Path, album: Path) -> None:
    noon = datetime(2024, 3, 5, 12).timestamp()
    seconds = int(noon - datetime.fromisoformat("1904-01-01T00:00:00+00:00").timestamp())
    add(library, "originals/0/A.mov", mov(b"2024-02-03T10:00:00+0100"))
    add(library, "originals/0/B.mp4", mov(b"mvhd\0\0\0\0" + struct.pack(">I", seconds)))
    run_tool(tmp_path, album, library, "--apply")
    assert album_files(album) == ["2024/02/2024-03-02_A.mov", "2024/03/2024-05-03_B.mp4"]


@pytest.mark.parametrize(
    "content",
    [jpeg(None), jpeg("0000:00:00 00:00:00"), jpeg("1970:01:01 00:00:00"), b"\xff\xd8\xff\xe1"],
)
def test_without_valid_metadata_uses_modification_time(
    tmp_path: Path, library: Path, album: Path, content: bytes
) -> None:
    add(library, "originals/0/U.jpeg", content, mtime="2021-05-04")
    run_tool(tmp_path, album, library, "--apply")
    assert album_files(album) == ["2021/05/2021-04-05_U.jpeg"]
    assert "\tmtime\t" in (tmp_path / "log.tsv").read_text()


def test_no_usable_date_goes_to_unknown(tmp_path: Path, library: Path, album: Path) -> None:
    add(library, "originals/0/U.jpeg", jpeg(None), mtime="1980-01-01")
    run_tool(tmp_path, album, library, "--apply")
    assert album_files(album) == ["unknown-date/U.jpeg"]


def test_name_collision_never_overwrites(tmp_path: Path, library: Path, album: Path) -> None:
    date = "2024:06:15 10:00:00"
    add(library, "Masters/1/IMG_1.JPG", jpeg(date, b"one"))
    add(library, "Masters/2/IMG_1.JPG", jpeg(date, b"two"))
    add(library, "Masters/2/IMG_1.MOV", mov(b"video"))
    run_tool(tmp_path, album, library, "--apply")
    month = album / "2024/06"
    assert (month / "2024-15-06_IMG_1.JPG").read_bytes().endswith(b"one")
    assert (month / "2024-15-06_IMG_1_2.JPG").read_bytes().endswith(b"two")
    assert (month / "2024-15-06_IMG_1_2.MOV").exists()


def test_identical_file_is_left_in_its_library(tmp_path: Path, library: Path, album: Path) -> None:
    content = jpeg("2024:06:15 10:00:00")
    add(library, "originals/0/U.jpeg", content)
    run_tool(tmp_path, album, library, "--apply")
    other = tmp_path / "B.photoslibrary"
    copy = add(other, "originals/0/V.jpeg", content)
    run_tool(tmp_path, album, other, "--apply", log="second.tsv")
    assert album_files(album) == ["2024/06/2024-15-06_U.jpeg"]
    assert copy.exists()


def test_leaves_sidecars_and_other_folders(tmp_path: Path, library: Path, album: Path) -> None:
    kept = [
        add(library, "originals/0/U_5.aae", b"edits"),
        add(library, "resources/thumb.jpeg", jpeg(None)),
    ]
    run_tool(tmp_path, album, library, "--apply")
    assert album_files(album) == []
    assert all(p.exists() for p in kept)


def test_destination_created_after_scan_is_not_overwritten(
    tmp_path: Path, library: Path, album: Path
) -> None:
    photo = add(library, "originals/0/U.jpeg", jpeg("2024:06:15 10:00:00"))
    items = photo_album.plan_album([library], album)
    dest = add(album, "2024/06/2024-15-06_U.jpeg", b"other")
    photo_album.run(items, tmp_path / "log.tsv", apply=True)
    assert dest.read_bytes() == b"other"
    assert photo.exists()
    assert items[0].status == "skipped: destination exists"


def test_rejects_album_on_another_volume(
    tmp_path: Path, library: Path, album: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = add(library, "originals/0/U.jpeg", jpeg(None))
    monkeypatch.setattr(photo_album, "_device", lambda p: hash(p))
    with pytest.raises(SystemExit):
        run_tool(tmp_path, album, library, "--apply")
    assert photo.exists()


@pytest.mark.parametrize("name", ["Old.migratedphotolibrary", "Old.photoslibrary_prepare"])
def test_old_iphoto_folders_are_moved(tmp_path: Path, album: Path, name: str) -> None:
    add(tmp_path / "root" / name, "Masters/2012/01/02/x/IMG_1.JPG", jpeg("2012:01:02 10:00:00"))
    run_tool(tmp_path, album, tmp_path / "root", "--apply")
    assert album_files(album) == ["2012/01/2012-02-01_IMG_1.JPG"]


def test_hard_linked_file_is_moved_once(tmp_path: Path, library: Path, album: Path) -> None:
    photo = add(library, "Masters/1/IMG_1.JPG", jpeg("2012:01:02 10:00:00"))
    link = tmp_path / "Old.migratedphotolibrary/Masters/1/IMG_1.JPG"
    link.parent.mkdir(parents=True)
    os.link(photo, link)
    run_tool(tmp_path, album, library, link.parents[2], "--apply")
    assert album_files(album) == ["2012/01/2012-02-01_IMG_1.JPG"]
    assert not photo.exists() and link.exists()


def test_default_album_is_next_to_photo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "imports"
    add(root / "A.photoslibrary", "originals/0/U.jpeg", jpeg("2024:06:15 10:00:00"))
    monkeypatch.setenv("PHOTO_ROOT", str(root))
    assert main([str(root), "--apply", "--log", str(tmp_path / "log.tsv")]) == 0
    assert album_files(tmp_path / "photos-master-album") == ["2024/06/2024-15-06_U.jpeg"]


U1 = "0015E895-2A77-4FD0-949E-1DFFF02D6CE1"
U2 = "006C6F20-E8C4-4DD9-AD5C-610C9BD08118"


def edited_files(album: Path) -> list[str]:
    return [f for f in album_files(album) if "_edited" in f]


def test_edited_version_goes_next_to_the_original(
    tmp_path: Path, library: Path, album: Path
) -> None:
    original = jpeg("2024:06:15 10:00:00", b"original")
    add(library, f"originals/0/{U1}.jpeg", original)
    add(library, f"originals/0/{U1}_3.mov", mov(b"live"))
    add(library, f"resources/renders/0/{U1}_1_201_a.jpeg", b"portrait")
    add(library, f"resources/renders/0/{U1}_2_100_a.mov", b"portrait video")
    plist = add(library, f"resources/renders/0/{U1}.plist", b"adjustments")
    assert run_tool(tmp_path, album, library, "--apply") == 0
    name = f"2024/06/2024-15-06_{U1}"
    assert (album / f"{name}.jpeg").read_bytes() == original
    assert album_files(album) == [
        f"{name}.jpeg",
        f"{name}_3.mov",
        f"{name}_edited.jpeg",
        f"{name}_edited.mov",
    ]
    assert plist.exists()


def test_edited_version_finds_original_moved_in_an_earlier_run(
    tmp_path: Path, library: Path, album: Path
) -> None:
    add(library, f"originals/0/{U1}.jpeg", jpeg("2024:06:15 10:00:00"))
    run_tool(tmp_path, album, library, "--apply")
    for n, content in enumerate((b"portrait", b"other")):
        add(library, f"resources/renders/0/{U1}_1_201_a.jpeg", content)
        run_tool(tmp_path, album, library, "--apply", log=f"edited{n}.tsv")
    name = f"2024/06/2024-15-06_{U1}_edited"
    assert edited_files(album) == [f"{name}.jpeg", f"{name}_2.jpeg"]


def test_edited_version_of_a_duplicate_and_without_original(
    tmp_path: Path, library: Path, album: Path
) -> None:
    content = jpeg("2024:06:15 10:00:00")
    add(library, f"originals/0/{U1}.jpeg", content)
    add(library, f"originals/0/{U2}.jpeg", content)
    add(library, f"resources/renders/0/{U1}_1_201_a.jpeg", b"one")
    add(library, f"resources/renders/0/{U2}_1_201_a.jpeg", b"two")
    add(library, "resources/renders/0/orphan.jpeg", b"three", mtime="2021-05-04")
    run_tool(tmp_path, album, library, "--apply")
    assert edited_files(album) == [
        "2021/05/2021-04-05_orphan_edited.jpeg",
        f"2024/06/2024-15-06_{U1}_edited.jpeg",
        f"2024/06/2024-15-06_{U1}_edited_2.jpeg",
    ]
