from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .config import (
    CACHE_DIR,
    DB_PATH,
    DEFAULT_SETTINGS,
    OUTPUTS_DIR,
    SETTINGS_PATH,
    SUPPORTED_EXTS,
    UPLOADS_DIR,
    VIDEO_EXTS,
)
from .engine import FireRedEngine
from .formats import export_content
from .media_tools import find_tool as _find_tool
from .storage import export_unique, write_text_atomic

logger = logging.getLogger("rectext.queue")
EXTRACT_STALL_TIMEOUT_S = 120


def load_settings() -> dict[str, Any]:
    merged = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                merged.update(saved)
        except Exception as exc:
            logger.warning("Failed to read settings.json: %s", exc)
    # Ignore stale manual backend selections from older portable versions.
    merged.pop("backend", None)
    return merged


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    cur = load_settings()
    for k, v in updates.items():
        if k in DEFAULT_SETTINGS:
            cur[k] = v
    write_text_atomic(SETTINGS_PATH, json.dumps(cur, ensure_ascii=False, indent=2))
    return cur


def _probe_duration_s(media_path: str) -> float | None:
    ffprobe = _find_tool("ffprobe")
    if not ffprobe:
        return None
    try:
        res = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                media_path,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0 and res.stdout.strip():
            return round(float(res.stdout.strip()), 3)
    except Exception:
        pass
    return None


def _extract_audio_16k(src_path: str, dst_wav: str, cancel_event: threading.Event | None = None) -> None:
    ffmpeg = _find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("缺少 FFmpeg，请在主界面补齐媒体工具")
    cmd = [
        ffmpeg, "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-i", src_path,
        "-vn",
        "-ar", "16000",
        "-ac", "1",
        "-acodec", "pcm_s16le",
        "-f", "wav",
        dst_wav,
    ]
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("任务已取消")
    # A noisy decoder can fill a pipe before it exits. Only read the last error lines.
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=errors,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        last_progress = time.monotonic()
        size = 0
        try:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("任务已取消")
                try:
                    ret = proc.wait(timeout=0.15)
                    break
                except subprocess.TimeoutExpired:
                    try:
                        current_size = os.path.getsize(dst_wav)
                    except FileNotFoundError:
                        current_size = 0
                    if current_size != size:
                        last_progress = time.monotonic()
                        size = current_size
                    elif time.monotonic() - last_progress >= EXTRACT_STALL_TIMEOUT_S:
                        raise TimeoutError(f"音频提取超过 {EXTRACT_STALL_TIMEOUT_S} 秒无进展")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if ret != 0:
            errors.seek(max(0, errors.seek(0, os.SEEK_END) - 4096))
            stderr = errors.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"音频提取失败: {stderr or f'ffmpeg exit {ret}'}")


