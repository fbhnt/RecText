from __future__ import annotations

import logging
import tempfile
from itertools import count
from pathlib import Path

logger = logging.getLogger("rectext.storage")


def write_text_atomic(path: Path, content: str) -> None:
    """Replace a known destination only after a complete write on the same volume."""
    stream = tempfile.NamedTemporaryFile(
        dir=path.parent, suffix=".tmp", delete=False, mode="w", encoding="utf-8",
    )
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(content)
        tmp.replace(path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def export_unique(directory: Path, stem: str, extension: str, content: str) -> Path:
    """Claim the name exclusively, including against other concurrent exports."""
    directory.mkdir(parents=True, exist_ok=True)
    for i in count(1):
        suffix = "" if i == 1 else f"_{i}"
        path = directory / f"{stem}{suffix}{extension}"
        try:
            stream = path.open("x", encoding="utf-8")
        except FileExistsError:
            continue
        try:
            with stream:
                stream.write(content)
        except Exception:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not clean up partial export %s", path, exc_info=True)
            raise
        return path
