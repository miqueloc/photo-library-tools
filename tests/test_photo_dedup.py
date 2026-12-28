from pathlib import Path

import pytest

from photo_dedup import apply_deletions, find_libraries, main, scan_library, write_html_report

PHOTO = b"\xff\xd8 jpeg bytes " * 100
OTHER = b"\xff\xd8 other imgs " * 100  # same length as PHOTO, different content


def make_library(root: Path, name: str = "Lib.photoslibrary") -> Path:
    lib = root / name
    for sub in ("originals", "database", "resources"):
        (lib / sub).mkdir(parents=True)
    return lib


def put(lib: Path, rel: str, content: bytes) -> Path:
    path = lib / "originals" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def files_in(lib: Path) -> set[str]:
    return {str(p.relative_to(lib)) for p in lib.rglob("*") if p.is_file()}


# Main path


def test_identical_files_with_different_names_keep_exactly_one(tmp_path):
    lib = make_library(tmp_path)
    a = put(lib, "0/AAA.jpeg", PHOTO)
    b = put(lib, "4/BBB.jpeg", PHOTO)
    c = put(lib, "9/CCC.jpeg", PHOTO)

    groups = scan_library(lib)
    result = apply_deletions(lib, groups)

    assert a.exists() and not b.exists() and not c.exists()
    assert len(result.deleted) == 2 and not result.skipped


