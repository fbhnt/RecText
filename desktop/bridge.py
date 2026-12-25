from __future__ import annotations

import json
import logging
import re
import shutil
import sys
import threading
import time
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    Qt,
    QUrl,
    Property,
    Signal,
    Slot,
)
from PySide6.QtGui import QGuiApplication, QImageReader

from backend.config import BASE_DIR, SUPPORTED_EXTS
from backend.cuda_runtime import RUNTIME_SIZE, cuda_runtime_available, install_cuda_runtime
from backend.engine import FireRedEngine
from backend.formats import export_content
from backend.media_tools import ARCHIVE_SIZE, find_tool, install_media_tools
from backend.models import download_models, file_info, missing_files, model_root
from backend.queue_manager import QueueManager, load_settings, save_settings
from backend.storage import export_unique, write_text_atomic

logger = logging.getLogger("rectext.desktop")


def _format_bytes(b: int) -> str:
    if not b or b <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    val = float(b)
    while val >= 1024 and idx < len(units) - 1:
        val /= 1024
        idx += 1
    return f"{val:.0f} {units[idx]}" if (val >= 100 or idx == 0) else f"{val:.1f} {units[idx]}"


def _format_duration(s: float | None) -> str:
    if s is None or s <= 0:
        return "--:--"
    total = int(s)
    h, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def _format_ms_short(ms: int) -> str:
    total = max(0, int(ms)) // 1000
    h, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def run_centered_native_dialog(owner_window, title: str, fn):
    """Run a native Windows file/folder dialog positioned centered BEFORE it is shown."""
    if sys.platform != "win32" or owner_window is None:
        return fn()
    try:
        import ctypes
        from ctypes import wintypes

        owner_hwnd = int(owner_window.winId())
        if not owner_hwnd:
            return fn()

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HMONITOR

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        class _CWPSTRUCT(ctypes.Structure):
            _fields_ = [
                ("lParam", wintypes.LPARAM),
                ("wParam", wintypes.WPARAM),
                ("message", wintypes.UINT),
                ("hwnd", wintypes.HWND),
            ]

        class _WINDOWPOS(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("hwndInsertAfter", wintypes.HWND),
                ("x", ctypes.c_int),
                ("y", ctypes.c_int),
                ("cx", ctypes.c_int),
                ("cy", ctypes.c_int),
                ("flags", wintypes.UINT),
            ]

        def _get_class(hwnd) -> str:
            buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, buf, 256)
            return buf.value

        def _get_text(hwnd) -> str:
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            return buf.value

        owner_rect = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(owner_hwnd), ctypes.byref(owner_rect))
        work_rect = None
        mon = user32.MonitorFromWindow(wintypes.HWND(owner_hwnd), 2)  # MONITOR_DEFAULTTONEAREST
        if mon:
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                work_rect = mi.rcWork

        hook = None
        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        def _cwp_proc(code: int, wparam: int, lparam: int) -> int:
            # WM_WINDOWPOSCHANGED = 0x0047; position while the dialog is STILL hidden so it opens
            # directly centered on the very first visible frame with zero jump.
            if code >= 0:
                msg = ctypes.cast(lparam, ctypes.POINTER(_CWPSTRUCT)).contents
                if msg.message == 0x0047 and not user32.IsWindowVisible(msg.hwnd):
                    if _get_class(msg.hwnd) == "#32770" and _get_text(msg.hwnd) == title:
                        wp = ctypes.cast(msg.lParam, ctypes.POINTER(_WINDOWPOS)).contents
                        if wp.cx > 0 and wp.cy > 0:
                            ow = owner_rect.right - owner_rect.left
                            oh = owner_rect.bottom - owner_rect.top
                            nx = owner_rect.left + (ow - wp.cx) // 2
                            ny = owner_rect.top + (oh - wp.cy) // 2
                            if work_rect is not None:
                                nx = max(work_rect.left, min(nx, work_rect.right - wp.cx))
                                ny = max(work_rect.top, min(ny, work_rect.bottom - wp.cy))
                            if wp.x != nx or wp.y != ny:
                                # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
                                user32.SetWindowPos(
                                    msg.hwnd, 0, nx, ny, 0, 0, 0x0001 | 0x0004 | 0x0010
                                )
            return user32.CallNextHookEx(hook, code, wparam, lparam)

        proc = HOOKPROC(_cwp_proc)
        hook = user32.SetWindowsHookExW(4, proc, 0, kernel32.GetCurrentThreadId())  # WH_CALLWNDPROC = 4
        try:
            return fn()
        finally:
            if hook:
                user32.UnhookWindowsHookEx(hook)
    except Exception as exc:
        logger.debug("Centered dialog fallback: %s", exc)
        return fn()


MEDIA_FILE_FILTER = (
    "音视频文件 (*.mp4 *.mkv *.mov *.avi *.flv *.wmv *.webm *.m4v *.ts "
    "*.wav *.mp3 *.m4a *.flac *.ogg *.opus *.aac *.wma);;所有文件 (*.*)"
)


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (name or "").strip())
    cleaned = cleaned.strip(". ")
    return cleaned


