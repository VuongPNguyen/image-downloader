# Image Downloader

Downloads images from a specified website, with manga as the default. It has a desktop GUI (`gui.py`) and a command-line tool (`download_image.py`).

## Download

Get **ImageDownloader.exe** from the [latest release](../../releases/latest) and run it. You don't need to install Python.

Windows SmartScreen may warn about an unsigned app. Click **More info → Run anyway**.

## Run from source

Requires Python 3.10+ (standard library only).

```powershell
python gui.py
python download_image.py --help
```

## Install as a library

```powershell
pip install "git+https://github.com/VuongPNguyen/image-downloader.git@v1.1.0"
```

This installs the `download_image` and `gui` modules, plus two commands: `image-downloader` (command line) and `image-downloader-gui`.

```python
from download_image import download_chapters
```

## Build the exe yourself

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

This writes the exe to `dist\ImageDownloader.exe`.

## Publish a new release

Push a version tag. GitHub Actions then builds the exe and attaches it to a new release:

```powershell
git tag v1.0.1
git push origin v1.0.1
```
