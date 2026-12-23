"""DirectML adapters for the shared FireRed transcription pipeline."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .gpu import Adapter

DML = "DmlExecutionProvider"


def _session(path: Path, adapter: Adapter | None):
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise RuntimeError("缺少 AMD 运行库 onnxruntime-directml") from exc
    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.log_severity_level = 3
    if adapter is None:
        # Only the autoregressive ASR decoder is CPU-assisted. Its KV state
        # otherwise crosses the device boundary on every generated token.
        options.intra_op_num_threads = min(8, max(2, (os.cpu_count() or 4) // 2))
        return ort.InferenceSession(str(path), sess_options=options,
                                    providers=["CPUExecutionProvider"], enable_fallback=0)
    if adapter.vendor != 0x1002 or DML not in ort.get_available_providers():
        raise RuntimeError("需要 AMD 显卡和 DirectML 运行库")
    options.enable_mem_pattern = False
    options.add_session_config_entry("session.record_ep_graph_assignment_info", "1")
    session = ort.InferenceSession(
        str(path), sess_options=options, enable_fallback=0,
        providers=[(DML, {"device_id": str(adapter.index)})],
    )
    # ORT can register DML while partitioning unsupported ops onto CPU.
    # Require actual matrix multiplication on the chosen GPU, not just a copy.
    if DML not in session.get_providers() or not any(
        "MatMul" in node.op_type or node.op_type == "Gemm"
        for group in session.get_provider_graph_assignment_info() if group.ep_name == DML
        for node in group.get_nodes()
    ):
        raise RuntimeError(f"{path.name} 未能使用 AMD 显卡计算，已阻止纯 CPU 转写")
    return session


def _log_probs(logits):
    values = logits.astype(np.float32, copy=False) / 1.25
    values -= values.max(axis=-1, keepdims=True)
    return values - np.log(np.exp(values).sum(axis=-1, keepdims=True))


def _beam_search(decoder, encoded, mask, width, max_steps, cancel):
    """Batch sibling beams and reindex each decoder layer's cache after pruning."""
    sos, eos = 3, 4
    prefixes = np.array([[sos]], dtype=np.int64)
    scores = np.zeros(1, dtype=np.float32)
    cache_names = [i.name for i in decoder.get_inputs() if i.name.startswith("cache_")]
    caches = [np.empty((1, 0, encoded.shape[-1]), np.float32) for _ in cache_names]
    history = np.empty((1, 0), np.float32)
    for _ in range(max_steps):
        if cancel and cancel.is_set():
            raise InterruptedError("任务已取消")
        feeds = {"ys": prefixes, "encoder_outputs": encoded, "src_mask": mask}
        feeds.update(zip(cache_names, caches, strict=True))
        logits, *states = decoder.run(None, feeds)
        logp = _log_probs(logits)
        finished = prefixes[:, -1] == eos
        logp[finished] = -np.inf
        logp[finished, eos] = 0
        candidates = (scores[:, None] + logp).ravel()
        best = np.argpartition(-candidates, width - 1)[:width]
        rows, ids = np.divmod(best, logits.shape[1])
        scores = candidates[best]
        prefixes = np.column_stack((prefixes[rows], ids))
        history = np.column_stack((history[rows], logp[rows, ids]))
        if np.all(ids == eos):
            break
        if len(encoded) == 1 and width > 1:
            encoded, mask = encoded.repeat(width, axis=0), mask.repeat(width, axis=0)
        caches = states if width == 1 else [state[rows] for state in states]

    lengths = (prefixes != eos).sum(axis=1)
    winner = int(np.argmax(scores / ((5 + lengths) / 6) ** 0.6))
    ids = prefixes[winner, 1:lengths[winner]]
    confidence = float(np.exp(history[winner, :len(ids)]).mean()) if len(ids) else 0.0
    return ids[ids > eos].tolist(), confidence


def _greedy_ctc(log_probs):
    path = log_probs.argmax(axis=-1)
    path[path <= 4] = 0
    keep = (path > 4) & np.r_[True, path[1:] != path[:-1]]
    ids = path[keep].tolist()
    confidence = float(np.exp(log_probs[keep, path[keep]]).mean()) if ids else 0.0
    return ids, confidence, path.tolist()


def _timestamps(log_probs, ids, alignment, duration, tokenizer):
    import torch
    import torchaudio
    from fireredasr2s.fireredasr2.models.module.ctc import CTC

    if not ids:
        return []
    if alignment is None:
        # Align the actual AED transcript, never substitute greedy CTC words.
        needed = len(ids) + sum(a == b for a, b in zip(ids, ids[1:]))
        if needed <= len(log_probs):
            path, _ = torchaudio.functional.forced_align(
                torch.from_numpy(log_probs)[None], torch.tensor([ids]), blank=0,
            )
            alignment = path[0].tolist()
    if alignment is not None:
        starts, ends = CTC.ctc_alignment_to_timestamp(alignment, 4)
        intervals = [(max(0, a - 0.06), min(duration, max(0, b - 0.06))) for a, b in zip(starts, ends)]
    else:
        step = duration / len(ids)
        intervals = [(i * step, (i + 1) * step) for i in range(len(ids))]
    tokens = [[tokenizer.dict[i].lower(), round(a, 3), round(b, 3)]
              for i, (a, b) in zip(ids, intervals, strict=True)]
    return tokenizer.merge_spm_timestamp(tokens)