def build_app_icon_pixmap(size: int = 128):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap

    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 64.0
    p.setBrush(QColor("#E11D48"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(2 * s, 2 * s, 60 * s, 60 * s), 16 * s, 16 * s)
    p.setBrush(QColor("#FFFFFF"))
    for x, h in [(15, 16), (23, 30), (31, 22), (39, 36), (47, 14)]:
        p.drawRoundedRect(QRectF(x * s, ((64 - h) / 2) * s, 5 * s, h * s), 2 * s, 2 * s)
    p.end()
    return pm


def is_windows_11() -> bool:
    if sys.platform != "win32":
        return False
    try:
        ver = sys.getwindowsversion()
        return ver.major > 10 or (ver.major == 10 and ver.build >= 22000)
    except Exception:
        return False


def apply_win11_window_style(window, dark: bool = False) -> bool:
    if not is_windows_11() or window is None:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(window.winId())
        if not hwnd:
            return False
        dwmapi = ctypes.windll.dwmapi
        hwnd_arg = wintypes.HWND(hwnd)

        dark_val = ctypes.c_int(1 if dark else 0)
        dwmapi.DwmSetWindowAttribute(
            hwnd_arg, wintypes.DWORD(20), ctypes.byref(dark_val), ctypes.sizeof(dark_val)
        )

        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
        corner_pref = ctypes.c_int(2)
        hr_corner = dwmapi.DwmSetWindowAttribute(
            hwnd_arg, wintypes.DWORD(33), ctypes.byref(corner_pref), ctypes.sizeof(corner_pref)
        )

        # DWMWA_BORDER_COLOR = 34; matches Theme.borderStrong (#D7DBE3 / #474B55) as 0x00BBGGRR
        border_color = ctypes.c_uint32(0x00554B47 if dark else 0x00E3DBD7)
        hr_border = dwmapi.DwmSetWindowAttribute(
            hwnd_arg, wintypes.DWORD(34), ctypes.byref(border_color), ctypes.sizeof(border_color)
        )
        return hr_corner == 0 and hr_border == 0
    except Exception as exc:
        logger.debug("Failed to apply Win11 window style: %s", exc)
        return False


class _QtEventAdapter:
    """Drop-in replacement for backend.queue_manager.EventHub that emits Qt signals."""

    def __init__(self, on_event) -> None:
        self._on_event = on_event

    def set_loop(self, _loop) -> None:
        pass

    def publish(self, event_type: str, payload: Any) -> None:
        try:
            self._on_event(event_type, payload)
        except Exception as exc:
            logger.debug("Event dispatch error: %s", exc)


class JobListModel(QAbstractListModel):
    IdRole = Qt.UserRole + 1
    NameRole = Qt.UserRole + 2
    MediaTypeRole = Qt.UserRole + 3
    SourcePathRole = Qt.UserRole + 4
    SizeTextRole = Qt.UserRole + 5
    DurationTextRole = Qt.UserRole + 6
    StatusRole = Qt.UserRole + 7
    ProgressRole = Qt.UserRole + 8
    StageRole = Qt.UserRole + 9
    PartialTextRole = Qt.UserRole + 10
    PreviewTextRole = Qt.UserRole + 11
    CharCountRole = Qt.UserRole + 12
    LangLabelRole = Qt.UserRole + 13
    SpeedTextRole = Qt.UserRole + 14
    ErrorRole = Qt.UserRole + 15
    SavedCountRole = Qt.UserRole + 16

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._all_jobs: list[dict[str, Any]] = []
        self._filtered: list[dict[str, Any]] = []
        self._id_to_all: dict[str, int] = {}
        self._id_to_filtered: dict[str, int] = {}
        self._cached_counts: dict[str, int] = {"all": 0, "active": 0, "completed": 0, "failed": 0, "startable": 0}
        self._filter_key = "all"
        self._search = ""

    def roleNames(self) -> dict[int, bytes]:
        return {
            self.IdRole: b"jobId",
            self.NameRole: b"name",
            self.MediaTypeRole: b"mediaType",
            self.SourcePathRole: b"sourcePath",
            self.SizeTextRole: b"sizeText",
            self.DurationTextRole: b"durationText",
            self.StatusRole: b"status",
            self.ProgressRole: b"progress",
            self.StageRole: b"stage",
            self.PartialTextRole: b"partialText",
            self.PreviewTextRole: b"previewText",
            self.CharCountRole: b"charCount",
            self.LangLabelRole: b"langLabel",
            self.SpeedTextRole: b"speedText",
            self.ErrorRole: b"errorMsg",
            self.SavedCountRole: b"savedCount",
        }

    def rowCount(self, parent=QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._filtered)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._filtered)):
            return None
        j = self._filtered[index.row()]
        if role == self.IdRole:
            return j.get("id", "")
        if role == self.NameRole:
            return j.get("name", "")
        if role == self.MediaTypeRole:
            return j.get("media_type", "audio")
        if role == self.SourcePathRole:
            return j.get("source_path", "")
        if role == self.SizeTextRole:
            return _format_bytes(int(j.get("size_bytes") or 0))
        if role == self.DurationTextRole:
            return _format_duration(j.get("dur_s"))
        if role == self.StatusRole:
            return j.get("status", "pending")
        if role == self.ProgressRole:
            return float(j.get("progress") or 0.0)
        if role == self.StageRole:
            return j.get("stage", "")
        if role == self.PartialTextRole:
            return j.get("partial_text", "")
        if role == self.PreviewTextRole:
            return j.get("edited_text") or j.get("text_preview") or ""
        if role == self.CharCountRole:
            return int(j.get("char_count") or 0)
        if role == self.LangLabelRole:
            return j.get("primary_lang_label") or ""
        if role == self.SpeedTextRole:
            rtf = float(j.get("rtf") or 0.0)
            return f"{1.0 / rtf:.1f}x" if rtf > 0 else ""
        if role == self.ErrorRole:
            return j.get("error") or j.get("save_error") or ""
        if role == self.SavedCountRole:
            return len(j.get("saved_paths") or [])
        return None

    def _matches(self, j: dict[str, Any]) -> bool:
        st = j.get("status", "pending")
        if self._filter_key == "active":
            if st not in ("pending", "queued", "extracting", "transcribing"):
                return False
        elif self._filter_key == "completed":
            if st != "completed":
                return False
        elif self._filter_key == "failed":
            if st not in ("failed", "cancelled"):
                return False
        q = self._search.strip().lower()
        if q:
            hit = (
                q in (j.get("name") or "").lower()
                or q in (j.get("edited_text") or j.get("text_preview") or "").lower()
                or q in (j.get("primary_lang_label") or "").lower()
            )
            if not hit:
                return False
        return True

    def _recompute_counts(self) -> None:
        c = {"all": len(self._all_jobs), "active": 0, "completed": 0, "failed": 0, "startable": 0}
        for j in self._all_jobs:
            st = j.get("status", "pending")
            if st == "completed":
                c["completed"] += 1
            elif st in ("failed", "cancelled"):
                c["failed"] += 1
                c["startable"] += 1
            elif st in ("queued", "extracting", "transcribing"):
                c["active"] += 1
            else:
                c["active"] += 1
                c["startable"] += 1
        self._cached_counts = c

    def _rebuild(self) -> None:
        self.beginResetModel()
        self._id_to_all = {j.get("id", ""): i for i, j in enumerate(self._all_jobs)}
        self._filtered = [j for j in self._all_jobs if self._matches(j)]
        self._id_to_filtered = {j.get("id", ""): i for i, j in enumerate(self._filtered)}
        self._recompute_counts()
        self.endResetModel()

    def set_all(self, jobs: list[dict[str, Any]]) -> None:
        self._all_jobs = list(jobs)
        self._rebuild()

    def set_filter(self, key: str, search: str) -> None:
        if key == self._filter_key and search == self._search:
            return
        self._filter_key = key
        self._search = search
        self._rebuild()

    def append_batch(self, jobs: list[dict[str, Any]]) -> None:
        if not jobs:
            return
        visible = [job for job in jobs if self._matches(job)]
        if visible:
            first = len(self._filtered)
            self.beginInsertRows(QModelIndex(), first, first + len(visible) - 1)
        for job in jobs:
            self._id_to_all[job["id"]] = len(self._all_jobs)
            self._all_jobs.append(job)
        for job in visible:
            self._id_to_filtered[job["id"]] = len(self._filtered)
            self._filtered.append(job)
        self._recompute_counts()
        if visible:
            self.endInsertRows()

    def clear_all(self) -> None:
        self._all_jobs.clear()
        self._rebuild()

    def upsert(self, job: dict[str, Any]) -> bool:
        """Upsert job in O(1) for in-place progress updates. Returns True if status/counts changed."""
        jid = job.get("id", "")
        all_idx = self._id_to_all.get(jid, -1)
        if all_idx < 0:
            self.append_batch([job])
            return True

        old_status = self._all_jobs[all_idx].get("status", "pending")
        new_status = job.get("status", "pending")
        status_changed = old_status != new_status
        self._all_jobs[all_idx] = job
        if status_changed:
            self._recompute_counts()

        matches_now = self._matches(job)
        filtered_idx = self._id_to_filtered.get(jid, -1)

        if matches_now and filtered_idx >= 0:
            self._filtered[filtered_idx] = job
            idx = self.index(filtered_idx, 0)
            self.dataChanged.emit(idx, idx, [])
        elif not matches_now and filtered_idx < 0:
            pass
        else:
            self._rebuild()
        return status_changed

    def remove(self, jid: str) -> None:
        all_idx = self._id_to_all.pop(jid, -1)
        if all_idx >= 0:
            self._all_jobs.pop(all_idx)
            for i in range(all_idx, len(self._all_jobs)):
                self._id_to_all[self._all_jobs[i].get("id", "")] = i
            self._recompute_counts()
        filtered_idx = self._id_to_filtered.pop(jid, -1)
        if filtered_idx >= 0:
            self.beginRemoveRows(QModelIndex(), filtered_idx, filtered_idx)
            self._filtered.pop(filtered_idx)
            for i in range(filtered_idx, len(self._filtered)):
                self._id_to_filtered[self._filtered[i].get("id", "")] = i
            self.endRemoveRows()

    def counts(self) -> dict[str, int]:
        return dict(self._cached_counts)