def _cleanup(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        # Windows may still have a decoder or scanner holding this file open.
        logger.warning("Could not remove %s: %s", path, exc)


class EventHub:
    """Broadcasts SSE JSON events to all connected clients."""

    def __init__(self) -> None:
        self._clients: list[asyncio.Queue[str]] = []
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
        with self._lock:
            self._clients.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def publish(self, event_type: str, payload: Any) -> None:
        msg = json.dumps({"type": event_type, "data": payload}, ensure_ascii=False)
        loop = self._loop
        if not loop or loop.is_closed():
            return

        def _push() -> None:
            with self._lock:
                clients = list(self._clients)
            for q in clients:
                try:
                    q.put_nowait(msg)
                except asyncio.QueueFull:
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except Exception:
                        pass

        try:
            loop.call_soon_threadsafe(_push)
        except Exception:
            pass


class QueueManager:
    def __init__(self, engine: FireRedEngine, events: EventHub) -> None:
        self.engine = engine
        self.events = events
        self._lock = threading.Lock()
        self._persist_lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._batch_results: dict[str, str] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._paused = False
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._prefetch_wake = threading.Event()
        self._worker: threading.Thread | None = None
        self._prefetch_threads: list[threading.Thread] = []
        self._prefetch_in_flight: set[str] = set()
        self._prefetched_wavs: dict[str, str] = {}
        self._prefetch_errors: dict[str, str] = {}
        self._prefetch_ahead = 3
        self._current_job_id: str | None = None
        self._last_import_folder_name: str = ""
        self._last_import_dir: str = ""
        self._load_jobs()

    def start(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._stop_event.clear()
        # Clean up orphaned temp WAV files left by an abrupt previous exit
        try:
            for stale in CACHE_DIR.glob("*.wav"):
                _cleanup(stale)
        except Exception:
            pass
        self._worker = threading.Thread(target=self._worker_loop, name="RecTextWorker", daemon=True)
        self._worker.start()
        # Start 2 parallel audio extraction prefetch threads so the GPU never waits on ffmpeg
        self._prefetch_threads = []
        for idx in range(2):
            t = threading.Thread(target=self._prefetch_loop, name=f"RecTextPrefetch-{idx+1}", daemon=True)
            t.start()
            self._prefetch_threads.append(t)

    def _get_cancel_event_unlocked(self, job_id: str) -> threading.Event:
        ev = self._cancel_events.get(job_id)
        if ev is None:
            ev = threading.Event()
            self._cancel_events[job_id] = ev
        return ev

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        self._prefetch_wake.set()
        # Clean up any leftover prefetched WAV files
        with self._lock:
            for ev in self._cancel_events.values():
                ev.set()
            wavs = list(self._prefetched_wavs.values())
            self._prefetched_wavs.clear()
            self._prefetch_errors.clear()
        for wp in wavs:
            _cleanup(Path(wp))

    def _result_path(self, job_id: str) -> Path:
        return OUTPUTS_DIR / f"{job_id}.json"

    def _load_jobs(self) -> None:
        if not DB_PATH.exists():
            return
        try:
            raw = json.loads(DB_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._last_import_folder_name = str(raw.get("last_import_folder_name") or "")
                self._last_import_dir = str(raw.get("last_import_dir") or "")
            items = raw.get("jobs", []) if isinstance(raw, dict) else []
            for j in items:
                jid = j.get("id")
                if not jid:
                    continue
                # Reset stale in-flight tasks from previous run
                if j.get("status") in ("extracting", "transcribing", "queued"):
                    j["status"] = "pending"
                    j["progress"] = 0.0
                    j["stage"] = "等待开始"
                self._jobs[jid] = j
                self._order.append(jid)
        except Exception as exc:
            logger.warning("Failed to load jobs.json: %s", exc)

    def _persist_jobs(
        self, *, edit: dict[str, Any] | None = None, exclude: set[str] | None = None,
        clear_import: bool = False,
    ) -> bool:
        # Serialize snapshot creation as well as replacement, so a slow earlier
        # writer cannot overwrite a newer queue. Only publish edits after success.
        with self._persist_lock:
            try:
                with self._lock:
                    if edit and edit["id"] not in self._jobs:
                        return False
                    jobs_list = [
                        edit if edit and edit["id"] == jid else dict(self._jobs[jid])
                        for jid in self._order if not exclude or jid not in exclude
                    ]
                    data = {
                        "jobs": jobs_list,
                        "last_import_folder_name": "" if clear_import else self._last_import_folder_name,
                        "last_import_dir": "" if clear_import else self._last_import_dir,
                    }
                if len(jobs_list) > 100:
                    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                else:
                    payload = json.dumps(data, ensure_ascii=False, indent=2)
                write_text_atomic(DB_PATH, payload)
                if edit:
                    with self._lock:
                        if edit["id"] not in self._jobs:
                            return False
                        self._jobs[edit["id"]] = edit
                return True
            except Exception as exc:
                logger.warning("Failed to persist jobs.json: %s", exc)
                self.events.publish("storage_error", {"message": f"任务记录保存失败：{exc}"})
                return False

    def _emit_job(self, job_id: str) -> None:
        with self._lock:
            job = dict(self._jobs[job_id]) if job_id in self._jobs else None
        if job:
            self.events.publish("job", job)

    def _emit_queue_state(self) -> None:
        self.events.publish("queue_state", self.get_queue_state())

    def _begin_batch_unlocked(self) -> None:
        if self._batch_results and not any(
            j["status"] in ("queued", "extracting", "transcribing") for j in self._jobs.values()
        ):
            self._batch_results.clear()
        self._paused = False

    def get_queue_state(self) -> dict[str, Any]:
        with self._lock:
            counts = {"total": 0, "pending": 0, "queued": 0, "running": 0, "completed": 0, "failed": 0, "cancelled": 0}
            for j in self._jobs.values():
                counts["total"] += 1
                st = j.get("status", "pending")
                if st in ("extracting", "transcribing"):
                    st = "running"
                if st in counts:
                    counts[st] += 1
            batch = {"completed": 0, "failed": 0, "queued": counts["queued"], "running": counts["running"]}
            for st in self._batch_results.values():
                batch[st] += 1
            batch["total"] = sum(batch.values())
            return {
                "paused": self._paused and bool(counts["running"] or counts["queued"]),
                "current_job_id": self._current_job_id,
                "counts": counts,
                "batch": batch,
            }

    def has_work(self) -> bool:
        with self._lock:
            return self._current_job_id is not None or any(
                j["status"] == "queued" for j in self._jobs.values()
            )

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(self._jobs[jid]) for jid in self._order if jid in self._jobs]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(job_id)
            return dict(j) if j else None

    def get_job_result(self, job_id: str) -> dict[str, Any] | None:
        p = self._result_path(job_id)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to read result %s: %s", p, exc)
            return None

    def update_job_text(self, job_id: str, edited_text: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(job_id)
            if not j or j.get("status") != "completed":
                return None
            # Export cleanup compares versions even when edits share a clock tick.
            version = max(time.time(), math.nextafter(j.get("updated_at", 0), math.inf))
            snap = dict(j, edited_text=edited_text, text_preview=edited_text[:200],
                        char_count=len(edited_text), updated_at=version)
        if not self._persist_jobs(edit=snap):
            return None
        self.events.publish("job", snap)
        return snap

    def add_job(
        self,
        source_path: str,
        display_name: str | None = None,
        is_uploaded: bool = False,
        auto_start: bool = False,
        probe_duration: bool = False,
        persist: bool = True,
        emit: bool = True,
    ) -> dict[str, Any]:
        p = Path(source_path)
        if not p.exists() or not p.is_file():
            raise FileNotFoundError(f"文件不存在: {source_path}")
        ext = p.suffix.lower()
        name = display_name or p.name
        size_bytes = p.stat().st_size
        dur_s = _probe_duration_s(str(p)) if probe_duration else None

        jid = uuid.uuid4().hex[:12]
        now = time.time()
        job: dict[str, Any] = {
            "id": jid,
            "name": name,
            "stem": Path(name).stem,
            "ext": ext,
            "media_type": "video" if ext in VIDEO_EXTS else "audio",
            "source_path": str(p.resolve()),
            "is_uploaded": is_uploaded,
            "size_bytes": size_bytes,
            "dur_s": dur_s,
            "status": "queued" if auto_start else "pending",
            "progress": 0.0,
            "stage": "排队等待中" if auto_start else "等待开始",
            "partial_text": "",
            "text_preview": "",
            "edited_text": None,
            "char_count": 0,
            "sentence_count": 0,
            "primary_lang": None,
            "primary_lang_label": "",
            "avg_confidence": 0.0,
            "processing_time_s": 0.0,
            "rtf": 0.0,
            "saved_paths": [],
            "error": None,
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
        }
        with self._lock:
            if auto_start:
                self._begin_batch_unlocked()
            self._jobs[jid] = job
            self._order.append(jid)
        if persist:
            self._persist_jobs()
        if emit:
            self._emit_job(jid)
            self._emit_queue_state()
        if auto_start and emit:
            self._wake_event.set()
            self._prefetch_wake.set()
        return dict(job)

    def get_last_import_folder_name(self) -> str:
        with self._lock:
            return self._last_import_folder_name

    def get_last_import_dir(self) -> str:
        with self._lock:
            return self._last_import_dir

    def add_local_paths(
        self,
        paths: list[str],
        recursive: bool = True,
        auto_start: bool = False,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        added: list[dict[str, Any]] = []
        errors: list[str] = []
        with self._lock:
            existing_sources = {j["source_path"] for j in self._jobs.values()}

        candidates: list[Path] = []
        imported_folder_name = ""
        imported_dir_path = ""
        for raw in paths:
            raw = raw.strip().strip('"').strip("'")
            if not raw:
                continue
            p = Path(raw)
            if not p.exists():
                errors.append(f"路径不存在: {raw}")
                continue
            if p.is_file():
                if p.suffix.lower() in SUPPORTED_EXTS:
                    candidates.append(p)
                    if not imported_folder_name:
                        parent = p.resolve().parent
                        if parent.name:
                            imported_folder_name = parent.name
                            imported_dir_path = str(parent)
                else:
                    errors.append(f"不支持的文件格式: {p.name}")
            elif p.is_dir():
                resolved_dir = p.resolve()
                if resolved_dir.name:
                    imported_folder_name = resolved_dir.name
                imported_dir_path = str(resolved_dir)
                stack = [p]
                found: list[Path] = []
                while stack:
                    cur = stack.pop()
                    try:
                        with os.scandir(cur) as it:
                            for entry in it:
                                if entry.is_dir(follow_symlinks=False):
                                    if recursive:
                                        stack.append(Path(entry.path))
                                elif entry.is_file(follow_symlinks=False):
                                    if os.path.splitext(entry.name)[1].lower() in SUPPORTED_EXTS:
                                        found.append(Path(entry.path))
                    except OSError as exc:
                        errors.append(f"{cur}: {exc}")
                found.sort(key=lambda x: str(x).lower())
                candidates.extend(found)

        # Build all job dicts fast without ffprobe or per-file disk/UI writes
        now = time.time()
        new_jobs: list[dict[str, Any]] = []
        for c in candidates:
            try:
                resolved = str(c.resolve())
                if resolved in existing_sources:
                    continue
                st = c.stat()
                name = c.name
                ext = c.suffix.lower()
                jid = uuid.uuid4().hex[:12]
                job: dict[str, Any] = {
                    "id": jid,
                    "name": name,
                    "stem": Path(name).stem,
                    "ext": ext,
                    "media_type": "video" if ext in VIDEO_EXTS else "audio",
                    "source_path": resolved,
                    "is_uploaded": False,
                    "size_bytes": st.st_size,
                    "dur_s": None,
                    "status": "queued" if auto_start else "pending",
                    "progress": 0.0,
                    "stage": "排队等待中" if auto_start else "等待开始",
                    "partial_text": "",
                    "text_preview": "",
                    "edited_text": None,
                    "char_count": 0,
                    "sentence_count": 0,
                    "primary_lang": None,
                    "primary_lang_label": "",
                    "avg_confidence": 0.0,
                    "processing_time_s": 0.0,
                    "rtf": 0.0,
                    "saved_paths": [],
                    "error": None,
                    "created_at": now,
                    "updated_at": now,
                    "completed_at": None,
                }
                new_jobs.append(job)
                existing_sources.add(resolved)
            except Exception as exc:
                errors.append(f"{c.name}: {exc}")

        if new_jobs:
            with self._lock:
                if imported_folder_name:
                    self._last_import_folder_name = imported_folder_name
                if imported_dir_path:
                    self._last_import_dir = imported_dir_path
                if auto_start:
                    self._begin_batch_unlocked()
                for job in new_jobs:
                    self._jobs[job["id"]] = job
                    self._order.append(job["id"])
            self._persist_jobs()
            added = [dict(j) for j in new_jobs]
            self.events.publish("jobs_batch", added)
            self._emit_queue_state()
            if auto_start:
                self._wake_event.set()
                self._prefetch_wake.set()

        return added, errors

    def start_all(self, job_ids: list[str] | None = None) -> None:
        changed = False
        with self._lock:
            self._begin_batch_unlocked()
            targets = job_ids if job_ids is not None else list(self._order)
            for jid in targets:
                j = self._jobs.get(jid)
                if not j:
                    continue
                if j["status"] in ("pending", "failed", "cancelled"):
                    self._batch_results.pop(jid, None)
                    j["status"] = "queued"
                    j["stage"] = "排队等待中"
                    j["progress"] = 0.0
                    j["error"] = None
                    j["updated_at"] = time.time()
                    changed = True
        self._persist_jobs()
        if changed:
            self.events.publish("jobs_reset", self.list_jobs())
        self._emit_queue_state()
        self._wake_event.set()
        self._prefetch_wake.set()

    def pause_queue(self) -> None:
        with self._lock:
            self._paused = True
        self._emit_queue_state()

    def resume_queue(self) -> None:
        with self._lock:
            self._paused = False
        self._emit_queue_state()
        self._wake_event.set()
        self._prefetch_wake.set()

    def cancel_job(self, job_id: str) -> None:
        cached = None
        with self._lock:
            ev = self._cancel_events.get(job_id)
            if ev:
                ev.set()
            j = self._jobs.get(job_id)
            if j and j["status"] in ("queued", "pending") and self._current_job_id != job_id:
                self._cancel_events.pop(job_id, None)
                cached = self._prefetched_wavs.pop(job_id, None)
                self._prefetch_errors.pop(job_id, None)
                j["status"] = "cancelled"
                j["stage"] = "已取消"
                j["updated_at"] = time.time()
                self.events.publish("job", dict(j))
        if cached:
            _cleanup(Path(cached))
        self._persist_jobs()
        self._emit_queue_state()

    def retry_job(self, job_id: str) -> None:
        self.start_all([job_id])

    def remove_job(self, job_id: str) -> bool:
        return bool(self.remove_jobs([job_id]))

    def remove_jobs(
        self, job_ids: list[str], *, exported_versions: dict[str, float] | None = None,
        clear_all: bool = False,
    ) -> int:
        with self._persist_lock:
            with self._lock:
                ids = set(self._jobs) if clear_all else set(job_ids).intersection(self._jobs)
                if exported_versions is not None:
                    # An edit made while the export was running must survive it.
                    ids = {jid for jid in ids if self._jobs[jid]["updated_at"] == exported_versions[jid]}
                if not ids:
                    return 0
            if not self._persist_jobs(exclude=ids, clear_import=clear_all):
                return 0
            with self._lock:
                removed = [self._jobs.pop(jid) for jid in ids]
                self._order = [jid for jid in self._order if jid not in ids]
                for jid in ids:
                    ev = self._cancel_events.get(jid)
                    if ev:
                        ev.set()
                    self._prefetched_wavs.pop(jid, None)
                    self._prefetch_errors.pop(jid, None)
                if clear_all and not self._jobs:
                    self._batch_results.clear()
                    self._last_import_folder_name = ""
                    self._last_import_dir = ""
        for job in removed:
            jid = job["id"]
            _cleanup(self._result_path(jid))
            _cleanup(CACHE_DIR / f"{jid}.wav")
            if job.get("is_uploaded"):
                src = Path(job["source_path"])
                if UPLOADS_DIR in src.parents:
                    _cleanup(src)
        if clear_all and not self.list_jobs():
            self.events.publish("jobs_cleared", {})
        elif len(ids) == 1:
            self.events.publish("job_removed", {"id": removed[0]["id"]})
        else:
            self.events.publish("jobs_reset", self.list_jobs())
        self._emit_queue_state()
        return len(removed)

    def clear_completed(self) -> int:
        with self._lock:
            ids = [jid for jid, j in self._jobs.items() if j.get("status") == "completed"]
        return self.remove_jobs(ids)

    def clear_all(self) -> int:
        return self.remove_jobs([], clear_all=True)

    def _next_prefetch_job(self) -> dict[str, Any] | None:
        with self._lock:
            if self._paused or self._stop_event.is_set():
                return None
            # Only prefetch up to N queued jobs ahead of current GPU job
            queued_seen = 0
            for jid in self._order:
                j = self._jobs.get(jid)
                if not j or j.get("status") != "queued":
                    continue
                queued_seen += 1
                if queued_seen > self._prefetch_ahead:
                    return None
                if (
                    jid == self._current_job_id
                    or jid in self._prefetch_in_flight
                    or jid in self._prefetched_wavs
                    or jid in self._prefetch_errors
                ):
                    continue
                self._prefetch_in_flight.add(jid)
                return dict(j)
            return None

    def _prefetch_loop(self) -> None:
        while not self._stop_event.is_set():
            job = self._next_prefetch_job()
            if not job:
                self._prefetch_wake.wait(timeout=0.4)
                self._prefetch_wake.clear()
                continue
            jid = job["id"]
            wav_path = CACHE_DIR / f"{jid}.wav"
            with self._lock:
                # Reuse/register canonical cancel event so worker & prefetch never overwrite each other
                if jid not in self._jobs or self._jobs[jid].get("status") != "queued":
                    self._prefetch_in_flight.discard(jid)
                    continue
                cancel_ev = self._get_cancel_event_unlocked(jid)
                j_ref = self._jobs[jid]
                j_ref["stage"] = "后台预提取音频中..."
                snap = dict(j_ref)
            self.events.publish("job", snap)
            try:
                _extract_audio_16k(job["source_path"], str(wav_path), cancel_ev)
                with self._lock:
                    self._prefetch_in_flight.discard(jid)
                    if cancel_ev.is_set() or jid not in self._jobs:
                        _cleanup(wav_path)
                    elif self._current_job_id == jid:
                        # The worker may already be waiting in the extracting state.
                        self._prefetched_wavs[jid] = str(wav_path)
                    else:
                        self._prefetched_wavs[jid] = str(wav_path)
                        self._jobs[jid]["stage"] = "音轨已就绪（等待 GPU）"
                        snap_done = dict(self._jobs[jid])
                        self.events.publish("job", snap_done)
                        self._wake_event.set()
            except InterruptedError:
                _cleanup(wav_path)
                with self._lock:
                    self._prefetch_in_flight.discard(jid)
            except Exception as exc:
                _cleanup(wav_path)
                with self._lock:
                    self._prefetch_in_flight.discard(jid)
                    if not cancel_ev.is_set() and jid in self._jobs:
                        self._prefetch_errors[jid] = str(exc)
            finally:
                with self._lock:
                    if self._current_job_id != jid and self._cancel_events.get(jid) is cancel_ev:
                        self._cancel_events.pop(jid, None)

    def _auto_save(self, job: dict[str, Any], result: dict[str, Any], settings: dict[str, Any]) -> tuple[list[str], str]:
        save_next = bool(settings.get("auto_save_next_to_source", False))
        custom_dir_str = (settings.get("auto_save_dir") or "").strip()
        if not save_next and not custom_dir_str:
            return [], ""

        target_dir: Path | None = None
        if custom_dir_str:
            target_dir = Path(custom_dir_str)
        elif save_next and not job.get("is_uploaded"):
            target_dir = Path(job["source_path"]).parent

        if not target_dir:
            return [], ""

        formats = settings.get("auto_save_formats") or ["txt"]
        saved: list[str] = []
        errors: list[str] = []
        stem = job["stem"]
        for fmt in formats:
            try:
                content, ext, _ = export_content(result, fmt, settings)
                out_path = export_unique(target_dir, stem, ext, content)
                saved.append(str(out_path))
            except Exception as exc:
                errors.append(f"{fmt}: {exc}")
                logger.warning("Auto-save failed for %s (%s): %s", job["name"], fmt, exc)
        return saved, "; ".join(errors)

    def _worker_loop(self) -> None:
        logger.info("Queue worker started (with parallel audio prefetch pipeline)")
        while not self._stop_event.is_set():
            jid = self._next_queued_job_id()
            if not jid:
                self._wake_event.wait(timeout=0.4)
                self._wake_event.clear()
                continue
            self._prefetch_wake.set()
            self._process_one(jid)

    def _next_queued_job_id(self) -> str | None:
        with self._lock:
            if self._paused or self._stop_event.is_set():
                return None
            # A later WAV may be ready first, but transcription follows the list.
            for jid in self._order:
                if self._jobs[jid]["status"] == "queued":
                    return jid
            return None

    def _process_one(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job["status"] != "queued" or self._paused or self._stop_event.is_set():
                return
            cancel_ev = self._get_cancel_event_unlocked(job_id)
            self._current_job_id = job_id
        wav_path = CACHE_DIR / f"{job_id}.wav"
        settings = load_settings()

        def _update(**fields: Any) -> None:
            with self._lock:
                j = self._jobs.get(job_id)
                if not j:
                    return
                j.update(fields)
                if j["status"] in ("completed", "failed"):
                    self._batch_results[job_id] = j["status"]
                j["updated_at"] = time.time()
                snap = dict(j)
            self.events.publish("job", snap)

        try:
            self._emit_queue_state()

            # 1. Reuse prefetched 16kHz WAV if ready (zero idle gap!), else wait/extract
            with self._lock:
                prefetched = self._prefetched_wavs.pop(job_id, None)
                prefetch_err = self._prefetch_errors.pop(job_id, None)
            if prefetch_err:
                raise RuntimeError(prefetch_err)

            if prefetched and Path(prefetched).exists():
                wav_path = Path(prefetched)
            else:
                # Wait briefly if a prefetch thread is already extracting this exact job
                waited = False
                while True:
                    with self._lock:
                        in_flight = job_id in self._prefetch_in_flight
                        ready = self._prefetched_wavs.pop(job_id, None)
                        perr = self._prefetch_errors.pop(job_id, None)
                    if ready and Path(ready).exists():
                        wav_path = Path(ready)
                        break
                    if perr:
                        raise RuntimeError(perr)
                    if not in_flight:
                        break
                    if not waited:
                        _update(status="extracting", progress=0.03, stage="正在提取 16kHz 音频...", error=None, partial_text="")
                        waited = True
                    if cancel_ev.is_set():
                        raise InterruptedError("任务已取消")
                    time.sleep(0.08)

                if not ready or not wav_path.exists():
                    _update(status="extracting", progress=0.03, stage="正在提取 16kHz 音频...", error=None, partial_text="")
                    _extract_audio_16k(job["source_path"], str(wav_path), cancel_ev)

            # Kick prefetch workers to prepare the NEXT videos while GPU transcribes this one
            self._prefetch_wake.set()

            if cancel_ev.is_set():
                raise InterruptedError("任务已取消")

            # 2. Ensure model loaded
            if self.engine.get_status()["status"] != "ready":
                _update(status="transcribing", progress=0.06, stage="正在加载 FireRedASR2S 模型到显存...")
            # A ready engine may still have the previous device or decoder.
            self.engine.load(
                settings,
                on_status=lambda st: self.events.publish("engine", st),
            )

            # 3. Transcribe
            last_emit = [0.0]

            def _on_progress(frac: float, stage: str, partial: str) -> None:
                now = time.time()
                if now - last_emit[0] < 0.12 and frac < 0.95:
                    return
                last_emit[0] = now
                _update(
                    status="transcribing",
                    progress=round(float(frac), 4),
                    stage=stage,
                    partial_text=partial,
                )

            result = self.engine.transcribe(
                str(wav_path),
                uttid=job_id,
                settings=settings,
                on_progress=_on_progress,
                cancel_event=cancel_ev,
            )

            # 4. Commit only a finished, non-cancelled transcription.
            if cancel_ev.is_set():
                raise InterruptedError("任务已取消")
            plain_txt, _, _ = export_content(result, "txt", settings)
            payload = json.dumps(result, ensure_ascii=False, indent=2)
            if cancel_ev.is_set():
                raise InterruptedError("任务已取消")
            write_text_atomic(self._result_path(job_id), payload)
            if cancel_ev.is_set():
                _cleanup(self._result_path(job_id))
                raise InterruptedError("任务已取消")
            saved_paths, save_error = self._auto_save(job, result, settings)

            _update(
                status="completed",
                progress=1.0,
                stage="已完成（自动保存失败）" if save_error else "已完成",
                partial_text="",
                text_preview=plain_txt[:220],
                edited_text=None,
                char_count=len(plain_txt),
                sentence_count=len(result.get("sentences") or []),
                dur_s=result.get("dur_s") or job.get("dur_s"),
                primary_lang=result.get("primary_lang"),
                primary_lang_label=result.get("primary_lang_label") or "",
                avg_confidence=result.get("avg_confidence") or 0.0,
                processing_time_s=result.get("processing_time_s") or 0.0,
                rtf=result.get("rtf") or 0.0,
                saved_paths=saved_paths,
                save_error=save_error,
                error=None,
                completed_at=time.time(),
            )
            self.events.publish("engine", self.engine.get_status())
        except InterruptedError:
            _update(status="cancelled", progress=0.0, stage="已取消", partial_text="")
        except Exception as exc:
            logger.exception("Job %s failed", job_id)
            _update(status="failed", stage="识别失败", error=str(exc), partial_text="")
        finally:
            _cleanup(wav_path)
            with self._lock:
                self._cancel_events.pop(job_id, None)
                self._current_job_id = None
            self._persist_jobs()
            self._emit_queue_state()
