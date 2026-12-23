"""Local model inventory, shared by startup, automatic selection and manual reloads."""

import hashlib
import json
import shutil
from pathlib import Path
from urllib.request import Request, urlopen

from .config import MODELS_DIR

MANIFEST = json.loads(Path(__file__).with_name("model_manifest.json").read_text(encoding="utf-8"))


def model_root(settings: dict) -> Path:
    return Path(settings["models_dir"]) if settings.get("models_dir") else MODELS_DIR


def prefers_amd(root: Path, settings: dict) -> bool:
    return (settings.get("backend", "auto") == "auto"
            and bool(missing_files(root, "pytorch", settings))
            and not missing_files(root, "onnx_dml", settings))


def required_files(backend: str, settings: dict) -> dict[str, list[str]]:
    names = ["FireRedASR2-AED", "FireRedLID", "FireRedVAD", "FireRedPunc"]
    if backend == "onnx_dml":
        names[:2] = ["FireRedASR2-AED-ONNX", "FireRedLID-ONNX"]
    files = {name: list(MANIFEST[name]["files"])
             for key, name in zip(("asr", "lid", "vad", "punc"), names)
             if key == "asr" or settings.get(f"enable_{key}", True)}
    if backend == "onnx_dml":
        mode = settings.get("onnx_decoder_mode", "aed")
        if mode not in ("aed", "ctc"):
            raise ValueError("AMD 解码模式必须为 AED 或 CTC")
        if mode == "ctc":
            files[names[0]].remove("decoder.int8.onnx")
        elif not settings.get("return_timestamp", True):
            files[names[0]].remove("ctc.int8.onnx")
    return files


def missing_files(root: Path, backend: str, settings: dict) -> list[str]:
    missing = []
    for folder, names in required_files(backend, settings).items():
        for name in names:
            path = root / folder / name
            if not path.is_file() or path.stat().st_size != MANIFEST[folder]["files"][name][0]:
                missing.append(f"{folder}/{name}")
    return missing


def file_info(relative: str):
    folder, name = relative.split("/", 1)
    entry = MANIFEST[folder]
    size, digest = entry["files"][name]
    return entry["base"] + name, size, digest


def download_models(root: Path, paths: list[str], cancel, progress):
    """Only publish complete, verified files. Paused transfers stay next to their target."""
    root.mkdir(parents=True, exist_ok=True)
    total = sum(file_info(path)[1] for path in paths)
    available = shutil.disk_usage(root).free
    for relative in paths:
        target = root / relative
        if target.exists():
            raise FileExistsError(f"文件已存在但大小不符，请先移走：{relative}")
        part = target.with_name(target.name + ".part")
        if part.is_file():
            available += min(part.stat().st_size, file_info(relative)[1])
    if available < total:
        raise OSError("模型目录可用空间不足")
    done = 0
    for relative in paths:
        if cancel.is_set():
            raise InterruptedError
        url, size, digest = file_info(relative)
        target = root / relative
        target.parent.mkdir(exist_ok=True, parents=True)
        download_verified(target, url, size, digest, cancel,
                          lambda count: progress(relative, done + count, total))
        done += size


def download_verified(target: Path, url: str, size: int, digest: str, cancel, progress):
    part = target.with_name(target.name + ".part")
    offset = part.stat().st_size if part.exists() else 0
    if offset > size:
        offset = 0
    if shutil.disk_usage(target.parent).free < size - offset:
        raise OSError("下载目录可用空间不足")
    progress(offset)
    if offset < size:
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        with urlopen(Request(url, headers=headers), timeout=120) as response:
            byte_range = response.headers.get("Content-Range", "")
            if byte_range and not byte_range.startswith(f"bytes {offset}-"):
                raise OSError("下载源返回了错误的文件范围")
            if not byte_range:
                offset = 0
            with part.open("ab" if offset else "wb") as stream:
                while chunk := response.read(1024 * 1024):
                    if cancel.is_set():
                        raise InterruptedError
                    offset += len(chunk)
                    if offset > size:
                        raise OSError(f"下载内容超过预期大小：{target.name}")
                    stream.write(chunk)
                    progress(offset)
    if part.stat().st_size != size:
        raise OSError(f"下载未完成，请继续下载：{target.name}")
    with part.open("rb") as stream:
        verified = hashlib.file_digest(stream, "sha256").hexdigest() == digest
    if not verified:
        part.unlink()
        raise ValueError(f"SHA-256 校验失败：{target.name}")
    if cancel.is_set():
        raise InterruptedError
    part.rename(target)
