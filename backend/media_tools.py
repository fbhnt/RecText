"""Optional, application-local Windows media tools. Never install system-wide."""

import hashlib
import shutil
import tempfile
import zipfile
from pathlib import Path

from .config import BASE_DIR
from .models import download_verified

TOOLS = BASE_DIR / "tools"
BUILD = "ffmpeg-9.1-essentials_build"
URL = f"https://github.com/GyanD/codexffmpeg/releases/download/9.1/{BUILD}.zip"
ARCHIVE_SIZE = 119467219
SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"


def find_tool(name: str) -> str | None:
    bundled = TOOLS / f"{name}.exe"
    if bundled.is_file() and bundled.stat().st_size:
        return str(bundled)
    system = shutil.which(bundled.name)
    if system and Path(system).is_file() and Path(system).stat().st_size:
        return system
    return None


def install_media_tools(cancel, progress):
    TOOLS.mkdir(exist_ok=True, parents=True)
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        dest = TOOLS / name
        if dest.exists() and (not dest.is_file() or not dest.stat().st_size):
            raise FileExistsError(f"请先移走无效文件：{dest}")
    archive = TOOLS / f"{BUILD}.zip"
    part = archive.with_suffix(".zip.part")
    existing = archive.exists()
    offset = part.stat().st_size if part.is_file() else 0
    remaining = 0 if existing else ARCHIVE_SIZE - (offset if offset <= ARCHIVE_SIZE else 0)
    if shutil.disk_usage(TOOLS).free < remaining + 220 * 1024**2:
        raise OSError("媒体工具目录可用空间不足")
    # An interrupted install or an offline user may already have the archive.
    if existing:
        with archive.open("rb") as stream:
            if archive.stat().st_size != ARCHIVE_SIZE or hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
                raise ValueError(f"媒体工具包校验失败，请先移走：{archive}")
        progress("FFmpeg · FFprobe", ARCHIVE_SIZE, ARCHIVE_SIZE)
    else:
        download_verified(archive, URL, ARCHIVE_SIZE, SHA256, cancel,
                          lambda n: progress("FFmpeg · FFprobe", n, ARCHIVE_SIZE))
    try:
        with tempfile.TemporaryDirectory(dir=TOOLS) as tmp, zipfile.ZipFile(archive) as bundle:
            for member, name in (("LICENSE", "FFmpeg-LICENSE.txt"), ("bin/ffprobe.exe", "ffprobe.exe"),
                                 ("bin/ffmpeg.exe", "ffmpeg.exe")):
                dest = TOOLS / name
                if dest.exists():
                    continue
                stage = Path(tmp) / name
                with bundle.open(f"{BUILD}/{member}") as source, stage.open("xb") as output:
                    shutil.copyfileobj(source, output, 1024 * 1024)
                if cancel.is_set():
                    raise InterruptedError
                stage.rename(dest)
    finally:
        if not existing:
            archive.unlink(missing_ok=True)
