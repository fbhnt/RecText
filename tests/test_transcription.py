import threading
import unittest
from unittest.mock import Mock, patch

from backend.config import FIRERED_REPO_DIR
from backend.engine import FireRedEngine
from fireredasr2s.fireredasr2 import FireRedAsr2, FireRedAsr2Config


class TranscriptionTest(unittest.TestCase):
    def setUp(self):
        self.engine = FireRedEngine()
        self.engine._status = "ready"
        self.engine._active_signature = self.engine._config_signature({})
        self.engine.asr = Mock()
        self.engine.vad = Mock()
        self.engine.vad.detect.return_value = ({"timestamps": [(0, 1.2), (1.4, 2)]}, None)
        self.enterContext(patch("backend.engine.get_gpu_info", return_value={}))
        self.audio = str(FIRERED_REPO_DIR / "assets" / "hello_zh.wav")

    def run_model(self, cancel=None):
        return self.engine.transcribe(self.audio, "sample", {}, cancel_event=cancel)

    def test_true_silence_does_not_require_asr(self):
        self.engine.vad.detect.return_value = ({"timestamps": []}, None)
        self.assertEqual(self.run_model()["sentences"], [])
        self.engine.asr.transcribe.assert_not_called()

    def test_aed_inference_and_feature_errors_reach_the_queue(self):
        model = Mock()
        features = Mock(side_effect=RuntimeError("features failed"))
        asr = FireRedAsr2("aed", features, model, None, None,
                          FireRedAsr2Config(use_gpu=False, raise_on_error=True))
        with self.assertRaisesRegex(RuntimeError, "features failed"):
            asr.transcribe(["clip"], ["audio"])
        features.side_effect = None
        features.return_value = (Mock(), Mock(), [1], ["audio"], ["clip"])
        model.transcribe.side_effect = RuntimeError("decoder failed")
        with self.assertRaisesRegex(RuntimeError, "decoder failed"):
            asr.transcribe(["clip"], ["audio"])

    def test_partial_batch_retried_in_smaller_chunks_keeps_chronology(self):
        def decode(ids, wavs):
            return [{"uttid": ids[0], "text": ids[0]}]

        self.engine.asr.transcribe.side_effect = decode
        with self.assertLogs("rectext.engine", "WARNING"):
            sentences = self.run_model()["sentences"]
        self.assertEqual([r["start_ms"] for r in sentences], [0, 1400])
        self.assertEqual(self.engine.asr.transcribe.call_count, 3)

    def test_missing_segment_after_retry_is_an_error(self):
        self.engine.asr.transcribe.return_value = []
        with self.assertLogs("rectext.engine", "WARNING"), self.assertRaisesRegex(RuntimeError, "不完整"):
            self.run_model()
        self.assertFalse(self.engine._in_use)

    def test_cancel_during_punctuation_and_reject_model_changes(self):
        cancel = threading.Event()
        def punctuate(timestamps, ids):
            with self.assertRaisesRegex(RuntimeError, "正在转写"):
                self.engine.unload()
            with self.assertRaisesRegex(RuntimeError, "正在转写"):
                self.engine.load({}, force=True)
            cancel.set()
            return []

        self.engine.asr.transcribe.side_effect = lambda ids, wavs: [
            {"uttid": i, "text": "word", "timestamp": [("word", 0, 0.5)]} for i in ids
        ]
        self.engine.punc = Mock()
        self.engine.punc.process_with_timestamp.side_effect = punctuate
        with self.assertRaises(InterruptedError):
            self.run_model(cancel)
        self.assertFalse(self.engine._in_use)
