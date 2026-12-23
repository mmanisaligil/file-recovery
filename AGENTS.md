# File recovery: map and rules

A tool for one person at a time, on Windows. Python standard library only, plain HTML/CSS/JS. It runs from source without
a build step; the installer wraps the same code in a Tauri window.

## Commands

- Start: `start.cmd` (port 3960). Tests: `python -m unittest` from this folder, about 10 seconds.
- Try the interface safely: `python -m tests.demo`. It serves made-up drives U: to Y: and a fixture C:.
- Installer: `npm ci`, then `npm run build`. Pushing a tag `v<version>` makes a draft release on GitHub. The version is
  in `package.json` and `src-tauri/Cargo.toml`.

## Map

| Path | What it does |
|---|---|
| `recovery/source.py` | Read-only, aligned access to a volume or image; `Content` = the bytes of one found file |
| `recovery/volume.py` | Shared by both file systems: tries every place and layout a deleted file may have had, and judges each |
| `recovery/fat32.py`, `exfat.py` | Walk folders and yield deleted entries |
| `recovery/carve.py` | Search of free space by file signature |
| `recovery/checks.py` | Structure checks per file type. Decides the label a person sees |
| `recovery/recyclebin.py`, `office.py` | Sources on the PC that need no admin rights |
| `recovery/private.py` | The private folder rule and the person's own list. Every source goes through it |
| `recovery/scan.py` | Parses what was typed, picks the sources (`plan`), runs them, holds the results |
| `recovery/save.py` | Output folder rules, copying, checking the saved copy |
| `recovery/preview.py`, `server.py`, `web/` | Previews, local server, page |
| `recovery/pick.py` | The Windows folder window, as its own process |
| `recovery/drives.py` | `Computer`: everything that touches the real PC. Tests replace it (`tests/fakes.py`) |
| `src-tauri/src/main.rs` | The app window. Starts the server with `--window` and shows its page |
| `scripts/bundle_runtime.py` | Fills `src-tauri/runtime` (not committed) with Python, `recovery/` and the licences |

A new source (NTFS deleted entries, shadow copies) is a method on `Scan` that calls `add` and `settle`, plus a flag in
`plan`. A new file system on a volume subclasses `Volume` and yields `Entry`.

## Rules

- **Never write to the source.** Open volumes and images read-only. Refuse an output folder on the scanned volume. Never
  overwrite an output file.
- **Honest labels.** `ok` only when the contents were read through. If damage could hide, use `check`. Never call a file
  good because its bytes were copied. Say when a location was inferred.
- **Private folders.** Folders listed in `~/.file-recovery/private-folders.txt` are skipped in every source, and items that
  came from them are hidden. If the list exists but can't be followed, the tool doesn't start. Agents never read, list or
  scan those folders, and never put their names in the repository.
- **Memory only.** No file names, paths or contents in logs, caches or error texts written to disk.
- **Local only.** Bind to 127.0.0.1, check Host and Origin, send previews with a fixed content type. Text from a drive
  reaches the page through `textContent`, never as HTML.
- **The app window gives the page nothing extra.** No Tauri commands and no capabilities. It opens no other site, and the
  main window saves no downloads.
- **Agents test on images and fixtures.** Never scan a real drive, Recycle Bin or Office folder, and never format or write
  to a removable drive. A person runs the real scans.
- Keep it dependency-free unless a dependency clearly earns its place.

## Facts that cost time

- FAT32 deletion erases the first letter of the short name, and Windows also zeroes the high 16 bits of the start
  cluster. A file's start is found by testing every possible high half; a folder's own `.` record settles its place.
- Where a long name exists, its checksum gives the erased first letter back.
- exFAT deletion only clears the in-use bits. The old FAT chain usually survives, so scattered files can be rebuilt.
- Renaming leaves a deleted entry behind. Those are left out, not shown as losses.
- A raw volume wants whole-sector reads and fails past its end. An image file forgives both.
- Python's embeddable package has no tkinter, so `pick.py` calls the Windows folder window directly.
- With `--window`, the server ends when its input closes. That also covers a crash of the window. Child processes get no
  input of their own, because on Windows they could hang on a pipe that the server is reading.

## Interface

One screen for someone who is worried and uses it rarely: where was it, what kind, scan, look, save. Plain words, with
clusters and offsets only under "Technical details". Results are one table; the preview sits beside it, the save bar
below. One accent for actions; label colours are separate and always come with a sign and words. Tokens are at the top
of `web/app.css`, for light and dark.
