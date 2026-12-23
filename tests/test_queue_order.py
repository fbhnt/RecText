import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from backend import queue_manager


class QueueOrderTest(unittest.TestCase):
    def test_saved_order_drives_prefetch_and_transcription(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(
            queue_manager, DB_PATH=root / "jobs.json", SETTINGS_PATH=root / "settings.json",
            CACHE_DIR=root, OUTPUTS_DIR=root,
        ))
        engine = Mock()
        engine.get_status.return_value = {"status": "ready"}
        engine.transcribe.return_value = {"text": "done"}
        events = queue_manager.EventHub()
        queue = queue_manager.QueueManager(engine, events)
        paths = [root / name for name in ("c.wav", "a.wav", "b.wav", "d.wav")]
        for path in paths:
            path.touch()
        batch, errors = queue.add_local_paths([str(path) for path in paths[:3]])
        self.assertFalse(errors)
        last = queue.add_job(str(paths[3]))
        ids = [j["id"] for j in batch] + [last["id"]]

        queue = queue_manager.QueueManager(engine, events)
        self.assertEqual([j["id"] for j in queue.list_jobs()], ids)
        queue.start_all()
        queue.cancel_job(ids[1])
        queue.pause_queue()
        self.assertIsNone(queue._next_queued_job_id())
        self.assertIsNone(queue._next_prefetch_job())
        queue.resume_queue()
        self.assertEqual(queue._next_prefetch_job()["id"], ids[0])
        queue._prefetch_in_flight.clear()

        # Even if the last file is ready first, it must not overtake earlier jobs.
        ready = root / f"{ids[-1]}.wav"
        ready.touch()
        queue._prefetched_wavs[ids[-1]] = str(ready)
        with patch.object(queue_manager, "_extract_audio_16k") as extract:
            for expected in (ids[0], ids[2], ids[3]):
                jid = queue._next_queued_job_id()
                self.assertEqual(jid, expected)
                queue._process_one(jid)
                self.assertEqual(queue.get_job(jid)["status"], "completed")
            self.assertEqual(extract.call_count, 2)
        self.assertIsNone(queue._next_queued_job_id())
        self.assertEqual([c.kwargs["uttid"] for c in engine.transcribe.call_args_list],
                         [ids[0], ids[2], ids[3]])
