# SnapScale

Fast Windows desktop image converter and resizer built with Python, PyQt6 and Pillow.
Drop a batch of images into the window, pick a format and a scale, and get converted
copies next to the originals or in a folder of your choice. Source files are never modified.

![SnapScale main window](screenshots/snapscale-queue.png)

![Conversion finished](screenshots/snapscale-done.png)

## Features

- **Batch queue with drag & drop** — add files, folders, or drop them onto the list.
  Subfolders are included optionally.
- **Output formats:** JPG, PNG, WEBP, BMP, TIFF, GIF, ICO, TGA, AVIF, HEIC*.
- **Resize:** 100 %, 80 %, 60 % or 40 % of the original size, LANCZOS resampling.
- **Quality control** for lossy formats (JPG, WEBP, HEIC, AVIF) with presets.
- **Ready-made presets:** "Web / messenger", "Thumbnail", "High quality".
- **EXIF orientation** is applied before conversion, so portrait photos stay upright.
- **Transparency** is preserved for formats that support it and flattened onto white
  for JPG/BMP.
- **Never overwrites** existing files: the output name gets a `_converted` suffix and a
  counter if needed (`photo_converted.jpg`, `photo_converted_1.jpg`, …).
- **Error report:** failed files are listed in a copyable log, the batch continues.
- **Single instance:** opening another image from Explorer forwards it to the running window.
- **Autostart with Windows** (optional, per-user registry entry).

\* HEIC requires the optional `pillow-heif` package. AVIF support depends on the Pillow
build; install `pillow-avif-plugin` if your Pillow cannot write AVIF.

## Screenshots

The interface is currently in Russian; English screenshots are not provided to avoid
mock-ups.

## Requirements

- Windows 10 or 11, x64;
- for the portable build: nothing else, Python is bundled;
- for running from sources: Python 3.12, PyQt6, Pillow.

## Installation

1. Download `SnapScale-0.4.0-windows-x64.zip` from the
   [Releases](https://github.com/skysmoker/SnapScale/releases) page.
2. Extract the archive to any folder.
3. Run `SnapScale.exe`.

No installer is required and no administrator rights are needed.

## Run from source

```powershell
git clone https://github.com/skysmoker/SnapScale.git
cd SnapScale
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## Usage

1. Add images with **Добавить файлы…**, a whole folder with **Добавить папку…**, or drag
   them into the queue.
2. Select a preset or choose the format, quality and scale manually.
3. Choose where to save: next to the source file or into a custom folder.
4. Press **Конвертировать**. Progress and a per-batch summary appear below the queue.
5. Use **Открыть папку** to open the output directory, or copy the error log if some files
   failed.

## Supported formats

| Direction | Formats |
|---|---|
| Input | JPG, JPEG, PNG, WEBP, BMP, TIF, TIFF, GIF, ICO, HEIC/HEIF*, AVIF, TGA |
| Output | JPG, PNG, WEBP, BMP, TIFF, GIF, ICO, TGA, AVIF, HEIC* |

\* requires the optional packages mentioned above.

Animated GIF and multi-page TIFF are saved as a single frame.

## Tech stack

- Python 3.12
- PyQt6 — interface
- Pillow — image processing
- PyInstaller — portable build
- Windows MSIX packaging script in `msix/` (self-signed development certificate)

## Project structure

```
SnapScale/
├── main.py               # entry point, single-instance handling
├── app/
│   ├── ui.py             # main window, queue, drag & drop, conversion worker
│   ├── converter.py      # resize, EXIF orientation, alpha handling, saving
│   ├── formats.py        # format specifications and optional codecs
│   ├── logger.py         # logging to %LOCALAPPDATA%\SnapScale\snapscale.log
│   ├── paths.py          # resource paths for source and frozen builds
│   ├── autostart.py      # per-user autostart registry entry
│   └── version.py        # application version
├── assets/               # icon and dropdown arrow
├── msix/                 # AppxManifest and packaging script
├── tests/                # unit tests for the converter
└── requirements.txt
```

## Building a portable build

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --windowed --onedir `
  --name SnapScale --icon "assets\snapscale.ico" --add-data "assets;assets" main.py
```

The result is placed in `dist\SnapScale`. Distribute the whole folder, not a single
`.exe` — the executable needs the `_internal` directory.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_converter -v
```

## Author

Created by [Ivan Cherkez (@SkySmoker)](https://t.me/SkySmoker).

## License

Distributed under the MIT License. See [LICENSE](LICENSE).

