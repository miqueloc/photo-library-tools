# photo-library-tools

Tools that operate on the files of macOS `.photoslibrary` libraries. See README for the purpose.

## Scope

- Only libraries with the Photos structure (`*.photoslibrary`). Loose folders and other formats are out of scope.
- Only the originals folders are read and modified: `originals/` (current Photos) and `Masters/` (Photos libraries migrated from iPhoto). Never `database/`, `resources/`, `private/`, `scopes/`, `internal/`, `external/` or any other folder.
- Exception: `photo_album.py` also moves the edited versions (Portrait mode, filters, crops) out of `resources/renders/`, into the album next to their original, with `_edited` in the name.
- `photo_album.py` moves originals into an album folder (default `photos-master-album/`, next to `$PHOTO_ROOT`). It is the only place written to outside the libraries. The original always goes to the album, even if there is an edited version. It never deletes or overwrites; `.aae` files and files already in the album stay in the library. It also accepts the old iPhoto folders (`*.migratedphotolibrary`, `*.photoslibrary_prepare`); `photo_dedup.py` does not.
- No Photos app, AppleScript or `Photos.sqlite`. Leaving the library inconsistent for Photos is accepted.

## Deletion rule (hard, non-negotiable)

A file may be deleted only if another file in the same library is identical. Identical means all of:

1. Same size in bytes.
2. Same SHA-256. Not MD5: it has known collisions, and here a false positive deletes a photo. No perceptual hashes: they detect similar images, not copies.
3. Full byte-by-byte comparison right before deleting.

Also:

- Only within the same library: a copy in another library does not count.
- Excluded: `.aae` (two identical sidecars can belong to different photos), empty files and symlinks.
- The last copy of a group is never deleted: exactly one is kept, the one with the lexicographically smallest path (deterministic).
- No "similar" files: the same photo recompressed, resized or with different metadata is not a duplicate and is not touched.
- Dry-run by default: report only. Deleting requires an explicit flag (`--apply`) and writes a log with every deleted file, its hash and the kept copy.
- If a file changes or disappears between scan and deletion, it is skipped.

## Stack

- Python 3, standard library only unless justified. Type hints, `black`.
- Tests with `pytest` on fake libraries built in `tmp_path`. Never tests against the real disk.

## Real data

- Local paths live in `.env` (not versioned; template in `.env.example`). `PHOTO_ROOT` is the folder containing the libraries.
- Against real data, dry-run only unless the user explicitly confirms.
