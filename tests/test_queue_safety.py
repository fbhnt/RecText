import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from backend import queue_manager as qm
from backend.storage import export_unique, write_text_atomic


class QueueSafetyTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(
            qm, DB_PATH=self.root / "jobs.json", SETTINGS_PATH=self.root / "settings.json",
            CACHE_DIR=self.root, OUTPUTS_DIR=self.root,
        ))
        self.engine = Mock()
        self.engine.get_status.return_value = {"status": "ready"}
        self.engine.transcribe.return_value = {"text": "done"}
        self.events = Mock()
        self.queue = qm.QueueManager(self.engine, self.events)

    def add(self, name="sample.wav", start=True):
        source = self.root / name
        source.touch()
        return self.queue.add_job(str(source), auto_start=start)["id"]

    def process(self, jid):
        with patch.object(qm, "_extract_audio_16k"):
            self.queue._process_one(jid)
        return self.queue.get_job(jid)

    def test_old_manual_backend_does_not_override_startup_detection(self):
        qm.SETTINGS_PATH.write_text('{"backend":"onnx_dml","enable_lid":false}', encoding="utf-8")
        self.assertNotIn("backend", qm.load_settings())
        self.assertFalse(qm.load_settings()["enable_lid"])
        self.assertNotIn("backend", qm.save_settings({"backend": "pytorch"}))

    def test_concurrent_exports_never_overwrite(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(lambda n: export_unique(self.root, "sample", ".txt", str(n)), range(8)))
        self.assertEqual(len(set(paths)), 8)
        self.assertEqual([p.read_text() for p in paths], list(map(str, range(8))))

    def test_autosave_collision_and_invalid_directory(self):
        qm.save_settings({"auto_save_next_to_source": True})
        first = self.process(self.add())
        self.engine.transcribe.return_value = {"text": "next"}
        second = self.process(self.add("sample.mp3"))
        self.assertEqual(Path(first["saved_paths"][0]).read_text(), "done")
        self.assertEqual(Path(second["saved_paths"][0]).read_text(), "next")
        qm.save_settings({"auto_save_dir": first["saved_paths"][0]})
        with self.assertLogs(qm.logger, "WARNING"):
            third = self.process(self.add("third.wav"))
        self.assertEqual(third["status"], "completed")
        self.assertTrue(third["save_error"])
        self.assertEqual(self.queue.get_job_result(third["id"]), {"text": "next"})

    def test_slow_snapshot_cannot_replace_a_newer_import(self):
        self.add()
        blocked, release = threading.Event(), threading.Event()
        def delay(path, payload):
            if not blocked.is_set():
                blocked.set()
                self.assertTrue(release.wait(3))
            write_text_atomic(path, payload)

        with patch.object(qm, "write_text_atomic", delay), ThreadPoolExecutor(max_workers=2) as pool:
            older = pool.submit(self.queue._persist_jobs)
            self.assertTrue(blocked.wait(3))
            try:
                newer = pool.submit(self.add, "second.wav")
                with self.assertRaises(TimeoutError):
                    newer.result(timeout=0.1)
            finally:
                release.set()
            self.assertTrue(older.result())
            second = newer.result()
        restored = qm.QueueManager(self.engine, self.events)
        self.assertEqual(len(restored.list_jobs()), 2)
        self.assertIsNotNone(restored.get_job(second))

    def test_failed_edit_is_not_committed_and_new_edit_survives_export(self):
        job = self.process(self.add())
        jid = job["id"]
        with patch.object(Path, "replace", side_effect=PermissionError("locked")), \
                self.assertLogs(qm.logger, "WARNING"):
            self.assertIsNone(self.queue.update_job_text(jid, "draft"))
        self.assertIsNone(self.queue.get_job(jid)["edited_text"])
        self.assertFalse(list(self.root.glob("*.tmp")))
        self.assertIsNone(qm.QueueManager(self.engine, self.events).get_job(jid)["edited_text"])
        with patch.object(qm.time, "time", return_value=job["updated_at"]):
            self.queue.update_job_text(jid, "new edit")
        removed = self.queue.remove_jobs([jid], exported_versions={jid: job["updated_at"]})
        self.assertEqual(removed, 0)
        self.assertEqual(qm.QueueManager(self.engine, self.events).get_job(jid)["edited_text"], "new edit")

    def test_locked_cache_does_not_break_queue_or_clear(self):
        first, second = self.add(), self.add("second.wav")
        original = Path.unlink
        def locked(path, **kw):
            if path.suffix == ".wav":
                raise PermissionError("locked")
            return original(path, **kw)

        with patch.object(Path, "unlink", locked), self.assertLogs(qm.logger, "WARNING"):
            self.assertEqual(self.process(first)["status"], "completed")
            self.assertIsNone(self.queue.get_queue_state()["current_job_id"])
            self.assertEqual(self.queue._next_queued_job_id(), second)
            self.assertEqual(self.process(second)["status"], "completed")
            self.assertEqual(self.queue.clear_all(), 2)
        self.assertEqual(qm.QueueManager(self.engine, self.events).list_jobs(), [])

    def test_auto_clear_keeps_originals_when_queue_cannot_be_saved(self):
        job = self.process(self.add())
        jid = job["id"]
        with patch.object(Path, "replace", side_effect=PermissionError("locked")), \
                self.assertLogs(qm.logger, "WARNING"):
            removed = self.queue.remove_jobs([jid], exported_versions={jid: job["updated_at"]})
        self.assertEqual(removed, 0)
        self.assertEqual(self.queue.get_job(jid)["status"], "completed")
        self.assertEqual(self.queue.get_job_result(jid), {"text": "done"})
        self.assertIsNotNone(qm.QueueManager(self.engine, self.events).get_job(jid))

    def test_retry_after_cancelling_a_prefetch_uses_fresh_state(self):
        jid = self.add()
        previous = self.queue._get_cancel_event_unlocked(jid)
        self.queue._prefetch_errors[jid] = "old error"
        self.queue.cancel_job(jid)
        self.assertTrue(previous.is_set())
        self.queue.retry_job(jid)
        self.assertEqual(self.process(jid)["status"], "completed")
        self.assertFalse(self.engine.transcribe.call_args.kwargs["cancel_event"].is_set())

    def test_cancel_before_commit_never_publishes_a_result(self):
        qm.save_settings({"auto_save_next_to_source": True})
        jid = self.add()
        def cancel(*args, **kwargs):
            kwargs["cancel_event"].set()
            return {"text": "cancelled"}

        self.engine.transcribe.side_effect = cancel
        self.assertEqual(self.process(jid)["status"], "cancelled")
        self.assertIsNone(self.queue.get_job_result(jid))
        self.assertFalse(list(self.root.glob("*.txt")))

    def test_batch_excludes_pending_and_history_and_ends_when_paused(self):
        self.process(self.add())
        self.add("later.wav", start=False)
        current = self.add("current.wav")
        batch = self.queue.get_queue_state()["batch"]
        self.assertEqual((batch["total"], batch["completed"]), (1, 0))
        self.queue.pause_queue()
        self.queue.cancel_job(current)
        state = self.queue.get_queue_state()
        self.assertFalse(state["paused"])
        self.assertEqual(state["batch"]["total"], 0)
        self.queue.retry_job(current)
        self.assertEqual(self.process(current)["status"], "completed")

    def test_hung_decoder_is_killed_and_reaped(self):
        self.enterContext(patch.object(qm, "_find_tool", return_value="ffmpeg.exe"))
        with patch.object(qm.subprocess, "Popen") as popen, patch.object(qm, "EXTRACT_STALL_TIMEOUT_S", 0):
            proc = popen.return_value.__enter__.return_value
            proc.wait.side_effect = [subprocess.TimeoutExpired("ffmpeg", 0.15), 1]
            proc.poll.return_value = None
            with self.assertRaises(TimeoutError):
                qm._extract_audio_16k("input", str(self.root / "tmp.wav"))
            proc.kill.assert_called_once()
            proc.wait.assert_called_with()

    @unittest.skipUnless(qm._find_tool("ffmpeg"), "FFmpeg unavailable")
    def test_corrupt_audio_with_large_error_output_does_not_block(self):
        source = self.root / "broken.m4a"
        subprocess.run([
            qm._find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
            "sine=frequency=440:duration=18", "-c:a", "aac", "-bsf:a", "noise=amount=80", str(source),
        ], check=True, timeout=10)
        cancel = threading.Event()
        timer = threading.Timer(5, cancel.set)
        timer.start()
        try:
            with self.assertRaisesRegex(RuntimeError, "音频提取失败"):
                qm._extract_audio_16k(str(source), str(self.root / "out.wav"), cancel)
        finally:
            timer.cancel()
            timer.join()
        self.assertFalse(cancel.is_set())
