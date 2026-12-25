import hashlib
import io
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from backend.config import format_lang_label
from backend.engine import FireRedEngine
from backend.gpu import Adapter, probe_device, resolve_device
from backend.models import MANIFEST, download_models, missing_files, required_files
from backend.onnx_engine import DML, _beam_search, _greedy_ctc, _session, _timestamps


AMD = Adapter(2, 0x1002, "Radeon", 8192)
NVIDIA = Adapter(1, 0x10DE, "NVIDIA GeForce RTX 5070", 12288)
INTEL = Adapter(0, 0x8086, "Intel", 16384)


class DeviceTest(unittest.TestCase):
    def test_auto_and_manual_respect_hardware_and_adapter_order(self):
        with patch("backend.gpu.dxgi_adapters", return_value=[INTEL, Adapter(1, 0x1002, "APU", 512), AMD]):
            self.assertEqual(resolve_device("auto", True), ("pytorch", None))
            self.assertEqual(resolve_device("auto", True, prefer_amd=True), ("onnx_dml", AMD))
            self.assertEqual(resolve_device("auto", False), ("onnx_dml", AMD))
            self.assertEqual(resolve_device("onnx_dml", True), ("onnx_dml", AMD))
            with self.assertRaises(RuntimeError):
                resolve_device("pytorch", False)

    def test_no_intel_or_cpu_fallback(self):
        with patch("backend.gpu.dxgi_adapters", return_value=[INTEL]):
            with self.assertRaisesRegex(RuntimeError, "Intel"):
                resolve_device("auto", False)
            with self.assertRaisesRegex(RuntimeError, "AMD"):
                resolve_device("onnx_dml", True)
            with self.assertRaises(ValueError):
                resolve_device("cpu", False)

    def test_startup_probe_requires_a_working_gpu(self):
        torch = Mock()
        torch.cuda.is_available.return_value = True
        torch.ones.side_effect = RuntimeError("driver failure")
        with patch.dict("sys.modules", torch=torch), patch("backend.gpu.select_amd", return_value=AMD), \
                patch("backend.gpu._probe_dml") as probe:
            self.assertEqual(probe_device(), ("onnx_dml", AMD))
            probe.assert_called_once_with(AMD)
            probe.side_effect = RuntimeError("no DirectML")
            with self.assertRaisesRegex(RuntimeError, "自检失败"):
                probe_device()
            torch.ones.side_effect = None
            torch.ones.return_value = np.ones(1)
            self.assertEqual(probe_device(prefer_amd=True), ("pytorch", None))

    def test_verified_adapter_survives_unload_and_load_errors(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("backend.engine.probe_device", return_value=("onnx_dml", AMD)) as probe, \
                patch("backend.engine.resolve_device") as choose_again:
            settings = {"models_dir": tmp}
            engine = FireRedEngine()
            self.assertEqual(engine.detect_device(settings)["gpu"]["device_name"], AMD.name)
            engine.unload()
            self.assertEqual(engine.get_status()["active_backend"], "onnx_dml")

    def test_probe_without_cuda_runtime_never_imports_torch(self):
        with patch("backend.cuda_runtime.cuda_runtime_available", return_value=False), \
                patch("backend.gpu.dxgi_adapters", return_value=[INTEL, NVIDIA]), \
                patch("backend.gpu._probe_dml") as probe:
            self.assertEqual(probe_device(), ("pytorch", NVIDIA))
            probe.assert_not_called()

        with patch("backend.cuda_runtime.cuda_runtime_available", return_value=False), \
                patch("backend.gpu.dxgi_adapters", return_value=[INTEL, AMD]), \
                patch("backend.gpu._probe_dml") as probe:
            self.assertEqual(probe_device(), ("onnx_dml", AMD))
            probe.assert_called_once_with(AMD)

        with patch("backend.cuda_runtime.cuda_runtime_available", return_value=False), \
                patch("backend.gpu.dxgi_adapters", return_value=[INTEL, AMD, NVIDIA]), \
                patch("backend.gpu._probe_dml") as probe:
            self.assertEqual(probe_device(prefer_amd=False), ("pytorch", NVIDIA))
            probe.assert_not_called()
            self.assertEqual(probe_device(prefer_amd=True), ("onnx_dml", AMD))
            probe.assert_called_once_with(AMD)

        with patch("backend.cuda_runtime.cuda_runtime_available", return_value=False), \
                patch("backend.gpu.dxgi_adapters", return_value=[INTEL]):
            with self.assertRaisesRegex(RuntimeError, "Intel"):
                probe_device()

    def test_engine_blocks_load_when_cuda_runtime_missing(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("backend.engine.probe_device", return_value=("pytorch", NVIDIA)), \
                patch("backend.engine.cuda_runtime_available", return_value=False):
            settings = {"models_dir": tmp}
            engine = FireRedEngine()
            status = engine.detect_device(settings)
            self.assertEqual(status["active_backend"], "pytorch")
            self.assertTrue(status["needs_cuda_runtime"])
            self.assertEqual(status["gpu"]["device_name"], NVIDIA.name)
            with self.assertLogs("rectext.engine", "ERROR"), self.assertRaisesRegex(RuntimeError, "CUDA 运行库"):
                engine.load(settings)
            with self.assertLogs("rectext.engine", "ERROR"), self.assertRaisesRegex(FileNotFoundError, "ONNX"):
                engine.load(settings)
            probe.assert_called_once()
            choose_again.assert_not_called()
            self.assertEqual(engine.get_status()["active_backend"], "onnx_dml")

    def test_probe_without_cuda_runtime_never_imports_torch(self):
        with patch("backend.cuda_runtime.cuda_runtime_available", return_value=False), \
                patch("backend.gpu.dxgi_adapters", return_value=[INTEL, NVIDIA]), \
                patch("backend.gpu._probe_dml") as probe:
            self.assertEqual(probe_device(), ("pytorch", NVIDIA))
            probe.assert_not_called()

        with patch("backend.cuda_runtime.cuda_runtime_available", return_value=False), \
                patch("backend.gpu.dxgi_adapters", return_value=[INTEL, AMD]), \
                patch("backend.gpu._probe_dml") as probe:
            self.assertEqual(probe_device(), ("onnx_dml", AMD))
            probe.assert_called_once_with(AMD)

        with patch("backend.cuda_runtime.cuda_runtime_available", return_value=False), \
                patch("backend.gpu.dxgi_adapters", return_value=[INTEL, AMD, NVIDIA]), \
                patch("backend.gpu._probe_dml") as probe:
            self.assertEqual(probe_device(prefer_amd=False), ("pytorch", NVIDIA))
            probe.assert_not_called()
            self.assertEqual(probe_device(prefer_amd=True), ("onnx_dml", AMD))
            probe.assert_called_once_with(AMD)

        with patch("backend.cuda_runtime.cuda_runtime_available", return_value=False), \
                patch("backend.gpu.dxgi_adapters", return_value=[INTEL]):
            with self.assertRaisesRegex(RuntimeError, "Intel"):
                probe_device()

    def test_engine_blocks_load_when_cuda_runtime_missing(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("backend.engine.probe_device", return_value=("pytorch", NVIDIA)), \
                patch("backend.engine.cuda_runtime_available", return_value=False):
            settings = {"models_dir": tmp}
            engine = FireRedEngine()
            status = engine.detect_device(settings)
            self.assertEqual(status["active_backend"], "pytorch")
            self.assertTrue(status["needs_cuda_runtime"])
            self.assertEqual(status["gpu"]["device_name"], NVIDIA.name)
            with self.assertLogs("rectext.engine", "ERROR"), self.assertRaisesRegex(RuntimeError, "CUDA 运行库"):
                engine.load(settings)

    def test_directml_must_run_matrix_ops_on_selected_device(self):
        ort = Mock()
        ort.get_available_providers.return_value = [DML, "CPUExecutionProvider"]
        session = ort.InferenceSession.return_value
        session.get_providers.return_value = [DML, "CPUExecutionProvider"]
        group = Mock(ep_name=DML)
        session.get_provider_graph_assignment_info.return_value = [group]
        with patch.dict("sys.modules", onnxruntime=ort):
            group.get_nodes.return_value = [SimpleNamespace(op_type="Memcpy")]
            with self.assertRaisesRegex(RuntimeError, "纯 CPU"):
                _session(Path("encoder.onnx"), AMD)
            group.get_nodes.return_value = [SimpleNamespace(op_type="MatMulInteger")]
            self.assertIs(_session(Path("encoder.onnx"), AMD), session)
            kwargs = ort.InferenceSession.call_args.kwargs
            self.assertEqual(kwargs["providers"], [(DML, {"device_id": "2"})])
            self.assertEqual(kwargs["enable_fallback"], 0)
            with self.assertRaises(RuntimeError):
                _session(Path("encoder.onnx"), INTEL)

    def test_missing_aed_never_silently_switches_to_ctc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = dict(backend="onnx_dml", enable_lid=False, enable_vad=False, enable_punc=False,
                            onnx_decoder_mode="ctc", return_timestamp=False)
            settings["models_dir"] = str(root)
            directory = "FireRedASR2-AED-ONNX"
            names = MANIFEST[directory]["files"]
            self.enterContext(patch.dict(names, {key: (5, "") for key in names}))
            (root / directory).mkdir()
            for name in required_files("onnx_dml", settings)[directory]:
                (root / directory / name).write_bytes(b"model")
            self.assertFalse(missing_files(root, "onnx_dml", settings))
            settings["onnx_decoder_mode"] = "aed"
            self.assertEqual(missing_files(root, "onnx_dml", settings), ["FireRedASR2-AED-ONNX/decoder.int8.onnx"])
            engine = FireRedEngine()
            with patch("backend.gpu.select_amd", return_value=AMD), \
                    self.assertLogs("rectext.engine", "ERROR"), self.assertRaisesRegex(FileNotFoundError, "decoder"):
                engine.load(settings)
            self.assertEqual(engine.get_status()["status"], "error")
            self.assertFalse(any(engine.get_status()["modules_loaded"].values()))

    def test_mode_change_invalidates_loaded_model(self):
        signature = FireRedEngine._config_signature
        self.assertNotEqual(signature({}), signature({"backend": "onnx_dml"}))
        self.assertNotEqual(signature({}), signature({"onnx_decoder_mode": "ctc"}))
        self.assertNotEqual(signature({}), signature({"enable_lid": False}))
        self.assertNotEqual(signature({}), signature({"models_dir": "models"}))


class ModelDownloadTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.relative = "test/model"
        self.target = self.root / self.relative
        self.target.parent.mkdir()
        self.part = self.target.with_name("model.part")
        self.data = b"abcdef"
        entry = {"base": "https://example.org/", "files": {"model": (6, hashlib.sha256(self.data).hexdigest())}}
        self.enterContext(patch.dict(MANIFEST, test=entry))
        self.cancel = threading.Event()
        self.progress = Mock()
        self.connect = self.enterContext(patch("backend.models.urlopen"))

    def fetch(self, data, headers=None):
        stream = io.BytesIO(data)
        stream.headers = headers or {}
        self.connect.return_value = stream
        download_models(self.root, [self.relative], self.cancel, self.progress)

    def test_resume_and_publish_after_verification(self):
        self.part.write_bytes(self.data[:2])
        self.fetch(self.data[2:], {"Content-Range": "bytes 2-5/6"})
        self.assertEqual(self.connect.call_args.args[0].get_header("Range"), "bytes=2-")
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertFalse(self.part.exists())
        self.progress.assert_called_with(self.relative, 6, 6)

    def test_ignored_range_restarts_without_appending(self):
        self.part.write_bytes(self.data[:2])
        self.fetch(self.data)
        self.assertEqual(self.target.read_bytes(), self.data)

    def test_hash_mismatch_and_interruption_do_not_install(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.fetch(b"broken")
        self.assertFalse(self.target.exists())
        self.assertFalse(self.part.exists())
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            self.fetch(self.data)
        self.assertFalse(self.target.exists())

    def test_existing_local_file_is_not_overwritten(self):
        self.target.write_bytes(b"custom")
        with self.assertRaises(FileExistsError):
            self.fetch(self.data)
        self.assertEqual(self.target.read_bytes(), b"custom")
        self.connect.assert_not_called()


class DecoderTest(unittest.TestCase):
    def test_beam_can_recover_second_candidate_and_tracks_cache(self):
        def step(_, feeds):
            ys = feeds["ys"]
            self.assertTrue(np.array_equal(feeds["cache_0"][:, :, 0], ys[:, :-1]))
            logits = np.full((len(ys), 8), -20.0, np.float32)
            for row, prefix in zip(logits, ys):
                if len(prefix) == 1:
                    row[5:7] = [2, 1.9]
                elif len(prefix) == 2:
                    row[5:8] = [1, 1, 1] if prefix[1] == 5 else [0, 0, 12]
                else:
                    row[4] = 10
            return logits, ys[:, :, None]

        decoder = Mock()
        decoder.get_inputs.return_value = [SimpleNamespace(name="cache_0")]
        decoder.run.side_effect = step
        args = decoder, np.zeros((1, 3, 1)), np.ones((1, 1, 3))
        ids, confidence = _beam_search(*args, 2, 5, None)
        self.assertEqual(ids, [6, 7])
        self.assertGreater(confidence, 0)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            _beam_search(*args, 2, 5, cancel)

    def test_ctc_blanks_repeats_and_aed_alignment(self):
        logp = np.full((7, 8), -10, np.float32)
        logp[np.arange(7), [5, 5, 0, 5, 6, 6, 4]] = 0
        ids, _, path = _greedy_ctc(logp)
        self.assertEqual(ids, [5, 5, 6])
        tokenizer = Mock()
        tokenizer.dict = {5: "上", 6: "海", 7: "好"}
        tokenizer.merge_spm_timestamp.side_effect = lambda tokens: tokens
        ctc = _timestamps(logp, ids, path, 0.3, tokenizer)
        aed = _timestamps(logp, [5, 6, 7], None, 0.3, tokenizer)
        self.assertEqual("".join(t[0] for t in ctc), "上上海")
        self.assertEqual("".join(t[0] for t in aed), "上海好")
        self.assertTrue(all(0 <= start <= end <= 0.3 for _, start, end in aed))

    def test_dialect_codes_and_legacy_tags(self):
        for code, label in [("zh yue", "粤语"), ("zh-xinan", "西南官话"), ("zh north", "北方官话"),
                            ("zh min", "闽语"), ("zh wu", "吴语"), ("zh cantonese", "粤语")]:
            self.assertEqual(format_lang_label(code), label)
