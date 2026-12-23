# File recovery

Gets back deleted files from USB sticks and memory cards, and lost files from your own PC. For 64-bit Windows 11. It
should also run on Windows 10, but nobody has tested that yet.

It only reads the drive, never writes to it. It checks each file's contents before calling it good, and everything stays
on your PC.

![The results of a scan: a list of files, each with its condition, and a preview of the selected picture](docs/images/results-light.png)

*Made-up drives and files. There is also a [dark version](docs/images/results-dark.png), which follows your Windows
setting.*

## If you have just lost a file

1. **Stop using the drive it was on.** Don't save, copy or install anything on it. Every new file can overwrite the lost
   one. If Windows offers to format or repair the drive, choose Cancel.
2. Unplug a USB stick or memory card and put it aside until you are ready to scan.
3. Save what the tool finds to **another** drive.

## Install

There are two ways to run it. Both give you the same tool.

### With the installer

1. Download `FileRecovery-<version>-setup.exe` from the
   [latest release](https://github.com/mmanisaligil/file-recovery/releases/latest).
2. Run it. It installs for your user only and doesn't ask for administrator rights.
3. Open **File Recovery** from the Start menu.

The app brings its own copy of Python and doesn't change one you already have. It also needs Microsoft Edge WebView2,
which Windows 11 includes. If that is missing, the installer downloads it from Microsoft.

**Windows may warn you about the installer, because it isn't signed.** Signing needs a paid certificate, and this is a
free tool. What you may see:

- *Windows protected your PC* (SmartScreen): choose **More info**, then **Run anyway**.
- *Smart App Control blocked an app*: Windows 11 has no exception for a single app. Run the tool from its source instead.

You can check that your download is the file that was published. Each release has a `.sha256` file with its checksum.
Compare that with what this PowerShell command prints:

```powershell
Get-FileHash .\FileRecovery-*-setup.exe
```

### From the source

You need [Python](https://www.python.org/downloads/) 3.12 or newer. There are no packages to install.

1. Download the source (**Code**, then **Download ZIP**) and unpack it, or clone this repository.
2. Double-click `start.cmd`. The page opens in your browser at <http://127.0.0.1:3960>.
3. Keep the black window open while you work. Close it to stop.

## Use

1. Type the drive or folder the file was in, for example `D:\Scans`, or click a drive. The folder may be deleted too.
2. Choose the kinds of file and press **Scan**. You can stop at any time and keep what was found so far.
3. Click a file to preview it. Tick the files you want.
4. Choose a folder on another drive and press **Recover**. Existing files are never overwritten.

You can also type the path of a drive image, such as `E:\stick.img`. If a drive is failing, make an image of it with
another program first, and scan that.

Each file gets one of these labels, before and after saving:

| Label | Meaning |
|---|---|
| Opens correctly | The contents were read from start to end and are complete. |
| Check by opening | It looks complete, but this type can't be fully checked. Open it and see. |
| Damaged or incomplete | Part of it is overwritten, missing or unreadable. You may still get some of it back. |
| Contents gone | Overwritten or wiped. The tool can't bring it back. |

## What it can and can't get back

| Where | What it finds |
|---|---|
| USB sticks and memory cards (FAT32, exFAT) | Deleted files with their names and folders, also from deleted folders |
| The same, with "Also search free space" | Pictures, PDF and Office files that no folder lists any more, for example after a quick format |
| This PC (usually C:) | Files in the Recycle Bin, and the copies Office keeps of unsaved Word, Excel and PowerPoint files |
| Other NTFS drives | Files in the Recycle Bin only |

Good to know:

- On FAT32, a short name such as `IMAGE.PDF` comes back as `_MAGE.PDF`, because deleting erases its first letter.
- The free-space search finds jpg, png, gif, bmp, tiff, webp, heic, PDF and Office files. Their names and folders are
  lost. It always covers the whole drive and reads all the free space, so a large stick takes a while.

It can't recover:

- **Overwritten files.** No program can.
- **Files that were scattered over the drive in pieces**, when the drive no longer says where the pieces are. They are
  shown as damaged.
- **Files on an NTFS drive that are no longer in the Recycle Bin**, and previous versions. Neither is built yet. Most SSDs
  also clear deleted data soon after deletion, so those files are often gone for good.
- **Anything on FAT16 drives, network drives and locked BitLocker drives.**

### How well tested it is

The automated tests use drive images and folders that the project generates itself. The method for FAT32 comes from an
earlier script that recovered a file from a real USB stick. **This version has not been used on a real drive yet**, neither
FAT32 nor exFAT. It never writes to the drive it scans. If it misses a file, another program may still find it.

Please [report](https://github.com/mmanisaligil/file-recovery/issues) what worked and what didn't. Leave out file names
and contents that are private.

## Privacy and safety

- **The scanned drive is only ever read.** When you recover deleted files from a stick or card, the tool refuses to save
  them on that same drive.
- **Your files stay on your PC.** The tool's own code makes no internet connections, and its page answers only to this
  PC. The installed app shows that page with WebView2, the engine of Microsoft Edge, which may contact Microsoft by itself.
- **Results stay in memory** and are gone when you close it. File names and contents are never logged.
- **You can keep folders private.** In your user folder, make a folder `.file-recovery` and in it a text file
  `private-folders.txt`, with one full path per line, such as `D:\Private`. Then start the tool again. It never looks in
  those folders or saves to them, and hides Recycle Bin items that came from them. Unsaved Office copies are the
  exception: they don't say where the document was, so one from a private folder can still show up.

## If something goes wrong

- **Windows refuses access to the drive:** close programs that use it and try again. If that doesn't help, right-click
  File Recovery or `start.cmd` and choose **Run as administrator**.
- **Port 3960 is in use** (source only): run `start.cmd --port 3961`.
- **To remove it:** uninstall File Recovery in Windows Settings, or delete the source folder. Your recovered files stay.

## Work on the code

The tool is Python with the standard library only, and a page of plain HTML, CSS and JavaScript. The installed app is a
small [Tauri 2](https://v2.tauri.app/) window around the same code.

Run the tests:

```powershell
python -m unittest
```

Try the interface on made-up drives, without touching a real one:

```powershell
python -m tests.demo
```

Build the installer. This needs Python, [Rust](https://rustup.rs/), [Node.js](https://nodejs.org/) and the C++ build tools
of Visual Studio:

```powershell
npm ci
```

```powershell
npm run build
```

The result is in `src-tauri\target\release\bundle\nsis`. The build downloads Python from python.org and checks it against
the published checksum.

[AGENTS.md](AGENTS.md) maps the code and lists the rules that every change keeps. [docs/STATUS.md](docs/STATUS.md) says
what is done and what is next.

## Licence

Copyright © 2026 Melih Manisaligil. Licensed under the [GNU General Public License, version 3](LICENSE): you may use,
change and share it. If you share a changed version, share its source under the same licence. It comes without any
warranty.

The installer also contains Python and a number of Rust packages, each under its own licence. The texts are in the
`runtime` folder of the installed app.