class OnnxAsr:
    def __init__(self, directory: Path, adapter: Adapter, mode: str, beam_size: int, timestamps: bool):
        from fireredasr2s.fireredasr2.data.asr_feat import ASRFeatExtractor
        from fireredasr2s.fireredasr2.tokenizer.aed_tokenizer import ChineseCharEnglishSpmTokenizer

        self.extract = ASRFeatExtractor(str(directory / "cmvn.ark"))
        self.tokenizer = ChineseCharEnglishSpmTokenizer(str(directory / "tokens.txt"), None)
        self.beam_size = min(8, max(1, beam_size))
        self.timestamps = timestamps
        self.encoder = _session(directory / "encoder.int8.onnx", adapter)
        self.ctc = _session(directory / "ctc.int8.onnx", adapter) if mode == "ctc" or timestamps else None
        self.decoder = _session(directory / "decoder.int8.onnx", None) if mode == "aed" else None

    def _encode(self, clip, cancel):
        if cancel and cancel.is_set():
            raise InterruptedError("任务已取消")
        features = self.extract.fbank(clip)
        if not len(features):
            return None, features
        inputs = self.extract.cmvn(features).astype(np.float32)
        encoded, lengths, mask = self.encoder.run(None, {
            "input": inputs[None], "input_lengths": np.array([len(inputs)], np.int64),
        })
        log_probs = None
        if self.ctc is not None:
            log_probs = self.ctc.run(None, {"encoder_outputs": encoded})[0][0, :int(lengths[0])]
        return (encoded, mask, log_probs), features

    def _decode(self, name, clip, features, cancel):
        if features is None:
            return {"uttid": name, "text": ""}
        encoded, mask, log_probs = features
        duration = len(clip[1]) / clip[0]
        alignment = None
        if self.decoder is not None:
            ids, confidence = _beam_search(
                self.decoder, encoded, mask, self.beam_size, max(24, min(300, int(duration * 12 + 8))), cancel,
            )
        else:
            ids, confidence, alignment = _greedy_ctc(log_probs)
        result = {"uttid": name, "text": self.tokenizer.detokenize(ids).lower(), "confidence": confidence}
        if self.timestamps and ids:
            result["timestamp"] = _timestamps(log_probs, ids, alignment, duration, self.tokenizer)
        return result

    def transcribe(self, names, clips, cancel=None, lid=None):
        # This ONNX encoder treats padding as speech. Keep each true length
        # and overlap the next GPU encode with the current CPU decoder.
        results = []
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="DmlEncode") as pool:
            future = pool.submit(self._encode, clips[0], cancel)
            for i, (name, clip) in enumerate(zip(names, clips, strict=True)):
                if cancel and cancel.is_set():
                    raise InterruptedError("任务已取消")
                encoded, frames = future.result()
                # Both models consume the same raw 80-bin Fbank features.
                # Serialize DML calls while the decoder works on the host.
                language = pool.submit(lid.identify, frames, cancel) if lid is not None else None
                if i + 1 < len(clips):
                    future = pool.submit(self._encode, clips[i + 1], cancel)
                result = self._decode(name, clip, encoded, cancel)
                if language is not None:
                    result["lid"] = language.result()
                results.append(result)
        return results


class OnnxLid:
    """Two-token language and dialect classification on the selected AMD device."""

    def __init__(self, directory: Path, adapter: Adapter):
        self.config = json.loads((directory / "fireredlid.json").read_text(encoding="utf-8"))
        self.means = np.asarray(self.config["cmvn_means"], np.float32)
        self.scale = np.asarray(self.config["cmvn_inv_stddev"], np.float32)
        self.encoder = _session(directory / "fireredlid_encoder/fireredlid_encoder.onnx", adapter)
        self.decoder = _session(directory / "fireredlid_decoder/fireredlid_decoder.onnx", adapter)

    def identify(self, frames, cancel=None):
        if cancel and cancel.is_set():
            raise InterruptedError("任务已取消")
        if not len(frames):
            return {"lang": "", "confidence": 0.0}
        # FireRed pads six context frames before the two stride-2 convolutions.
        context = self.config["encoder_context"] - 1
        features = np.pad((frames - self.means) * self.scale, ((0, context), (0, 0)))
        mask = np.zeros((1, 1, len(features)), np.uint8)
        mask[:, :, :len(frames)] = 1
        encoded, source_mask = self.encoder.run(None, {"feat": features[None], "mask": mask})
        sos, eos = self.config["sos_id"], self.config["eos_id"]
        vocab = self.config["vocab"]

        def predict(prefix):
            if cancel and cancel.is_set():
                raise InterruptedError("任务已取消")
            logits, = self.decoder.run(None, {
                "enc_out": encoded, "src_mask": source_mask, "ys": np.asarray([prefix], np.int64),
            })
            return _log_probs(logits)[0]

        # The decoder export has fixed batch size 1. Skip a language candidate
        # when even a perfect second token cannot beat the current hypothesis.
        first = predict([sos])
        best, label, confidence = -np.inf, "", 0.0
        for lang in np.argsort(-first)[:3]:
            if first[lang] / (8 / 6) ** 0.6 <= best:
                break
            if lang <= eos:
                continue
            second = predict([sos, lang])
            for region in np.argsort(-second)[:3]:
                if region < eos:
                    continue
                score = (first[lang] + second[region]) / ((7 if region == eos else 8) / 6) ** 0.6
                if score > best:
                    best = score
                    label = vocab[lang]
                    confidence = np.exp(first[lang])
                    if region != eos:
                        label += " " + vocab[region]
                        confidence = (confidence + np.exp(second[region])) / 2
        return {"lang": label, "confidence": round(float(confidence), 3)}
