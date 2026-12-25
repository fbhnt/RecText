from __future__ import annotations

import logging
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .config import FIRERED_REPO_DIR, format_lang_label
from .cuda_runtime import cuda_runtime_available
from .gpu import probe_device, resolve_device
from .models import missing_files, model_root, prefers_amd

logger = logging.getLogger("rectext.engine")

# Ensure FireRedASR2S package is importable without requiring pip editable install
if str(FIRERED_REPO_DIR) not in sys.path:
    sys.path.insert(0, str(FIRERED_REPO_DIR))


def get_gpu_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "cuda_available": False,
        "device_name": "GPU",
        "vram_total_mb": 0,
        "vram_used_mb": 0,
        "vram_reserved_mb": 0,
    }
    if not cuda_runtime_available():
        return info
    try:
        import torch

        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            info["cuda_available"] = True
            info["device_name"] = props.name
            info["vram_total_mb"] = round(props.total_memory / (1024 * 1024))
            info["vram_used_mb"] = round(torch.cuda.memory_allocated(0) / (1024 * 1024))
            info["vram_reserved_mb"] = round(torch.cuda.memory_reserved(0) / (1024 * 1024))
    except Exception as exc:
        logger.debug("Unable to query GPU info: %s", exc)
    return info


class FireRedEngine:
    """Thread-safe wrapper around FireRedASR2S with segment-level progress & cancellation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._in_use = False
        self._status = "idle"  # idle | loading | ready | error
        self._error: str | None = None
        self._loaded_config: dict[str, Any] = {}
        self._load_time_s: float = 0.0
        self.vad = None
        self.lid = None
        self.asr = None
        self.punc = None
        self._active_signature: tuple[Any, ...] | None = None
        self._active_backend = "auto"
        self._startup_device = None
        self._needs_cuda_runtime: bool = False
        self._models_dir = model_root({})
        self._gpu_info: dict[str, Any] = {
            "cuda_available": False,
            "device_name": "GPU",
            "vram_total_mb": 0,
            "vram_used_mb": 0,
            "vram_reserved_mb": 0,
        }

    def detect_device(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Pin the desktop session to the device verified at this startup."""
        with self._lock:
            self._models_dir = model_root(settings)
            backend, adapter = probe_device(prefers_amd(self._models_dir, settings))
            self._active_backend = backend
            if backend == "pytorch" and adapter is not None:
                self._startup_device = None
                self._needs_cuda_runtime = True
                self._gpu_info = {
                    "device_name": adapter.name,
                    "cuda_available": False,
                    "vram_total_mb": adapter.memory_mb,
                    "vram_used_mb": 0,
                    "vram_reserved_mb": 0,
                }
            else:
                self._startup_device = (backend, adapter)
                self._needs_cuda_runtime = False
                self._gpu_info = get_gpu_info() if adapter is None else {
                    "device_name": adapter.name, "device_id": adapter.index,
                    "cuda_available": False, "vram_total_mb": adapter.memory_mb,
                }
            self._status = "idle"
            self._error = None
            return self.get_status(refresh_gpu=False)

    @staticmethod
    def _config_signature(settings: dict[str, Any]) -> tuple[Any, ...]:
        return (
            settings.get("backend", "auto"),
            settings.get("models_dir", ""),
            settings.get("onnx_decoder_mode", "aed"),
            bool(settings.get("use_half", True)),
            bool(settings.get("enable_vad", True)),
            bool(settings.get("enable_lid", True)),
            bool(settings.get("enable_punc", True)),
            bool(settings.get("return_timestamp", True)),
            int(settings.get("beam_size", 3)),
            round(float(settings.get("vad_speech_threshold", 0.4)), 3),
            round(float(settings.get("vad_max_speech_s", 20.0)), 1),
            round(float(settings.get("vad_min_silence_s", 0.2)), 2),
        )

    def check_models_present(self) -> dict[str, bool]:
        root = self._models_dir
        return {
            "asr_aed": (root / "FireRedASR2-AED" / "model.pth.tar").is_file(),
            "asr_onnx": (root / "FireRedASR2-AED-ONNX" / "encoder.int8.onnx").is_file(),
            "lid_onnx": (root / "FireRedLID-ONNX" / "fireredlid_encoder" / "fireredlid_encoder.onnx").is_file(),
            "vad": (root / "FireRedVAD" / "VAD" / "model.pth.tar").is_file(),
            "lid": (root / "FireRedLID" / "model.pth.tar").is_file(),
            "punc": (root / "FireRedPunc" / "model.pth.tar").is_file(),
        }

    def get_status(self, refresh_gpu: bool = True) -> dict[str, Any]:
        models = self.check_models_present()
        if refresh_gpu and self._active_backend == "pytorch" and not self._needs_cuda_runtime:
            self._gpu_info = get_gpu_info()
        return {
            "status": self._status,
            "error": self._error,
            "load_time_s": round(self._load_time_s, 2),
            "active_backend": self._active_backend,
            "needs_cuda_runtime": self._needs_cuda_runtime,
            "modules_loaded": {
                "asr": self.asr is not None,
                "vad": self.vad is not None,
                "lid": self.lid is not None,
                "punc": self.punc is not None,
            },
            "models_present": models,
            "config": self._loaded_config,
            "gpu": dict(self._gpu_info),
        }

    def load(
        self,
        settings: dict[str, Any],
        force: bool = False,
        on_status: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        sig = self._config_signature(settings)
        with self._lock:
            if not force and self._status == "ready" and self._active_signature == sig:
                return
            if self._in_use:
                raise RuntimeError("正在转写，不能重新加载模型")

            self._status = "loading"
            self._error = None
            self._loaded_config = {}
            if self._startup_device is None:
                self._active_backend = "auto"
                self._gpu_info = {"device_name": "GPU", "cuda_available": False}
            if on_status:
                on_status(self.get_status())

            t0 = time.time()
            try:
                self._unload_unlocked()

                enable_vad = bool(settings.get("enable_vad", True))
                enable_lid = bool(settings.get("enable_lid", True))
                enable_punc = bool(settings.get("enable_punc", True))
                return_timestamp = bool(settings.get("return_timestamp", True))

                if self._needs_cuda_runtime:
                    if not cuda_runtime_available():
                        raise RuntimeError("缺少 NVIDIA CUDA 运行库，请先补齐转写资源")
                    self._needs_cuda_runtime = False
                elif (
                    self._startup_device is None
                    and settings.get("backend", "auto") == "pytorch"
                    and not cuda_runtime_available()
                ):
                    raise RuntimeError("缺少 NVIDIA CUDA 运行库，请先补齐转写资源")

                import torch
                from fireredasr2s.fireredasr2 import FireRedAsr2, FireRedAsr2Config
                from fireredasr2s.fireredlid import FireRedLid, FireRedLidConfig
                from fireredasr2s.fireredpunc import FireRedPunc, FireRedPuncConfig
                from fireredasr2s.fireredvad import FireRedVad, FireRedVadConfig

                request = settings.get("backend", "auto")
                root = self._models_dir = model_root(settings)
                self._active_backend, adapter = self._startup_device or resolve_device(
                    request, torch.cuda.is_available(), prefers_amd(root, settings),
                )
                use_cuda = self._active_backend == "pytorch"
                if use_cuda:
                    self._gpu_info = get_gpu_info()
                    torch.backends.cuda.matmul.allow_tf32 = True
                    torch.backends.cudnn.allow_tf32 = True
                    torch.backends.cudnn.benchmark = False
                    torch.set_float32_matmul_precision("high")
                else:
                    self._gpu_info = {
                        "device_name": adapter.name, "device_id": adapter.index,
                        "cuda_available": False, "vram_total_mb": adapter.memory_mb,
                    }
                missing = missing_files(root, self._active_backend, settings)
                if missing:
                    hint = "，可在设置中关闭语种与方言识别" if all(
                        name.startswith("FireRedLID") for name in missing
                    ) else ""
                    raise FileNotFoundError(f"缺少模型文件或大小不符：{missing[0]}{hint}")
                logger.info("Backend: %s, GPU: %s", self._active_backend, self._gpu_info)
                user_half = bool(settings.get("use_half", True))
                auto_half = use_cuda and not user_half and self._gpu_info["vram_total_mb"] <= 10500
                use_half = use_cuda and (user_half or auto_half)
                mode = settings.get("onnx_decoder_mode", "aed") if not use_cuda else "aed"
                vad_dir = root / "FireRedVAD" / "VAD"
                lid_dir = root / ("FireRedLID" if use_cuda else "FireRedLID-ONNX")
                asr_dir = root / ("FireRedASR2-AED" if use_cuda else "FireRedASR2-AED-ONNX")
                punc_dir = root / "FireRedPunc"

                asr_cfg = FireRedAsr2Config(
                    use_gpu=True,
                    use_half=use_half,
                    beam_size=max(1, int(settings.get("beam_size", 3))),
                    nbest=1,
                    decode_max_len=0,
                    softmax_smoothing=1.25,
                    aed_length_penalty=0.6,
                    eos_penalty=1.0,
                    return_timestamp=return_timestamp,
                    raise_on_error=True,
                )

                def _load_vad():
                    vad_cfg = FireRedVadConfig(
                        use_gpu=False,
                        smooth_window_size=5,
                        speech_threshold=float(settings.get("vad_speech_threshold", 0.4)),
                        min_speech_frame=20,
                        max_speech_frame=max(100, int(float(settings.get("vad_max_speech_s", 20.0)) * 100)),
                        min_silence_frame=max(5, int(float(settings.get("vad_min_silence_s", 0.2)) * 100)),
                        merge_silence_frame=0,
                        extend_speech_frame=0,
                        chunk_max_frame=30000,
                    )
                    logger.info("Loading FireRedVAD from %s", vad_dir)
                    return FireRedVad.from_pretrained(str(vad_dir), vad_cfg)

                def _load_lid():
                    if not use_cuda:
                        from .onnx_engine import OnnxLid
                        return OnnxLid(lid_dir, adapter)
                    lid_cfg = FireRedLidConfig(use_gpu=True, use_half=use_half)
                    logger.info("Loading FireRedLID from %s (half=%s)", lid_dir, use_half)
                    return FireRedLid.from_pretrained(str(lid_dir), lid_cfg)

                def _load_asr():
                    if not use_cuda:
                        from .onnx_engine import OnnxAsr
                        return OnnxAsr(asr_dir, adapter, mode, asr_cfg.beam_size, return_timestamp)
                    logger.info("Loading FireRedASR2-AED from %s (half=%s)", asr_dir, use_half)
                    return FireRedAsr2.from_pretrained("aed", str(asr_dir), asr_cfg)

                def _load_punc():
                    punc_cfg = FireRedPuncConfig(use_gpu=use_cuda, use_half=use_half)
                    logger.info("Loading FireRedPunc from %s (half=%s)", punc_dir, use_half)
                    return FireRedPunc.from_pretrained(str(punc_dir), punc_cfg)

                # Load enabled models concurrently to overlap disk I/O & CPU deserialization
                with ThreadPoolExecutor(max_workers=4, thread_name_prefix="ModelLoad") as pool:
                    futs: dict[str, Any] = {"asr": pool.submit(_load_asr)}
                    if enable_vad:
                        futs["vad"] = pool.submit(_load_vad)
                    if enable_lid:
                        futs["lid"] = pool.submit(_load_lid)
                    if enable_punc:
                        futs["punc"] = pool.submit(_load_punc)

                    self.asr = futs["asr"].result()
                    self.vad = futs["vad"].result() if "vad" in futs else None
                    self.lid = futs["lid"].result() if "lid" in futs else None
                    self.punc = futs["punc"].result() if "punc" in futs else None

                self._load_time_s = time.time() - t0
                self._active_signature = sig
                self._loaded_config = {
                    "backend": self._active_backend,
                    "decoder_mode": mode,
                    "use_gpu": True,
                    "use_half": use_half,
                    "auto_half": auto_half,
                    "enable_vad": enable_vad,
                    "enable_lid": enable_lid,
                    "enable_punc": enable_punc,
                    "return_timestamp": return_timestamp,
                    "beam_size": asr_cfg.beam_size,
                }
                self._status = "ready"
                logger.info("FireRedASR2S loaded in %.2fs", self._load_time_s)
            except Exception as exc:
                self._unload_unlocked()
                self._status = "error"
                self._error = str(exc)
                logger.exception("Failed to load FireRedASR2S")
                raise
            finally:
                if on_status:
                    on_status(self.get_status())

    def _unload_unlocked(self) -> None:
        self.vad = None
        self.lid = None
        self.asr = None
        self.punc = None
        self._active_signature = None
        try:
            import gc

            gc.collect()
            torch = sys.modules.get("torch")
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
        if self._gpu_info.get("cuda_available") and not self._needs_cuda_runtime:
            self._gpu_info = get_gpu_info()

    def unload(self, on_status: Callable[[dict[str, Any]], None] | None = None) -> None:
        with self._lock:
            if self._in_use:
                raise RuntimeError("正在转写，不能释放显存")
            self._unload_unlocked()
            self._status = "idle"
            self._error = None
            self._loaded_config = {}
            if on_status:
                on_status(self.get_status())

    def transcribe(
        self,
        wav_path: str,
        uttid: str,
        settings: dict[str, Any],
        on_progress: Callable[[float, str, str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Run VAD -> ASR -> LID -> Punc pipeline with progress callbacks.

        on_progress(progress_0_to_1, stage_message, partial_text)
        """
        # Loading and acquiring the models must be one operation. Keep them
        # pinned across VAD, batch boundaries and punctuation, not just CUDA calls.
        with self._lock:
            if self._in_use:
                raise RuntimeError("已有转写任务正在执行")
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("任务已取消")
            self.load(settings)
            self._in_use = True
        try:
            return self._transcribe(wav_path, uttid, settings, on_progress, cancel_event)
        finally:
            with self._lock:
                self._in_use = False

    def _transcribe(
        self, wav_path: str, uttid: str, settings: dict[str, Any],
        on_progress: Callable[[float, str, str], None] | None,
        cancel_event: threading.Event | None,
    ) -> dict[str, Any]:
        import soundfile as sf

        t_start = time.time()

        wav_np, sample_rate = sf.read(wav_path, dtype="int16")
        if wav_np.ndim > 1:
            wav_np = wav_np.mean(axis=1).astype("int16")
        dur_s = float(wav_np.shape[0]) / float(sample_rate)
        assert sample_rate == 16000, f"Expected 16kHz audio, got {sample_rate}Hz"

        enable_vad = self.vad is not None and bool(settings.get("enable_vad", True))
        enable_lid = self.lid is not None and bool(settings.get("enable_lid", True))
        enable_punc = self.punc is not None and bool(settings.get("enable_punc", True))
        return_timestamp = bool(settings.get("return_timestamp", True))
        asr_batch_size = max(1, int(settings.get("asr_batch_size", 8)))
        amd = self._active_backend == "onnx_dml"
        gpu_now = self._gpu_info if amd else get_gpu_info()
        if amd:
            asr_batch_size = min(asr_batch_size, 4)
        if gpu_now.get("cuda_available") and 0 < gpu_now.get("vram_total_mb", 0) <= 10500:
            cap = 4 if self._loaded_config.get("use_half") else 2
            asr_batch_size = min(asr_batch_size, cap)
        punc_batch_size = max(1, int(settings.get("punc_batch_size", 16)))

        def _check_cancel() -> None:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("任务已取消")

        # 1. VAD (pass in-memory waveform to avoid redundant disk read)
        _check_cancel()
        if enable_vad:
            if on_progress:
                on_progress(0.08, "正在进行语音活动检测 (VAD)...", "")
            vad_result, _ = self.vad.detect((wav_np, sample_rate))
            _check_cancel()
            vad_segments = vad_result.get("timestamps", [])
        else:
            # Split into 20s chunks if VAD is disabled to avoid OOM on long audio
            chunk_s = max(5.0, float(settings.get("vad_max_speech_s", 20.0)))
            vad_segments = []
            cur = 0.0
            while cur < dur_s:
                nxt = min(dur_s, cur + chunk_s)
                if nxt - cur > 0.1:
                    vad_segments.append((cur, nxt))
                cur = nxt
            vad_result = {"timestamps": vad_segments}

        if not vad_segments:
            return {
                "uttid": uttid,
                "text": "",
                "sentences": [],
                "vad_segments_ms": [],
                "dur_s": round(dur_s, 3),
                "words": [],
                "languages": [],
                "primary_lang": None,
                "primary_lang_label": "",
                "avg_confidence": 0.0,
                "processing_time_s": round(time.time() - t_start, 3),
                "rtf": 0.0,
            }

        # 2. ASR + LID in length-sorted windowed batches (minimizes padding waste while preserving streaming preview)
        valid_segs: list[tuple[int, str, Any]] = []
        for idx, (start_s, end_s) in enumerate(vad_segments):
            s_idx = int(start_s * sample_rate)
            e_idx = int(end_s * sample_rate)
            wav_seg = wav_np[s_idx:e_idx]
            if len(wav_seg) < 160:
                continue
            seg_uttid = f"{uttid}_s{int(start_s * 1000)}_e{int(end_s * 1000)}"
            valid_segs.append((idx, seg_uttid, wav_seg))

        total_segs = len(valid_segs)
        indexed_results: list[tuple[int, dict[str, Any], dict[str, Any] | None]] = []
        preview_tail = ""
        done_segs = 0

        window_size = max(asr_batch_size * 8, 32)
        for win_start in range(0, total_segs, window_size):
            window = valid_segs[win_start : win_start + window_size]
            # Sort within window by duration so each batch has similar lengths -> minimal padding waste
            window_sorted = sorted(window, key=lambda item: len(item[2]))
            win_collected: list[tuple[int, dict[str, Any], dict[str, Any] | None]] = []

            b_start = 0
            while b_start < len(window_sorted):
                _check_cancel()
                chunk = window_sorted[b_start : b_start + asr_batch_size]
                batch_indices = [item[0] for item in chunk]
                batch_uttids = [item[1] for item in chunk]
                batch_wavs = [(sample_rate, item[2]) for item in chunk]

                if on_progress:
                    frac = 0.12 + 0.72 * (done_segs / max(1, total_segs))
                    on_progress(frac, f"语音识别中 ({min(done_segs + 1, total_segs)}/{total_segs} 段)", preview_tail)

                try:
                    if amd:
                        batch_asr_res = self.asr.transcribe(
                            batch_uttids, batch_wavs, cancel_event, lid=self.lid if enable_lid else None,
                        )
                    else:
                        batch_asr_res = self.asr.transcribe(batch_uttids, batch_wavs)
                    if not batch_asr_res or [r.get("uttid") for r in batch_asr_res] != batch_uttids:
                        raise RuntimeError("语音识别返回的音频段不完整或顺序错误")
                except RuntimeError as exc:
                    _check_cancel()
                    if len(chunk) == 1:
                        raise
                    asr_batch_size = max(1, len(chunk) // 2)
                    logger.warning("ASR failed, retrying with batch size %d: %s", asr_batch_size, exc)
                    continue
                _check_cancel()
                lid_by_id = {}
                if enable_lid and not amd:
                    lid_batch = self.lid.process(batch_uttids, batch_wavs)
                    lid_by_id = {r["uttid"]: r for r in lid_batch or []}

                for orig_idx, a_res in zip(batch_indices, batch_asr_res, strict=True):
                    txt = (a_res.get("text") or "").strip()
                    if not txt or re.search(r"(<blank>)|(<sil>)", txt):
                        continue
                    lid_result = a_res.get("lid") if amd else lid_by_id.get(a_res["uttid"])
                    win_collected.append((orig_idx, a_res, lid_result))

                b_start += len(chunk)
                done_segs += len(chunk)
                if on_progress:
                    # Preview latest chronological text in this window
                    preview_chunk = "".join(
                        item[1]["text"].strip() for item in sorted(win_collected, key=lambda x: x[0])
                    )
                    preview_all = (preview_tail + preview_chunk)[-400:]
                    frac = 0.12 + 0.72 * (done_segs / max(1, total_segs))
                    on_progress(frac, f"语音识别中 ({done_segs}/{total_segs} 段)", preview_all)

            win_collected.sort(key=lambda x: x[0])
            for item in win_collected:
                indexed_results.append(item)
                preview_tail = (preview_tail + item[1]["text"].strip())[-400:]

        indexed_results.sort(key=lambda x: x[0])
        asr_results = [item[1] for item in indexed_results]
        lid_results = [item[2] for item in indexed_results]

        _check_cancel()

        # 3. Punctuation restoration
        if enable_punc and asr_results:
            if on_progress:
                on_progress(0.88, "正在智能添加标点符号...", preview_tail)
            punc_results: list[dict[str, Any]] = []
            b_text: list[str] = []
            b_uttid: list[str] = []
            b_ts: list[Any] = []
            for j, a_res in enumerate(asr_results):
                b_text.append(a_res["text"])
                b_uttid.append(a_res["uttid"])
                if return_timestamp:
                    b_ts.append(a_res.get("timestamp", []))
                is_last = j == len(asr_results) - 1
                if len(b_text) < punc_batch_size and not is_last:
                    continue
                _check_cancel()
                if return_timestamp:
                    b_punc = self.punc.process_with_timestamp(b_ts, b_uttid)
                else:
                    b_punc = self.punc.process(b_text, b_uttid)
                _check_cancel()
                if not b_punc or [r.get("uttid") for r in b_punc] != b_uttid:
                    raise RuntimeError("标点恢复返回的音频段不完整或顺序错误")
                punc_results.extend(b_punc)
                b_text = []
                b_uttid = []
                b_ts = []
        else:
            punc_results = asr_results

        # 4. Merge sentences, timestamps, languages & words
        if on_progress:
            on_progress(0.96, "正在整理时间戳与文本...", preview_tail)
        _check_cancel()

        sentences: list[dict[str, Any]] = []
        words: list[dict[str, Any]] = []
        lang_counter: Counter[str] = Counter()
        confs: list[float] = []

        for a_res, p_res, l_res in zip(asr_results, punc_results, lid_results, strict=True):
            _check_cancel()
            parts = a_res["uttid"].split("_")
            start_ms = int(parts[-2][1:])
            end_ms = int(parts[-1][1:])
            conf = float(a_res.get("confidence", 0.0) or 0.0)
            if conf > 0:
                confs.append(conf)
            lang_code = l_res.get("lang") if l_res else None
            lang_conf = float(l_res.get("confidence", 0.0) or 0.0) if l_res else 0.0
            if lang_code:
                lang_counter[lang_code] += 1

            if return_timestamp and enable_punc and p_res.get("punc_sentences"):
                punc_sents = p_res["punc_sentences"] or []
                for i, ps in enumerate(punc_sents):
                    s_ms = start_ms if i == 0 else start_ms + int(ps["start_s"] * 1000)
                    e_ms = end_ms if i == len(punc_sents) - 1 else start_ms + int(ps["end_s"] * 1000)
                    sentences.append({
                        "start_ms": s_ms,
                        "end_ms": max(s_ms, e_ms),
                        "text": ps["punc_text"],
                        "asr_confidence": round(conf, 4),
                        "lang": lang_code,
                        "lang_label": format_lang_label(lang_code),
                        "lang_confidence": round(lang_conf, 4),
                    })
            else:
                text_val = (p_res.get("punc_text") or a_res["text"]) if enable_punc else a_res["text"]
                sentences.append({
                    "start_ms": start_ms,
                    "end_ms": max(start_ms, end_ms),
                    "text": text_val,
                    "asr_confidence": round(conf, 4),
                    "lang": lang_code,
                    "lang_label": format_lang_label(lang_code),
                    "lang_confidence": round(lang_conf, 4),
                })

            if "timestamp" in a_res:
                for w, ws, we in a_res["timestamp"]:
                    words.append({
                        "start_ms": int(ws * 1000 + start_ms),
                        "end_ms": int(we * 1000 + start_ms),
                        "text": w,
                    })

        full_text = "".join(s["text"] for s in sentences)
        full_text = re.sub(r"([.,!?])\s*([a-zA-Z])", r"\1 \2", full_text).strip()

        processing_time_s = time.time() - t_start
        rtf = (processing_time_s / dur_s) if dur_s > 0 else 0.0
        primary_lang = lang_counter.most_common(1)[0][0] if lang_counter else None
        languages = [
            {"code": code, "label": format_lang_label(code), "count": cnt}
            for code, cnt in lang_counter.most_common()
        ]

        return {
            "uttid": uttid,
            "text": full_text,
            "sentences": sentences,
            "vad_segments_ms": [[int(s * 1000), int(e * 1000)] for s, e in vad_result.get("timestamps", [])],
            "dur_s": round(dur_s, 3),
            "words": words,
            "languages": languages,
            "primary_lang": primary_lang,
            "primary_lang_label": format_lang_label(primary_lang),
            "avg_confidence": round(sum(confs) / len(confs), 4) if confs else 0.0,
            "processing_time_s": round(processing_time_s, 3),
            "rtf": round(rtf, 4),
        }
