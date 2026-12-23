# Status

Updated 2026-12-23.

## Done (v1)

- FAT32 and exFAT deleted entries, with deleted folders, long names and the folder filter.
- Recycle Bin and unsaved Office files on this PC.
- Search of free space for pictures, PDF and Office files.
- Structure checks, previews, recovery to another drive, and the local interface.
- App window and installer for Windows.

Tested on generated images and fixtures only. The image builders in `tests/images.py` were written alongside the readers,
so a shared misreading of a format would not show. FAT32 follows earlier scripts that worked on a real stick; exFAT
follows Microsoft's specification and has not met a real drive.

The Office registry value names (`SETTINGS` in `recovery/office.py`) come from forum posts, not from a Microsoft page. If a
custom AutoRecover folder is set and nothing from it shows up, check those first.

## Next

1. First scans of real FAT32 and exFAT drives.
2. NTFS deleted entries (reading the MFT). Needs administrator rights.
3. Previous versions (shadow copies). Needs administrator rights.

## Known limits

- A file in scattered pieces is only rebuilt when the pieces lie around files that still exist, or when exFAT kept its
  chain.
- JPEG checks notice foreign data and blank parts, but not the data of another JPEG mixed in. If another deleted file
  is known to share the space, the picture is labelled "Check by opening".
- The free-space search does not look for videos, plain text or other types.
- Files over 512 MB are recovered but not checked.
- FAT16 sticks (2 GB and smaller, old) are not supported.
- The installer is not signed, so Windows may warn about it or block it.