class RecTextBridge(QObject):
    """Main backend controller exposed to QML."""

    _internalEvent = Signal(str, str)  # thread-safe cross-thread JSON dispatch

    engineChanged = Signal()
    queueChanged = Signal()
    countsChanged = Signal()
    jobsImported = Signal(int)
    fileDragActiveChanged = Signal()
    settingsChanged = Signal()
    modelPlanChanged = Signal()
    transferChanged = Signal()
    modelsRequested = Signal()
    selectedJobChanged = Signal()
    batchProgressChanged = Signal()
    batchCompleted = Signal("QVariantMap")
    mergedPreviewReady = Signal("QVariantMap")
    toast = Signal(str, str)  # (message, kind)
    rendererInfoChanged = Signal()
    win11RoundedChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._internalEvent.connect(self._handle_event, Qt.QueuedConnection)

        self._events = _QtEventAdapter(
            lambda et, payload: self._internalEvent.emit(
                et, json.dumps(payload, ensure_ascii=False)
            )
        )
        self.engine = FireRedEngine()
        self.queue = QueueManager(self.engine, self._events)  # type: ignore[arg-type]
        self._job_model = JobListModel(self)

        self._engine_status: dict[str, Any] = self.engine.get_status(refresh_gpu=False)
        self._queue_state: dict[str, Any] = self.queue.get_queue_state()
        self._settings: dict[str, Any] = load_settings()
        self._transfer_cancel = threading.Event()
        self._transfer = {"running": False, "message": "", "progress": 0.0, "kind": ""}
        self._model_plan = {}
        self.settingsChanged.connect(self.scanModels)
        self.engineChanged.connect(self.scanModels)
        self._startup_pending = bool(self._settings.get("auto_load_model", True))
        self._selected_id: str = ""
        self._selected_detail: dict[str, Any] = {}
        self._renderer_name: str = "DirectX 11"
        self._win11_rounded: bool = False
        self._chrome_windows: list[Any] = []
        self._shutting_down: bool = False
        self._file_drag_active = False
        # Batch progress tracking
        self._batch_active: bool = False
        self._batch_start_ts: float = 0.0
        self._merge_req_id: int = 0
        self._exporting_merged: bool = False
        self._picking_import: bool = False
        # Keep successive drops in submission order even when a folder scans slowly.
        self._imports = ThreadPoolExecutor(max_workers=1, thread_name_prefix="RecTextImport")
        self._tray = None

        self._job_model.set_all(self.queue.list_jobs())

    def start_services(self) -> None:
        self.queue.start()
        self._check_device()

    def _check_device(self):
        self._engine_status = {"status": "loading", "active_backend": "auto"}
        self.engineChanged.emit()
        settings = dict(self._settings)

        def check():
            try:
                state = self.engine.detect_device(settings)
                if (settings.get("auto_load_model", True)
                        and not state.get("needs_cuda_runtime")
                        and not missing_files(model_root(settings), state["active_backend"], settings)
                        and not self._shutting_down):
                    self._load_engine_worker(False)
                    return
            except Exception as exc:
                logger.exception("GPU startup check failed")
                state = {"status": "error", "active_backend": "auto", "error": str(exc)}
            self._events.publish("engine", state)

        threading.Thread(target=check, daemon=True, name="GpuCheck").start()

    @Slot()
    def shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._transfer_cancel.set()
        self._imports.shutdown(wait=False, cancel_futures=True)
        logger.info("Shutting down RecText: stopping queue and unloading models...")
        try:
            self.queue.stop()
            worker = self.queue._worker
            if worker and worker.is_alive():
                worker.join(timeout=1.5)
        except Exception as exc:
            logger.debug("Queue shutdown error: %s", exc)
        try:
            if self._tray is not None:
                self._tray.hide()
                self._tray = None
        except Exception:
            pass
        try:
            self.engine.unload()
            logger.info("Models unloaded and GPU memory released.")
        except Exception as exc:
            logger.debug("Engine unload error: %s", exc)

    def set_renderer_name(self, name: str) -> None:
        self._renderer_name = name
        self.rendererInfoChanged.emit()

    def register_window_chrome(self, window, dark: bool = False) -> bool:
        ok = apply_win11_window_style(window, dark=dark)
        if ok:
            if window not in self._chrome_windows:
                self._chrome_windows.append(window)
            if not self._win11_rounded:
                self._win11_rounded = True
                self.win11RoundedChanged.emit()
        return ok

    @Slot(bool)
    def syncWindowChrome(self, dark: bool) -> None:
        if not self._win11_rounded:
            return
        alive: list[Any] = []
        for win in self._chrome_windows:
            try:
                if win.isVisible() or win.winId():
                    apply_win11_window_style(win, dark=dark)
                    alive.append(win)
            except RuntimeError:
                continue
        self._chrome_windows = alive

    def _ensure_tray(self):
        if self._tray is not None:
            return self._tray
        try:
            from PySide6.QtGui import QIcon
            from PySide6.QtWidgets import QSystemTrayIcon

            if not QSystemTrayIcon.isSystemTrayAvailable():
                return None

            tray = QSystemTrayIcon(QIcon(build_app_icon_pixmap(64)), self)
            tray.setToolTip("RecText")
            tray.show()
            self._tray = tray
            return tray
        except Exception as exc:
            logger.debug("Tray init failed: %s", exc)
            return None

    def _show_windows_notification(self, title: str, message: str) -> None:
        tray = self._ensure_tray()
        if tray is None:
            return
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
            tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 6000)
        except Exception as exc:
            logger.debug("Windows notification failed: %s", exc)

    def _fmt_elapsed(self, seconds: float) -> str:
        s = max(0, int(seconds))
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        if h > 0:
            return f"{h}:{m:02d}:{sec:02d}"
        return f"{m:02d}:{sec:02d}"

    def _check_batch_transition(self) -> None:
        if self._shutting_down:
            return
        qs = self._queue_state or {}
        c = qs.get("batch") or qs.get("counts") or {}
        in_flight = int(c.get("running", 0)) + int(c.get("queued", 0))

        if in_flight > 0:
            if not self._batch_active:
                self._batch_active = True
                self._batch_start_ts = time.time()
            self.batchProgressChanged.emit()
        elif self._batch_active:
            # All queued/running jobs finished!
            elapsed = max(0.0, time.time() - self._batch_start_ts)
            done_this_batch = int(c.get("completed", 0))
            fail_this_batch = int(c.get("failed", 0))
            self._batch_active = False
            self.batchProgressChanged.emit()
            if done_this_batch + fail_this_batch > 0:
                elapsed_text = self._fmt_elapsed(elapsed)
                if fail_this_batch > 0:
                    notif_title = "RecText · 批量处理已结束"
                    notif_body = f"共 {done_this_batch + fail_this_batch} 个任务，成功 {done_this_batch}，失败 {fail_this_batch}，耗时 {elapsed_text}"
                else:
                    notif_title = "RecText · 全部任务已完成"
                    notif_body = f"已完成全部 {done_this_batch} 个任务，总耗时 {elapsed_text}"
                self._show_windows_notification(notif_title, notif_body)
                self.batchCompleted.emit({
                    "total": done_this_batch + fail_this_batch,
                    "completed": done_this_batch,
                    "failed": fail_this_batch,
                    "elapsedText": elapsed_text,
                })

    @Property("QVariantMap", notify=batchProgressChanged)
    def batchProgress(self) -> dict[str, Any]:
        c = self._queue_state.get("batch") or self._queue_state.get("counts") or {}
        total = int(c.get("total", 0))
        completed = int(c.get("completed", 0))
        failed = int(c.get("failed", 0))
        running = int(c.get("running", 0))
        queued = int(c.get("queued", 0))
        finished = completed + failed
        remaining = max(0, total - finished)
        ratio = (finished / total) if total > 0 else 0.0

        elapsed_s = (time.time() - self._batch_start_ts) if (self._batch_active and self._batch_start_ts > 0) else 0.0
        eta_text = ""
        if self._batch_active and finished and (running + queued) > 0:
            avg_s = elapsed_s / finished
            eta_s = avg_s * (running + queued)
            eta_text = f"预计剩余 {self._fmt_elapsed(eta_s)}"

        return {
            "active": self._batch_active or (running + queued) > 0,
            "total": total,
            "completed": completed,
            "failed": failed,
            "running": running,
            "queued": queued,
            "remaining": remaining,
            "finished": finished,
            "ratio": round(ratio, 4),
            "percent": int(round(ratio * 100)),
            "elapsedText": self._fmt_elapsed(elapsed_s) if elapsed_s > 0 else "",
            "etaText": eta_text,
        }

    @Slot(str, str)
    def _handle_event(self, event_type: str, json_payload: str) -> None:
        try:
            data = json.loads(json_payload)
        except Exception:
            return

        if event_type == "engine":
            self._engine_status = data
            if data.get("status") != "loading":
                self._startup_pending = False
            self.engineChanged.emit()
        elif event_type == "model_transfer":
            self._transfer = data
            self.transferChanged.emit()
            if not data["running"]:
                self.scanModels()
                if data.get("installedRuntime") and not self._shutting_down:
                    self._check_device()
                    if data.get("success") and (
                        not self._settings.get("auto_load_model", True)
                        or self._model_plan.get("missing")
                    ):
                        msg = "CUDA 运行库已就绪" if data["kind"] == "runtime" else "转写资源已就绪"
                        self.toast.emit(msg, "info")
                elif data.get("success"):
                    if data["kind"] == "tools":
                        self.toast.emit("媒体工具已就绪", "info")
                    elif (self._settings.get("auto_load_model", True)
                          and not self._model_plan.get("needsCudaRuntime")
                          and not self.queue.has_work() and not self._shutting_down):
                        self.reloadEngine()
                    else:
                        self.toast.emit("转写资源已就绪", "info")
        elif event_type == "storage_error":
            self.toast.emit(data["message"], "error")
        elif event_type == "queue_state":
            self._queue_state = data
            self.queueChanged.emit()
            self.countsChanged.emit()
            self._check_batch_transition()
        elif event_type == "settings":
            self._settings = data
            self.settingsChanged.emit()
            if self._selected_id:
                self._reload_selected_detail()
        elif event_type == "job":
            status_changed = self._job_model.upsert(data)
            if status_changed:
                self.countsChanged.emit()
            if data.get("id") == self._selected_id:
                st = data.get("status", "pending")
                # Fast-path lightweight progress update without re-reading disk JSON/settings
                if (
                    self._selected_detail.get("id") == self._selected_id
                    and st in ("pending", "queued", "extracting", "transcribing")
                    and self._selected_detail.get("status") != "completed"
                ):
                    self._selected_detail = {
                        **self._selected_detail,
                        "status": st,
                        "progress": float(data.get("progress") or 0.0),
                        "stage": data.get("stage", ""),
                        "partialText": data.get("partial_text", ""),
                        "errorMsg": data.get("error") or "",
                    }
                    self.selectedJobChanged.emit()
                else:
                    self._reload_selected_detail()
        elif event_type == "jobs_batch":
            self._job_model.append_batch(data)
            self.countsChanged.emit()
            self.jobsImported.emit(len(data))
        elif event_type == "jobs_reset":
            self._job_model.set_all(data)
            self.countsChanged.emit()
            if self._selected_id and not self.queue.get_job(self._selected_id):
                self._selected_id = ""
                self._selected_detail = {}
                self.selectedJobChanged.emit()
            elif self._selected_id:
                self._reload_selected_detail()
        elif event_type == "jobs_cleared":
            self._batch_active = False
            self._job_model.clear_all()
            self.countsChanged.emit()
            self.batchProgressChanged.emit()
            self._selected_id = ""
            self._selected_detail = {}
            self.selectedJobChanged.emit()
        elif event_type == "job_removed":
            rid = data.get("id", "")
            self._job_model.remove(rid)
            self.countsChanged.emit()
            if rid == self._selected_id:
                self._selected_id = ""
                self._selected_detail = {}
                self.selectedJobChanged.emit()

    def _load_engine_worker(self, force: bool) -> None:
        try:
            self.engine.load(
                load_settings(),
                force=force,
                on_status=lambda st: self._events.publish("engine", st),
            )
        except Exception as exc:
            logger.warning("Engine load error: %s", exc)
            self._events.publish("engine", self.engine.get_status())

    def _reload_selected_detail(self) -> None:
        if not self._selected_id:
            self._selected_detail = {}
            self.selectedJobChanged.emit()
            return
        job = self.queue.get_job(self._selected_id)
        if not job:
            self._selected_detail = {}
            self.selectedJobChanged.emit()
            return
        result = self.queue.get_job_result(self._selected_id)
        settings = self._settings
        formatted_txt = ""
        srt_text = ""
        sentences: list[dict[str, Any]] = []
        if result:
            formatted_txt, _, _ = export_content(
                result, "txt", settings, override_text=job.get("edited_text")
            )
            srt_text, _, _ = export_content(result, "srt", settings)
            for s in result.get("sentences") or []:
                sentences.append({
                    "startMs": int(s.get("start_ms", 0)),
                    "endMs": int(s.get("end_ms", 0)),
                    "timeLabel": _format_ms_short(int(s.get("start_ms", 0))),
                    "text": s.get("text", ""),
                    "langLabel": s.get("lang_label", ""),
                })
        media_url = ""
        src_path = job.get("source_path", "")
        if src_path and Path(src_path).exists():
            media_url = QUrl.fromLocalFile(src_path).toString()

        rtf = float(job.get("rtf") or 0.0)
        self._selected_detail = {
            "id": job.get("id", ""),
            "name": job.get("name", ""),
            "mediaType": job.get("media_type", "audio"),
            "mediaUrl": media_url,
            "sourcePath": src_path,
            "status": job.get("status", "pending"),
            "progress": float(job.get("progress") or 0.0),
            "stage": job.get("stage", ""),
            "partialText": job.get("partial_text", ""),
            "errorMsg": job.get("error") or "",
            "saveError": job.get("save_error") or "",
            "durationText": _format_duration((result or {}).get("dur_s") or job.get("dur_s")),
            "langLabel": (result or {}).get("primary_lang_label") or job.get("primary_lang_label") or "",
            "sentenceCount": len(sentences),
            "charCount": len(formatted_txt),
            "isEdited": job.get("edited_text") is not None,
            "confidenceText": f"{(result or {}).get('avg_confidence', 0) * 100:.1f}%" if (result or {}).get("avg_confidence") else "",
            "speedText": f"{result['processing_time_s']:.1f}s ({1.0 / rtf:.1f}x)" if (result and rtf > 0) else "",
            "plainText": formatted_txt,
            "srtText": srt_text,
            "sentences": sentences,
        }
        self.selectedJobChanged.emit()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @Property(QObject, constant=True)
    def jobModel(self) -> QObject:
        return self._job_model

    @Property(str, notify=rendererInfoChanged)
    def rendererName(self) -> str:
        return self._renderer_name

    @Property(bool, notify=win11RoundedChanged)
    def win11Rounded(self) -> bool:
        return self._win11_rounded

    @Property("QVariantMap", notify=engineChanged)
    def engineStatus(self) -> dict[str, Any]:
        st = self._engine_status
        gpu = st.get("gpu") or {}
        active_backend = st.get("active_backend", "auto")
        vram_text = ""
        if active_backend == "onnx_dml":
            dev_name = str(gpu.get("device_name") or "AMD").replace("AMD Radeon ", "Radeon ")
            if st.get("status") == "ready":
                mode = st.get("config", {}).get("decoder_mode", "aed")
                vram_text = "DirectML · " + mode.upper()
        else:
            if gpu.get("cuda_available") and gpu.get("vram_total_mb", 0) > 0:
                vram_text = f"{gpu['vram_used_mb'] / 1024:.1f} / {gpu['vram_total_mb'] / 1024:.0f} GB"
            dev_name = str(gpu.get("device_name") or "GPU").replace("NVIDIA GeForce ", "")
        return {
            "status": st.get("status", "idle"),
            "error": st.get("error") or "",
            "activeBackend": active_backend,
            "needsCudaRuntime": bool(st.get("needs_cuda_runtime")),
            "deviceName": dev_name,
            "vramText": vram_text,
            "cudaAvailable": bool(gpu.get("cuda_available")),
        }

    @Property(bool, notify=engineChanged)
    def startupPending(self) -> bool:
        return self._startup_pending

    @Property("QVariantMap", notify=countsChanged)
    def counts(self) -> dict[str, int]:
        return self._job_model.counts()

    @Property(bool, notify=fileDragActiveChanged)
    def fileDragActive(self) -> bool:
        return self._file_drag_active

    def _set_file_drag_active(self, active: bool) -> None:
        if active != self._file_drag_active:
            self._file_drag_active = active
            self.fileDragActiveChanged.emit()

    @Property("QVariantMap", notify=queueChanged)
    def queueState(self) -> dict[str, Any]:
        return self._queue_state

    @Property("QVariantMap", notify=settingsChanged)
    def settings(self) -> dict[str, Any]:
        return dict(self._settings)

    @Property(str, notify=selectedJobChanged)
    def selectedJobId(self) -> str:
        return self._selected_id

    @Property("QVariantMap", notify=selectedJobChanged)
    def selectedJob(self) -> dict[str, Any]:
        return self._selected_detail

    # ------------------------------------------------------------------
    # Slots called from QML
    # ------------------------------------------------------------------

    @Slot(result=str)
    def readLicense(self) -> str:
        try:
            return (BASE_DIR / "LICENSE").read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            logger.warning("Could not read LICENSE: %s", exc)
            self.toast.emit("无法读取程序目录中的 LICENSE 文件", "error")
            return ""

    @Slot(result="QVariantMap")
    def supportCodeUrls(self) -> dict[str, QUrl]:
        folder = BASE_DIR / "desktop" / "qml" / "support"
        paths = {key: folder / f"{key}.jpg" for key in ("alipay", "wechat")}
        paths = {key: path for key, path in paths.items() if path.is_file()}
        if not paths:
            legacy = BASE_DIR / "support.png"
            if not legacy.is_file():
                self.toast.emit("感谢你的支持！作者暂未添加收款码。", "info")
                return {}
            paths = {"custom": legacy}

        urls = {}
        for key, path in paths.items():
            if not QImageReader(str(path)).canRead():
                self.toast.emit("收款码图片无法读取", "error")
                continue
            urls[key] = QUrl.fromLocalFile(str(path))
        return urls

    @Slot(str)
    def selectJob(self, job_id: str) -> None:
        self._selected_id = job_id
        self._reload_selected_detail()

    @Slot(str, str)
    def setFilter(self, key: str, search: str) -> None:
        self._job_model.set_filter(key, search)

    @Slot("QVariantList", result=bool)
    def beginFileDrag(self, urls: list[QUrl]) -> bool:
        self._set_file_drag_active(any(url.isLocalFile() for url in urls))
        return self._file_drag_active

    @Slot()
    @Slot("QVariantList", result=bool)
    def finishFileDrag(self, urls: list[QUrl] | None = None) -> bool:
        self._set_file_drag_active(False)
        local = [url for url in urls or [] if url.isLocalFile()]
        if local:
            self.importPaths(local, True, False)
        return bool(local)

    @Slot("QVariantList", bool, bool)
    def importPaths(self, raw_paths: list[Any], recursive: bool, auto_start: bool) -> None:
        if auto_start and not self._models_ready():
            auto_start = False
        paths: list[str] = []
        for item in raw_paths:
            if isinstance(item, QUrl):
                paths.append(item.toLocalFile())
            else:
                s = str(item)
                if s.startswith("file:"):
                    paths.append(QUrl(s).toLocalFile())
                else:
                    paths.append(s)
        if not paths:
            return
        self.toast.emit("正在快速扫描并导入文件…", "info")

        def _bg_import() -> None:
            added, errors = self.queue.add_local_paths(paths, recursive=recursive, auto_start=auto_start)
            if added:
                self.toast.emit(f"已添加 {len(added)} 个音视频文件到队列", "info")
            elif errors:
                self.toast.emit(errors[0], "error")
            else:
                self.toast.emit("未发现新增的支持格式文件（可能已在队列中）", "info")

        self._imports.submit(_bg_import)

    def _owner_window(self):
        for win in reversed(self._chrome_windows):
            try:
                if win.isVisible():
                    return win
            except RuntimeError:
                continue
        app = QGuiApplication.instance()
        if app:
            active = app.focusWindow()
            if active and active.isVisible():
                return active
            for win in app.topLevelWindows():
                if win.isVisible():
                    return win
        return None

    @Slot()
    def pickImportFiles(self) -> None:
        if self._picking_import:
            return
        self._picking_import = True
        try:
            from PySide6.QtWidgets import QFileDialog

            title = "选择音视频文件"
            files, _ = run_centered_native_dialog(
                self._owner_window(),
                title,
                lambda: QFileDialog.getOpenFileNames(None, title, "", MEDIA_FILE_FILTER),
            )
            if files:
                self.importPaths(files, False, False)
        finally:
            self._picking_import = False

    @Slot()
    def pickImportFolder(self) -> None:
        if self._picking_import:
            return
        self._picking_import = True
        try:
            folder = self.pickDirectory("导入音视频文件夹")
            if folder:
                self.importPaths([folder], True, False)
        finally:
            self._picking_import = False

    @Slot(str, result=str)
    def pickDirectory(self, title: str) -> str:
        from PySide6.QtWidgets import QFileDialog

        return run_centered_native_dialog(
            self._owner_window(), title, lambda: QFileDialog.getExistingDirectory(None, title, "")
        )

    def _pick_save_path(self, title: str, initial: str, filters: str) -> tuple[str, str]:
        from PySide6.QtWidgets import QFileDialog

        return run_centered_native_dialog(
            self._owner_window(), title, lambda: QFileDialog.getSaveFileName(None, title, initial, filters)
        )

    @Slot(str)
    def importFolderUrl(self, folder_url: str) -> None:
        local = QUrl(folder_url).toLocalFile() if folder_url.startswith("file:") else folder_url
        if local:
            self.importPaths([local], True, False)

    @Slot("QVariantList")
    def importFileUrls(self, urls: list[Any]) -> None:
        self.importPaths(urls, False, False)

    @Slot()
    def startAll(self) -> None:
        if not self._models_ready():
            return
        self.queue.start_all()
        self.toast.emit("已开始批量转写队列", "info")

    @Slot()
    def togglePause(self) -> None:
        if self._queue_state.get("paused"):
            self.queue.resume_queue()
            self.toast.emit("已继续队列处理", "info")
        else:
            self.queue.pause_queue()
            self.toast.emit("已暂停队列（当前任务完成后暂停）", "info")

    @Slot()
    def clearCompleted(self) -> None:
        removed = self.queue.clear_completed()
        self.toast.emit(f"已清空 {removed} 个已完成任务", "info")

    @Slot()
    def tickBatchProgress(self) -> None:
        if self._batch_active:
            self.batchProgressChanged.emit()

    @Slot()
    def alertWindow(self) -> None:
        try:
            app = QGuiApplication.instance()
            if app and hasattr(app, "alert"):
                wins = app.topLevelWindows()
                if wins:
                    app.alert(wins[0], 0)
        except Exception:
            pass

    @Slot()
    def clearAll(self) -> None:
        removed = self.queue.clear_all()
        self.toast.emit(f"已一键清空全部 {removed} 个任务", "info")

    @Slot(str)
    def retryJob(self, job_id: str) -> None:
        if self._models_ready():
            self.queue.retry_job(job_id)

    @Slot(str)
    def cancelJob(self, job_id: str) -> None:
        self.queue.cancel_job(job_id)

    @Slot(str)
    def deleteJob(self, job_id: str) -> None:
        self.queue.remove_job(job_id)

    @Slot(str, str, result=bool)
    def saveEditedText(self, job_id: str, text: str) -> bool:
        if self.queue.update_job_text(job_id, text) is None:
            self.toast.emit("保存失败，修改尚未保存", "error")
            return False
        self.toast.emit("已保存文本修改", "info")
        return True

    @Slot(str)
    def copyText(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self.toast.emit("已复制到剪贴板", "info")

    @Slot(str)
    def copyJobTxt(self, job_id: str) -> None:
        job = self.queue.get_job(job_id)
        if not job:
            return
        res = self.queue.get_job_result(job_id)
        if not res:
            return
        txt, _, _ = export_content(res, "txt", self._settings, override_text=job.get("edited_text"))
        QGuiApplication.clipboard().setText(txt)
        self.toast.emit(f"已复制「{job['name']}」的 TXT 文本", "info")

    @Slot(str, str)
    def pickJobExportFile(self, job_id: str, fmt: str) -> None:
        job = self.queue.get_job(job_id)
        if not job:
            return
        suffix = "txt" if fmt == "txt_ts" else fmt
        selected, _ = self._pick_save_path(
            "保存转写文件", f"{job['stem']}.{suffix}", f"{suffix.upper()} (*.{suffix})"
        )
        if selected:
            if not Path(selected).suffix:
                selected += f".{suffix}"
            self.exportJobToFile(job_id, fmt, selected)

    @Slot(str, str, str)
    def exportJobToFile(self, job_id: str, fmt: str, target_url_or_path: str) -> None:
        job = self.queue.get_job(job_id)
        res = self.queue.get_job_result(job_id)
        if not job or not res:
            self.toast.emit("任务尚未完成识别", "error")
            return
        out = QUrl(target_url_or_path).toLocalFile() if target_url_or_path.startswith("file:") else target_url_or_path
        if not out:
            return
        try:
            override = job.get("edited_text") if fmt == "txt" else None
            content, ext, _ = export_content(res, fmt, self._settings, override_text=override)
            p = Path(out)
            if p.is_dir():
                p = export_unique(p, job["stem"], ext, content)
            else:
                write_text_atomic(p, content)
            self.toast.emit(f"已导出到 {p.name}", "info")
        except Exception as exc:
            self.toast.emit(f"导出失败: {exc}", "error")

    @Slot(str, str)
    def batchExportToDir(self, fmt: str, dir_url_or_path: str) -> None:
        out_dir = QUrl(dir_url_or_path).toLocalFile() if dir_url_or_path.startswith("file:") else dir_url_or_path
        if not out_dir:
            return
        completed = [j for j in self.queue.list_jobs() if j.get("status") == "completed"]
        if not completed:
            self.toast.emit("没有已完成的任务可导出", "error")
            return
        settings = dict(self._settings)
        self.toast.emit(f"正在后台批量导出 {len(completed)} 个文件…", "info")

        def _bg_export() -> None:
            try:
                target = Path(out_dir)
                target.mkdir(parents=True, exist_ok=True)
                count = 0
                exported_versions: dict[str, float] = {}
                for j in completed:
                    res = self.queue.get_job_result(j["id"])
                    if not res:
                        continue
                    override = j.get("edited_text") if fmt == "txt" else None
                    content, ext, _ = export_content(res, fmt, settings, override_text=override)
                    export_unique(target, j["stem"], ext, content)
                    count += 1
                    if fmt == "txt" or j.get("edited_text") is None:
                        exported_versions[j["id"]] = j["updated_at"]
                if count != len(completed):
                    self.toast.emit(f"已导出 {count} 个，{len(completed) - count} 个结果无法读取，保留全部任务", "error")
                    return
                retained = 0
                if settings.get("clear_exported_jobs"):
                    exported_versions.pop(self._selected_id, None)
                    retained = count - self.queue.remove_jobs(
                        list(exported_versions), exported_versions=exported_versions
                    )
                extra = f"，保留 {retained} 个任务" if retained else ""
                self.toast.emit(f"已批量导出 {count} 个文件到 {target}{extra}", "info")
            except Exception as exc:
                self.toast.emit(f"批量导出失败: {exc}", "error")

        threading.Thread(target=_bg_export, daemon=True, name="RecTextExport").start()

    @Slot(int, bool, bool, result="QVariantMap")
    def buildMergedPreview(
        self,
        blank_lines: int,
        include_title: bool,
        include_divider: bool,
    ) -> dict[str, Any]:
        return self._compute_merged_preview(blank_lines, include_title, include_divider, dict(self._settings))

    @Slot(int, bool, bool)
    def requestMergedPreview(
        self,
        blank_lines: int,
        include_title: bool,
        include_divider: bool,
    ) -> None:
        self._merge_req_id += 1
        req_id = self._merge_req_id
        settings = dict(self._settings)

        def _bg_merge() -> None:
            res = self._compute_merged_preview(blank_lines, include_title, include_divider, settings)
            if req_id == self._merge_req_id:
                self.mergedPreviewReady.emit(res)

        threading.Thread(target=_bg_merge, daemon=True, name="RecTextMerge").start()

    def _compute_merged_preview(
        self,
        blank_lines: int,
        include_title: bool,
        include_divider: bool,
        settings: dict[str, Any],
    ) -> dict[str, Any]:
        completed = [j for j in self.queue.list_jobs() if j.get("status") == "completed"]
        blank_lines = max(0, min(20, int(blank_lines)))
        blocks: list[str] = []
        total_chars = 0
        for j in completed:
            res = self.queue.get_job_result(j["id"])
            if not res:
                continue
            txt, _, _ = export_content(res, "txt", settings, override_text=j.get("edited_text"))
            txt = (txt or "").strip()
            if not txt:
                continue
            total_chars += len(txt)
            parts: list[str] = []
            if include_title:
                parts.append(f"【{j['stem']}】")
            parts.append(txt)
            blocks.append("\n".join(parts))

        if include_divider:
            pad = "\n" * max(1, blank_lines)
            sep = f"{pad}————————{pad}"
        else:
            sep = "\n" * (blank_lines + 1)

        merged = sep.join(blocks)
        return {
            "text": merged,
            "count": len(blocks),
            "charCount": total_chars,
            "suggestedName": self._suggest_merged_filename(settings, completed),
            "autoExportDir": (settings.get("merge_export_dir") or "").strip(),
        }

    def _suggest_merged_filename(
        self,
        settings: dict[str, Any] | None = None,
        completed_jobs: list[dict[str, Any]] | None = None,
    ) -> str:
        cfg = settings if settings is not None else self._settings
        if bool(cfg.get("merge_use_folder_name", True)):
            folder = _sanitize_filename(self.queue.get_last_import_folder_name())
            if not folder:
                jobs = completed_jobs if completed_jobs is not None else [
                    j for j in self.queue.list_jobs() if j.get("status") == "completed"
                ]
                parents: Counter[str] = Counter()
                for j in jobs:
                    src = j.get("source_path") or ""
                    if src:
                        pname = _sanitize_filename(Path(src).parent.name)
                        if pname:
                            parents[pname] += 1
                if parents:
                    folder = parents.most_common(1)[0][0]
            if folder:
                return f"{folder}.txt"
        return "合并文案.txt"

    @Slot(result=str)
    def suggestedMergedFileName(self) -> str:
        return self._suggest_merged_filename()

    @Slot(str, result=bool)
    def exportMergedText(self, content: str) -> bool:
        """Export merged TXT: direct-save to preset directory if configured, else open single modal native dialog."""
        if self._exporting_merged:
            return False
        self._exporting_merged = True
        try:
            suggested_name = self._suggest_merged_filename()
            preset_dir_str = (self._settings.get("merge_export_dir") or "").strip()

            if preset_dir_str:
                target_dir = Path(preset_dir_str)
                out_path = export_unique(target_dir, Path(suggested_name).stem, ".txt", content)
                self.toast.emit(f"已直接导出合并文案：{out_path.name}（{target_dir}）", "info")
                return True

            # Choose sensible starting directory for native Save dialog
            init_dir_str = self.queue.get_last_import_dir()
            init_dir = Path(init_dir_str) if init_dir_str and Path(init_dir_str).is_dir() else None
            if init_dir is None:
                for j in self.queue.list_jobs():
                    if j.get("status") == "completed" and j.get("source_path"):
                        cand = Path(j["source_path"]).parent
                        if cand.is_dir():
                            init_dir = cand
                            break
            if init_dir is None:
                desk = Path.home() / "Desktop"
                init_dir = desk if desk.is_dir() else Path.home()

            initial_path = str(init_dir / suggested_name)
            selected_path, selected_filter = self._pick_save_path(
                "保存合并文案",
                initial_path,
                "文本文件 (*.txt);;Markdown 文件 (*.md)",
            )
            if not selected_path:
                return False

            p = Path(selected_path)
            if p.suffix.lower() not in (".txt", ".md"):
                ext = ".md" if "md" in (selected_filter or "").lower() else ".txt"
                p = p.parent / f"{p.name}{ext}"
            write_text_atomic(p, content)
            self.toast.emit(f"已导出合并文案到 {p.name}", "info")
            return True
        except Exception as exc:
            self.toast.emit(f"导出失败: {exc}", "error")
            return False
        finally:
            self._exporting_merged = False

    @Slot(str, str)
    def exportMergedToFile(self, content: str, target_url_or_path: str) -> None:
        out = QUrl(target_url_or_path).toLocalFile() if target_url_or_path.startswith("file:") else target_url_or_path
        if not out:
            return
        try:
            p = Path(out)
            if p.suffix.lower() not in (".txt", ".md"):
                p = p.parent / f"{p.name}.txt"
            write_text_atomic(p, content)
            self.toast.emit(f"已导出合并文案到 {p.name}", "info")
        except Exception as exc:
            self.toast.emit(f"导出失败: {exc}", "error")

    @Slot("QVariantMap")
    def updateSettings(self, updates: dict[str, Any]) -> None:
        if self._transfer["running"] and any(key in updates for key in (
            "models_dir", "onnx_decoder_mode", "enable_vad", "enable_lid",
            "enable_punc", "return_timestamp",
        )):
            self.toast.emit("请先暂停下载", "error")
            return
        try:
            saved = save_settings(updates)
        except OSError as exc:
            self.toast.emit(f"设置保存失败：{exc}", "error")
            return
        self._settings = saved
        self.settingsChanged.emit()
        if self._selected_id and any(not key.startswith("ui_") for key in updates):
            self._reload_selected_detail()

    @Property("QVariantMap", notify=modelPlanChanged)
    def modelPlan(self):
        return self._model_plan

    @Property("QVariantMap", notify=transferChanged)
    def modelTransfer(self):
        return self._transfer

    def _models_ready(self):
        self.scanModels()
        if self._model_plan["backend"] == "auto" and not self._model_plan["error"]:
            self.toast.emit("正在检测显卡，请稍候", "info")
            return False
        if (self._transfer["running"] or self._model_plan["missing"] or self._model_plan["error"]
                or self._model_plan.get("needsCudaRuntime")
                or self._model_plan["needsFFmpeg"] or self._model_plan["backend"] == "auto"):
            self.modelsRequested.emit()
            return False
        return True

    @Slot()
    def scanModels(self):
        root = model_root(self._settings)
        backend = self._engine_status.get("active_backend", "auto")
        needs_cuda_runtime = backend == "pytorch" and not cuda_runtime_available()
        plan = {
            "root": str(root), "backend": backend, "missing": [], "error": "",
            "needsCudaRuntime": needs_cuda_runtime,
            "cudaRuntimeSize": _format_bytes(RUNTIME_SIZE),
            "needsFFmpeg": not find_tool("ffmpeg"), "needsProbe": not find_tool("ffprobe"),
            "toolsSize": _format_bytes(ARCHIVE_SIZE),
        }
        try:
            if backend == "auto":
                plan["error"] = self._engine_status.get("error") or ""
            else:
                missing = missing_files(root, backend, self._settings)
                size = sum(file_info(name)[1] for name in missing)
                labels = {"FireRedASR2-AED": "语音识别", "FireRedLID": "方言分类",
                          "FireRedVAD": "语音分段", "FireRedPunc": "智能标点"}
                modules = dict.fromkeys(labels[name.split("/")[0].removesuffix("-ONNX")] for name in missing)
                plan.update(missing=missing, size=_format_bytes(size), modules="、".join(modules))
        except (ValueError, OSError) as exc:
            plan["error"] = str(exc)
        if not self._transfer["running"] and self._transfer["message"]:
            kind = self._transfer["kind"]
            prev_root = Path(self._model_plan.get("root", str(root)))
            if ((kind == "runtime" and not plan["needsCudaRuntime"])
                    or (kind == "models" and (not plan["missing"] or root != prev_root))
                    or (kind == "setup" and ((not plan["missing"] and not plan["needsCudaRuntime"] and not plan["needsFFmpeg"]) or root != prev_root))
                    or (kind == "tools" and not (plan["needsFFmpeg"] or plan["needsProbe"]))):
                self._transfer = {"running": False, "message": "", "progress": 0.0, "kind": ""}
                self.transferChanged.emit()
        self._model_plan = plan
        self.modelPlanChanged.emit()

    @Slot()
    def retryEngine(self):
        if self._engine_status.get("active_backend", "auto") == "auto":
            if self._engine_status.get("status") != "loading":
                self._check_device()
        else:
            self.reloadEngine()

    @Slot()
    def toggleModelDownload(self):
        self._download("models")

    @Slot()
    def toggleToolsDownload(self):
        self._download("tools")

    @Slot()
    def toggleRuntimeDownload(self):
        self._download("runtime")

    @Slot()
    def toggleSetupDownload(self):
        self._download("setup")

    def _download(self, kind):
        if self._transfer["running"]:
            if kind == "setup" or kind == self._transfer["kind"]:
                self._transfer_cancel.set()
            return
        if self.queue.has_work() or self._engine_status.get("status") == "loading":
            self.toast.emit("请在队列空闲且模型加载结束后重试", "error")
            return
        self.scanModels()
        plan = self._model_plan
        if kind != "tools" and (plan["backend"] == "auto" or plan["error"]):
            return
        runtime = kind in ("setup", "runtime") and bool(plan.get("needsCudaRuntime"))
        paths = plan["missing"] if kind in ("setup", "models") else []
        tools = (kind in ("setup", "tools") and plan["needsFFmpeg"]) or (kind == "tools" and plan["needsProbe"])
        if not paths and not tools and not runtime:
            return
        active = [name for name, flag in (("runtime", runtime), ("tools", tools), ("models", bool(paths))) if flag]
        kind = "setup" if len(active) > 1 else active[0]
        runtime_size = RUNTIME_SIZE if runtime else 0
        tools_size = ARCHIVE_SIZE if tools else 0
        total = runtime_size + tools_size + sum(file_info(path)[1] for path in paths)
        root = model_root(self._settings)
        self._transfer_cancel.clear()
        self._transfer = {"running": True, "message": "准备下载", "progress": 0.0, "kind": kind}
        self.transferChanged.emit()

        def worker():
            last_update = 0.0

            def report(name, done, stage_size):
                nonlocal last_update
                now = time.monotonic()
                if now - last_update < 0.15 and done != stage_size:
                    return
                last_update = now
                self._events.publish("model_transfer", {
                    "running": True, "message": name, "progress": (offset + done) / total, "kind": kind,
                })

            paused = False
            installed_runtime = False
            offset = 0
            try:
                if runtime:
                    install_cuda_runtime(self._transfer_cancel, report)
                    installed_runtime = True
                    offset += runtime_size
                if tools:
                    install_media_tools(self._transfer_cancel, report)
                    offset += tools_size
                if paths:
                    download_models(root, paths, self._transfer_cancel, report)
            except InterruptedError:
                paused = True
                message = "已暂停，可继续下载"
            except Exception as exc:
                logger.exception("%s download failed", kind)
                message = f"下载失败：{exc}"
            else:
                message = ""
            self._events.publish("model_transfer", {
                "running": False, "message": message, "success": not message,
                "progress": 0.0, "kind": kind, "paused": paused,
                "installedRuntime": installed_runtime,
            })

        threading.Thread(target=worker, daemon=True, name="ResourceDownload").start()

    @Slot()
    def reloadEngine(self) -> None:
        if self.queue.has_work() or self._engine_status.get("status") == "loading" or self._transfer["running"]:
            self.toast.emit("请在队列空闲且模型加载结束后重试", "error")
            return
        self.scanModels()
        if self._model_plan["backend"] == "auto":
            self._check_device()
            return
        if self._model_plan["missing"] or self._model_plan["error"] or self._model_plan.get("needsCudaRuntime"):
            self.modelsRequested.emit()
            return
        if self._engine_status.get("needs_cuda_runtime"):
            self._check_device()
            return
        self._engine_status = {**self._engine_status, "status": "loading"}
        self.engineChanged.emit()
        self.toast.emit("正在加载 FireRedASR2S 模型到显卡…", "info")
        threading.Thread(target=self._load_engine_worker, args=(True,), daemon=True).start()

    @Slot()
    def unloadEngine(self) -> None:
        if self.queue.has_work() or self._engine_status.get("status") == "loading":
            self.toast.emit("请在队列空闲且模型加载结束后释放显存", "error")
            return
        try:
            self.engine.unload(on_status=lambda st: self._events.publish("engine", st))
        except RuntimeError as exc:
            self.toast.emit(str(exc), "error")
            return
        self.toast.emit("已卸载模型并释放显存", "info")

    @Slot(str, result=str)
    def defaultExportName(self, fmt: str) -> str:
        stem = Path(self._selected_detail.get("name") or "transcript").stem
        ext_map = {
            "txt": ".txt",
            "txt_ts": ".timestamp.txt",
            "srt": ".srt",
            "vtt": ".vtt",
            "json": ".json",
        }
        return f"{stem}{ext_map.get(fmt, '.txt')}"

    @Slot(str, result=str)
    def urlToLocalPath(self, url: str) -> str:
        return QUrl(url).toLocalFile() if url.startswith("file:") else url