def test_dry_run_deletes_nothing_and_logs(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    put(lib, "1/B.jpeg", PHOTO)
    before = files_in(lib)
    log = tmp_path / "log.tsv"

    assert main([str(lib), "--log", str(log)]) == 0

    assert files_in(lib) == before
    rows = log.read_text().splitlines()
    assert len(rows) == 2 and rows[1].endswith("dry-run")


def test_apply_via_cli_deletes_and_logs(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    put(lib, "1/B.jpeg", PHOTO)
    log = tmp_path / "log.tsv"

    main([str(lib), "--apply", "--log", str(log)])

    assert files_in(lib) == {"originals/0/A.jpeg"}
    assert log.read_text().splitlines()[1].endswith("deleted")


# Never treated as duplicates


def test_same_size_different_content_is_not_duplicate(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    put(lib, "1/B.jpeg", OTHER)

    assert scan_library(lib) == []


def test_same_name_different_content_is_not_duplicate(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/IMG_0001.jpeg", PHOTO)
    put(lib, "1/IMG_0001.jpeg", PHOTO + b"x")

    assert scan_library(lib) == []


def test_aae_sidecars_are_never_deduplicated(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.aae", b"<plist>crop</plist>")
    put(lib, "1/B.aae", b"<plist>crop</plist>")

    assert scan_library(lib) == []


def test_empty_files_are_ignored(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", b"")
    put(lib, "1/B.jpeg", b"")

    assert scan_library(lib) == []


def test_symlinks_are_ignored(tmp_path):
    lib = make_library(tmp_path)
    real = put(lib, "0/A.jpeg", PHOTO)
    (lib / "originals/1").mkdir()
    (lib / "originals/1/link.jpeg").symlink_to(real)

    assert scan_library(lib) == []


def test_files_outside_originals_are_untouched(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    (lib / "resources/thumb.jpeg").write_bytes(PHOTO)
    (lib / "database/copy.jpeg").write_bytes(PHOTO)

    assert scan_library(lib) == []


def test_copies_in_different_libraries_are_not_duplicates(tmp_path):
    lib1 = make_library(tmp_path, "One.photoslibrary")
    lib2 = make_library(tmp_path, "Two.photoslibrary")
    put(lib1, "0/A.jpeg", PHOTO)
    put(lib2, "0/A.jpeg", PHOTO)

    main([str(tmp_path), "--apply", "--log", str(tmp_path / "log.tsv")])

    assert (lib1 / "originals/0/A.jpeg").exists()
    assert (lib2 / "originals/0/A.jpeg").exists()


# Changes between scan and delete


def test_duplicate_modified_after_scan_is_skipped(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    b = put(lib, "1/B.jpeg", PHOTO)
    groups = scan_library(lib)
    b.write_bytes(OTHER)  # same size, different content

    result = apply_deletions(lib, groups)

    assert b.exists() and not result.deleted
    assert "content differs" in result.skipped[0][2]


def test_kept_copy_missing_at_apply_skips_deletion(tmp_path):
    lib = make_library(tmp_path)
    a = put(lib, "0/A.jpeg", PHOTO)
    b = put(lib, "1/B.jpeg", PHOTO)
    groups = scan_library(lib)
    a.unlink()

    result = apply_deletions(lib, groups)

    assert b.exists() and not result.deleted


def test_kept_copy_resized_after_scan_skips_deletion(tmp_path):
    lib = make_library(tmp_path)
    a = put(lib, "0/A.jpeg", PHOTO)
    b = put(lib, "1/B.jpeg", PHOTO)
    groups = scan_library(lib)
    a.write_bytes(PHOTO + b"more")

    result = apply_deletions(lib, groups)

    assert b.exists() and "size changed" in result.skipped[0][2]


def test_second_apply_finds_nothing(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    put(lib, "1/B.jpeg", PHOTO)
    apply_deletions(lib, scan_library(lib))

    assert scan_library(lib) == []


# Inputs


def test_folder_without_originals_is_rejected(tmp_path):
    fake = tmp_path / "Fake.photoslibrary"
    fake.mkdir()

    with pytest.raises(ValueError):
        scan_library(fake)


def test_find_libraries_does_not_descend_into_libraries(tmp_path):
    lib = make_library(tmp_path / "2023")
    make_library(lib / "originals", "Nested.photoslibrary")
    (tmp_path / "loose").mkdir()

    assert find_libraries(tmp_path) == [lib]


def test_no_libraries_found_returns_error(tmp_path):
    assert main([str(tmp_path)]) == 1


# HTML report


def test_dry_run_writes_html_report_with_kept_and_duplicate(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    put(lib, "1/B.jpeg", PHOTO)
    log = tmp_path / "log.tsv"

    main([str(lib), "--log", str(log)])

    report = (tmp_path / "log.html").read_text()
    assert report.index("originals/0/A.jpeg") < report.index("originals/1/B.jpeg")
    assert 'class="keep"' in report and 'class="delete"' in report
    assert (lib / "originals/0/A.jpeg").resolve().as_uri() in report


def test_apply_writes_html_report_with_final_status(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    put(lib, "1/B.jpeg", PHOTO)

    main([str(lib), "--apply", "--log", str(tmp_path / "log.tsv")])

    report = (tmp_path / "log.html").read_text()
    assert "Duplicate report (apply)" in report
    assert 'class="deleted"' in report and 'class="delete"' not in report


def test_html_report_shows_skipped_copies_with_reason(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/A.jpeg", PHOTO)
    b = put(lib, "1/B.jpeg", PHOTO)
    groups = scan_library(lib)
    b.write_bytes(OTHER)
    result = apply_deletions(lib, groups)

    write_html_report(tmp_path / "r.html", [(lib, groups, result)], applied=True)

    report = (tmp_path / "r.html").read_text()
    assert 'class="skipped"' in report and "content differs" in report


def test_html_report_escapes_file_names(tmp_path):
    lib = make_library(tmp_path)
    put(lib, "0/<b>&.jpeg", PHOTO)
    put(lib, "1/x.jpeg", PHOTO)

    main([str(lib), "--log", str(tmp_path / "log.tsv")])

    report = (tmp_path / "log.html").read_text()
    assert "<b>&.jpeg" not in report and "&lt;b&gt;&amp;.jpeg" in report


def test_library_without_originals_folders_is_skipped_and_others_still_processed(tmp_path, capsys):
    broken = tmp_path / "Broken.photoslibrary"
    (broken / "database").mkdir(parents=True)
    lib = make_library(tmp_path, "New.photoslibrary")
    put(lib, "0/A.jpeg", PHOTO)
    put(lib, "1/B.jpeg", PHOTO)

    assert main([str(tmp_path), "--apply", "--log", str(tmp_path / "log.tsv")]) == 0

    assert files_in(lib) == {"originals/0/A.jpeg"}
    assert "skipped" in capsys.readouterr().err


def test_log_identifies_libraries_with_the_same_name(tmp_path):
    for parent in ("2022", "2023"):
        lib = make_library(tmp_path / parent, "Photos Library.photoslibrary")
        put(lib, "0/A.jpeg", PHOTO)
        put(lib, "1/B.jpeg", PHOTO)
    log = tmp_path / "log.tsv"

    main([str(tmp_path), "--log", str(log)])

    libraries = {row.split("\t")[0] for row in log.read_text().splitlines()[1:]}
    assert len(libraries) == 2


# Masters/ (Photos libraries migrated from iPhoto)


def put_master(lib: Path, rel: str, content: bytes) -> Path:
    path = lib / "Masters" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_masters_duplicates_are_deleted(tmp_path):
    lib = tmp_path / "Old.photoslibrary"
    a = put_master(lib, "2016/02/07/20160207-184729/IMG_2440.JPG", PHOTO)
    b = put_master(lib, "2016/02/07/20160207-190000/IMG_2440.JPG", PHOTO)

    result = apply_deletions(lib, scan_library(lib))

    assert a.exists() and not b.exists() and len(result.deleted) == 1


def test_duplicates_across_originals_and_masters_in_one_library(tmp_path):
    lib = make_library(tmp_path)
    a = put(lib, "0/A.jpeg", PHOTO)
    m = put_master(lib, "2016/01/01/x/IMG.JPG", PHOTO)

    groups = scan_library(lib)

    assert len(groups) == 1 and {groups[0].keep, *groups[0].duplicates} == {a, m}


def test_masters_different_content_same_name_is_not_duplicate(tmp_path):
    lib = tmp_path / "Old.photoslibrary"
    put_master(lib, "2016/01/01/a/IMG_0001.JPG", PHOTO)
    put_master(lib, "2017/01/01/b/IMG_0001.JPG", OTHER)

    assert scan_library(lib) == []


def test_old_iphoto_folders_are_never_deduplicated(tmp_path):
    make_library(tmp_path, "Old.migratedphotolibrary")
    make_library(tmp_path, "Old.photoslibrary_prepare")
    assert find_libraries(tmp_path) == []
