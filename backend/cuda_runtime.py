"""On-demand installer for the Windows NVIDIA CUDA PyTorch runtime."""

from __future__ import annotations

import hashlib
import importlib
import logging
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from .config import BASE_DIR, DATA_DIR
from .models import download_verified

logger = logging.getLogger("rectext.cuda_runtime")

SITE_PACKAGES = BASE_DIR / ".venv" / "Lib" / "site-packages"
WHEELS_DIR = DATA_DIR / "wheels"
EXTRACT_MARGIN_BYTES = 5 * 1024**3
REPLACE_PREFIXES = ("torch", "functorch", "torchgen", "torchaudio")
REPLACE_DIST_GLOBS = ("torch-*.dist-info", "torchaudio-*.dist-info")

WHEELS = (
    {
        "filename": "torch-2.10.0+cu128-cp312-cp312-win_amd64.whl",
        "label": "CUDA 运行库 · PyTorch",
        "size": 2867409626,
        "sha256": "fbde8f6a9ec8c76979a0d14df21c10b9e5cab6f0d106a73ca73e2179bc597cae",
        "urls": (
            "https://mirrors.aliyun.com/pytorch-wheels/cu128/torch-2.10.0+cu128-cp312-cp312-win_amd64.whl",
            "https://mirror.nju.edu.cn/pytorch/whl/cu128/torch-2.10.0%2Bcu128-cp312-cp312-win_amd64.whl",
            "https://download-r2.pytorch.org/whl/cu128/torch-2.10.0%2Bcu128-cp312-cp312-win_amd64.whl",
        ),
    },
    {
        "filename": "torchaudio-2.10.0+cu128-cp312-cp312-win_amd64.whl",
        "label": "CUDA 运行库 · torchaudio",
        "size": 1952021,
        "sha256": "9a890dfbc7a3301f5ce7930f3ce452841f0c34e51686609628e99ed52c5cc775",
        "urls": (
            "https://mirrors.aliyun.com/pytorch-wheels/cu128/torchaudio-2.10.0+cu128-cp312-cp312-win_amd64.whl",
            "https://mirror.nju.edu.cn/pytorch/whl/cu128/torchaudio-2.10.0%2Bcu128-cp312-cp312-win_amd64.whl",
            "https://download-r2.pytorch.org/whl/cu128/torchaudio-2.10.0%2Bcu128-cp312-cp312-win_amd64.whl",
        ),
    },
)

RUNTIME_SIZE = sum(w["size"] for w in WHEELS)


def _has_cuda_files(root: Path) -> bool:
    cuda_dll = root / "torch" / "lib" / "torch_cuda.dll"
    return (
        cuda_dll.is_file()
        and cuda_dll.stat().st_size > 0
        and (root / "torch" / "__init__.py").is_file()
        and (root / "torchaudio" / "__init__.py").is_file()
        and any((p / "METADATA").is_file() for p in root.glob("torch-*+cu*.dist-info"))
        and any((p / "METADATA").is_file() for p in root.glob("torchaudio-*+cu*.dist-info"))
    )


def is_cuda_runtime_installed() -> bool:
    return _has_cuda_files(SITE_PACKAGES)


def cuda_runtime_available() -> bool:
    if is_cuda_runtime_installed():
        return True
    loaded = sys.modules.get("torch")
    if loaded is None:
        return False
    ver = getattr(loaded, "__version__", "")
    return not (isinstance(ver, str) and "+cpu" in ver)


