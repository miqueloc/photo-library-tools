# photo-library-tools

Tools for cleaning macOS Photos libraries (`.photoslibrary`) by working on the files directly, without the Photos app.

## What it does

**Deduplicate originals.** Finds byte-identical files inside a library's `originals/` (or `Masters/`, in libraries migrated from iPhoto) and deletes the extra copies, keeping one.

- Matches by content (SHA-256), not by name: Photos renames every import with a UUID.
- Dry-run by default. Deleting requires an explicit flag.
- `.aae` files (edit adjustments) are excluded: two identical ones can belong to different photos.

## Usage

```sh
python3 -m venv .venv && .venv/bin/pip install pytest black
cp .env.example .env   # set your PHOTO_ROOT
set -a; source .env; set +a

.venv/bin/python photo_dedup.py                          # dry-run on every library under PHOTO_ROOT
.venv/bin/python photo_dedup.py "<path>.photoslibrary"   # a single library
.venv/bin/python photo_dedup.py --apply                  # delete
.venv/bin/pytest
```

Each run writes a TSV to `logs/` with every duplicate, the kept copy and its status (`dry-run`, `deleted`, `skipped: <reason>`), plus an HTML report next to it showing each group side by side.

## Warning

Deleting from the originals folders leaves the Photos database inconsistent: Photos will show photos with missing originals. This is accepted: the library is used as file storage (opened with "Show Package Contents"), not through Photos.

## Structure of a `.photoslibrary`

```
Library.photoslibrary/
├── originals/0..F/<UUID>.<ext>   # imported originals (jpeg, heic, mov, png, aae…)
├── Masters/YYYY/MM/DD/…/<name>   # originals in libraries migrated from iPhoto
├── database/                     # Photos.sqlite: never read or modified
├── resources/                    # thumbnails and derivatives: never modified
└── …
```

Only `originals/` and `Masters/` are touched.