def _verify_file(path: Path, size: int, sha256: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == sha256


def _download_wheel(target: Path, urls: tuple[str, ...], size: int, sha256: str, cancel, progress) -> None:
    last_error: Exception | None = None
    for url in urls:
        try:
            download_verified(target, url, size, sha256, cancel, progress)
            return
        except InterruptedError:
            raise
        except (OSError, ValueError) as exc:
            last_error = exc
            logger.warning("CUDA runtime mirror failed (%s): %s", url, exc)
    assert last_error is not None
    raise last_error


def _safe_wheel_member(name: str) -> PurePosixPath | None:
    normalized = name.replace("\\", "/")
    if not normalized or normalized.endswith("/"):
        return None
    if normalized.startswith("/"):
        raise ValueError(f"运行库压缩包包含非法路径：{name}")
    posix = PurePosixPath(normalized)
    parts = posix.parts
    if not parts or ":" in parts[0] or ".." in parts:
        raise ValueError(f"运行库压缩包包含非法路径：{name}")
    if parts[0].endswith(".data"):
        return None
    return posix


def _register_torch_dll_dir() -> None:
    torch_lib = SITE_PACKAGES / "torch" / "lib"
    if not torch_lib.is_dir():
        return
    lib_str = str(torch_lib)
    current_path = os.environ.get("PATH", "")
    if lib_str.lower() not in {p.lower() for p in current_path.split(os.pathsep) if p}:
        os.environ["PATH"] = lib_str + os.pathsep + current_path
    if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(lib_str)
        except OSError:
            pass
    importlib.invalidate_caches()


def install_cuda_runtime(cancel, progress) -> None:
    if not SITE_PACKAGES.is_dir():
        raise OSError(f"找不到运行库目录：{SITE_PACKAGES}")
    if "torch" in sys.modules or "torchaudio" in sys.modules:
        raise RuntimeError("运行库正在使用中，请重启软件后再补齐 CUDA 运行库")

    WHEELS_DIR.mkdir(parents=True, exist_ok=True)
    remaining_download = 0
    for wheel in WHEELS:
        filename = wheel["filename"]
        size = wheel["size"]
        sha256 = wheel["sha256"]
        offline = WHEELS_DIR / filename
        managed = WHEELS_DIR / f"{filename}.cache"
        if offline.exists():
            if not _verify_file(offline, size, sha256):
                raise ValueError(f"CUDA 运行库文件校验失败，请先移走：{offline}")
        elif managed.is_file() and managed.stat().st_size == size:
            pass
        else:
            part = managed.with_name(managed.name + ".part")
            offset = min(part.stat().st_size, size) if part.is_file() else 0
            remaining_download += size - offset

    if shutil.disk_usage(SITE_PACKAGES).free < remaining_download + EXTRACT_MARGIN_BYTES:
        raise OSError("程序所在磁盘可用空间不足（安装 CUDA 运行库至少需要约 8 GB 可用空间）")

    # Phase 1: Download wheels (0% -> 92%)
    archives: list[tuple[Path, bool]] = []
    done_bytes = 0
    for wheel in WHEELS:
        if cancel.is_set():
            raise InterruptedError
        filename = wheel["filename"]
        label = wheel["label"]
        size = wheel["size"]
        sha256 = wheel["sha256"]
        offline = WHEELS_DIR / filename
        managed = WHEELS_DIR / f"{filename}.cache"
        if offline.exists():
            progress(label, int((done_bytes + size) * 0.92), RUNTIME_SIZE)
            archives.append((offline, False))
        elif managed.exists() and _verify_file(managed, size, sha256):
            progress(label, int((done_bytes + size) * 0.92), RUNTIME_SIZE)
            archives.append((managed, True))
        else:
            managed.unlink(missing_ok=True)
            _download_wheel(
                managed,
                wheel["urls"],
                size,
                sha256,
                cancel,
                lambda n, base=done_bytes, lbl=label: progress(lbl, int((base + n) * 0.92), RUNTIME_SIZE),
            )
            archives.append((managed, True))
        done_bytes += size

    # Phase 2: Stage extraction (92% -> 100%)
    total_uncomp = 0
    for archive, _ in archives:
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                if _safe_wheel_member(info.filename) is not None:
                    total_uncomp += info.file_size

    with tempfile.TemporaryDirectory(dir=SITE_PACKAGES, prefix=".cuda_stage_", ignore_cleanup_errors=True) as stage_raw:
        stage = Path(stage_raw)
        extracted = 0
        for archive, _ in archives:
            with zipfile.ZipFile(archive) as bundle:
                for info in bundle.infolist():
                    if cancel.is_set():
                        raise InterruptedError
                    rel = _safe_wheel_member(info.filename)
                    if rel is None:
                        continue
                    dest = stage.joinpath(*rel.parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(info) as source, dest.open("wb") as output:
                        shutil.copyfileobj(source, output, 1024 * 1024)
                    extracted += info.file_size
                    progress(
                        "正在解压安装 CUDA 运行库…",
                        int(RUNTIME_SIZE * (0.92 + 0.08 * min(1.0, extracted / max(1, total_uncomp)))),
                        RUNTIME_SIZE,
                    )

        if not _has_cuda_files(stage):
            raise ValueError("CUDA 运行库安装包内容不完整")
        if cancel.is_set():
            raise InterruptedError

        # Phase 3: Transactional atomic swap within SITE_PACKAGES
        with tempfile.TemporaryDirectory(dir=SITE_PACKAGES, prefix=".cuda_backup_", ignore_cleanup_errors=True) as backup_raw:
            backup = Path(backup_raw)
            new_names = sorted(p.name for p in stage.iterdir())
            old_map: dict[str, Path] = {}
            for name in (*REPLACE_PREFIXES, *new_names):
                candidate = SITE_PACKAGES / name
                if candidate.exists():
                    old_map[candidate.name] = candidate
            for pattern in REPLACE_DIST_GLOBS:
                for candidate in SITE_PACKAGES.glob(pattern):
                    if candidate.exists():
                        old_map[candidate.name] = candidate

            backed_up: list[tuple[Path, Path]] = []
            installed: list[tuple[Path, Path]] = []
            try:
                for old in sorted(old_map.values(), key=lambda p: p.name):
                    dst = backup / old.name
                    old.rename(dst)
                    backed_up.append((old, dst))
                for name in new_names:
                    src = stage / name
                    dst = SITE_PACKAGES / name
                    src.rename(dst)
                    installed.append((src, dst))
            except Exception as exc:
                for src, dst in reversed(installed):
                    try:
                        if dst.exists():
                            dst.rename(src)
                    except OSError:
                        pass
                for old, dst in reversed(backed_up):
                    try:
                        if dst.exists():
                            dst.rename(old)
                    except OSError:
                        pass
                if isinstance(exc, PermissionError):
                    raise RuntimeError("CUDA 运行库文件被占用，请重启软件后再补齐") from exc
                raise

    _register_torch_dll_dir()
    for archive, should_cleanup in archives:
        if should_cleanup:
            archive.unlink(missing_ok=True)
    progress("CUDA 运行库已安装", RUNTIME_SIZE, RUNTIME_SIZE)
