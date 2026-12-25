import hashlib
import io
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from backend import cuda_runtime as cr


def _make_wheel(members: dict[str, bytes]) -> tuple[bytes, int, str]:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as bundle:
        for name, content in members.items():
            bundle.writestr(name, content)
    data = stream.getvalue()
    return data, len(data), hashlib.sha256(data).hexdigest()


class CudaRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.site = self.root / "site-packages"
        self.wheels_dir = self.root / "wheels"
        self.site.mkdir()
        self.enterContext(patch.object(cr, "SITE_PACKAGES", self.site))
        self.enterContext(patch.object(cr, "WHEELS_DIR", self.wheels_dir))
        self.enterContext(patch.object(cr, "EXTRACT_MARGIN_BYTES", 0))
        self.enterContext(patch.object(cr, "_register_torch_dll_dir"))
        self.cancel = threading.Event()
        self.progress = Mock()

    def _populate_cpu(self):
        (self.site / "torch").mkdir()
        (self.site / "torch" / "__init__.py").write_text("CPU = True", encoding="utf-8")
        (self.site / "torch" / "lib").mkdir()
        (self.site / "torch" / "lib" / "torch_cpu.dll").write_bytes(b"cpu")
        (self.site / "torch-2.10.0+cpu.dist-info").mkdir()
        (self.site / "torch-2.10.0+cpu.dist-info" / "METADATA").write_text("Name: torch\n", encoding="utf-8")
        (self.site / "torchaudio").mkdir()
        (self.site / "torchaudio" / "__init__.py").write_text("CPU = True", encoding="utf-8")
        (self.site / "torchaudio-2.10.0+cpu.dist-info").mkdir()
        (self.site / "torchaudio-2.10.0+cpu.dist-info" / "METADATA").write_text("Name: torchaudio\n", encoding="utf-8")
        (self.site / "functorch").mkdir()
        (self.site / "functorch" / "__init__.py").write_text("CPU = True", encoding="utf-8")
        (self.site / "torchgen").mkdir()
        (self.site / "torchgen" / "__init__.py").write_text("CPU = True", encoding="utf-8")

    def _make_fake_wheels(self):
        torch_data, torch_size, torch_sha = _make_wheel({
            "torch/__init__.py": b"CUDA = True",
            "torch/lib/torch_cuda.dll": b"cuda-dll",
            "torch-2.10.0+cu128.dist-info/METADATA": b"Name: torch\nVersion: 2.10.0+cu128\n",
            "functorch/__init__.py": b"CUDA = True",
            "torchgen/__init__.py": b"CUDA = True",
            "torch-2.10.0+cu128.data/scripts/ignored.txt": b"skip",
        })
        ta_data, ta_size, ta_sha = _make_wheel({
            "torchaudio/__init__.py": b"CUDA = True",
            "torchaudio-2.10.0+cu128.dist-info/METADATA": b"Name: torchaudio\nVersion: 2.10.0+cu128\n",
        })
        wheels = (
            {
                "filename": "torch-2.10.0+cu128-cp312-cp312-win_amd64.whl",
                "label": "CUDA 运行库 · PyTorch",
                "size": torch_size,
                "sha256": torch_sha,
                "urls": ("https://m1.example/torch.whl", "https://m2.example/torch.whl"),
            },
            {
                "filename": "torchaudio-2.10.0+cu128-cp312-cp312-win_amd64.whl",
                "label": "CUDA 运行库 · torchaudio",
                "size": ta_size,
                "sha256": ta_sha,
                "urls": ("https://m1.example/ta.whl",),
            },
        )
        self.enterContext(patch.object(cr, "WHEELS", wheels))
        self.enterContext(patch.object(cr, "RUNTIME_SIZE", torch_size + ta_size))
        return wheels, torch_data, ta_data

    def _without_torch_loaded(self):
        saved = {k: sys.modules.pop(k) for k in ("torch", "torchaudio") if k in sys.modules}
        def restore():
            sys.modules.update(saved)
        self.addCleanup(restore)

    def test_detection_without_importing_torch(self):
        self._without_torch_loaded()
        self._populate_cpu()
        self.assertFalse(cr.is_cuda_runtime_installed())
        self.assertFalse(cr.cuda_runtime_available())
        self.assertNotIn("torch", sys.modules)

        (self.site / "torch" / "lib" / "torch_cuda.dll").write_bytes(b"cuda")
        (self.site / "torch-2.10.0+cu128.dist-info").mkdir()
        (self.site / "torch-2.10.0+cu128.dist-info" / "METADATA").write_text("Name: torch\n", encoding="utf-8")
        # Still missing torchaudio-*+cu*.dist-info
        self.assertFalse(cr.is_cuda_runtime_installed())
        self.assertFalse(cr.cuda_runtime_available())

        (self.site / "torchaudio-2.10.0+cu128.dist-info").mkdir()
        (self.site / "torchaudio-2.10.0+cu128.dist-info" / "METADATA").write_text("Name: torchaudio\n", encoding="utf-8")
        self.assertTrue(cr.is_cuda_runtime_installed())
        self.assertTrue(cr.cuda_runtime_available())
        self.assertNotIn("torch", sys.modules)

    def test_download_resume_atomic_replace_and_cleanup(self):
        self._without_torch_loaded()
        self._populate_cpu()
        wheels, torch_data, ta_data = self._make_fake_wheels()
        self.wheels_dir.mkdir()
        part = self.wheels_dir / f"{wheels[0]['filename']}.cache.part"
        part.write_bytes(torch_data[:10])

        def fake_urlopen(req, timeout=120):
            url = req.full_url
            if url.endswith("torch.whl"):
                self.assertEqual(req.get_header("Range"), "bytes=10-")
                stream = io.BytesIO(torch_data[10:])
                stream.headers = {"Content-Range": f"bytes 10-{len(torch_data)-1}/{len(torch_data)}"}
                return stream
            stream = io.BytesIO(ta_data)
            stream.headers = {}
            return stream

        with patch("backend.models.urlopen", side_effect=fake_urlopen):
            cr.install_cuda_runtime(self.cancel, self.progress)

        self.assertTrue(cr.is_cuda_runtime_installed())
        self.assertEqual((self.site / "torch" / "__init__.py").read_text(encoding="utf-8"), "CUDA = True")
        self.assertEqual((self.site / "torchaudio" / "__init__.py").read_text(encoding="utf-8"), "CUDA = True")
        self.assertFalse((self.site / "torch-2.10.0+cpu.dist-info").exists())
        self.assertFalse((self.site / "torchaudio-2.10.0+cpu.dist-info").exists())
        self.assertFalse((self.site / "torch-2.10.0+cu128.data").exists())
        self.assertFalse(list(self.wheels_dir.glob("*.cache*")))

    def test_mirror_fallback_and_hash_mismatch_keeps_cpu(self):
        self._without_torch_loaded()
        self._populate_cpu()
        wheels, torch_data, ta_data = self._make_fake_wheels()
        calls = []

        def fake_urlopen(req, timeout=120):
            calls.append(req.full_url)
            if req.full_url == "https://m1.example/torch.whl":
                raise OSError("mirror 1 down")
            data = torch_data if req.full_url == "https://m2.example/torch.whl" else ta_data
            stream = io.BytesIO(data)
            stream.headers = {}
            return stream

        with patch("backend.models.urlopen", side_effect=fake_urlopen):
            cr.install_cuda_runtime(self.cancel, self.progress)
        self.assertEqual(calls, ["https://m1.example/torch.whl", "https://m2.example/torch.whl", "https://m1.example/ta.whl"])
        self.assertTrue(cr.is_cuda_runtime_installed())

        # Hash mismatch on fresh CPU site-packages keeps CPU untouched
        shutil_site = self.root / "site-bad"
        shutil_site.mkdir()
        with patch.object(cr, "SITE_PACKAGES", shutil_site):
            self.site = shutil_site
            self._populate_cpu()
            def bad_urlopen(req, timeout=120):
                data = (b"x" * len(torch_data)) if "torch.whl" in req.full_url else ta_data
                stream = io.BytesIO(data)
                stream.headers = {}
                return stream
            with patch("backend.models.urlopen", side_effect=bad_urlopen), \
                    self.assertLogs("rectext.cuda_runtime", "WARNING"), \
                    self.assertRaisesRegex(ValueError, "SHA-256"):
                cr.install_cuda_runtime(self.cancel, self.progress)
            self.assertEqual((shutil_site / "torch" / "__init__.py").read_text(encoding="utf-8"), "CPU = True")
            self.assertFalse(cr.is_cuda_runtime_installed())

    def test_cancel_during_download_and_extraction_preserves_cache_and_cpu(self):
        self._without_torch_loaded()
        self._populate_cpu()
        wheels, torch_data, ta_data = self._make_fake_wheels()
        self.cancel.set()
        with patch("backend.models.urlopen") as connect, self.assertRaises(InterruptedError):
            cr.install_cuda_runtime(self.cancel, self.progress)
        connect.assert_not_called()
        self.assertEqual((self.site / "torch" / "__init__.py").read_text(encoding="utf-8"), "CPU = True")

        # Cancel during extraction preserves verified .cache so retry skips re-download
        self.cancel.clear()
        def download_then_cancel(name, done, total):
            if name == "正在解压安装 CUDA 运行库…":
                self.cancel.set()

        def ok_urlopen(req, timeout=120):
            data = torch_data if "torch.whl" in req.full_url else ta_data
            stream = io.BytesIO(data)
            stream.headers = {}
            return stream

        with patch("backend.models.urlopen", side_effect=ok_urlopen), self.assertRaises(InterruptedError):
            cr.install_cuda_runtime(self.cancel, download_then_cancel)
        self.assertEqual((self.site / "torch" / "__init__.py").read_text(encoding="utf-8"), "CPU = True")
        self.assertTrue((self.wheels_dir / f"{wheels[0]['filename']}.cache").is_file())
        self.assertTrue((self.wheels_dir / f"{wheels[1]['filename']}.cache").is_file())

        # Retry succeeds without hitting the network again
        self.cancel.clear()
        with patch("backend.models.urlopen") as connect:
            cr.install_cuda_runtime(self.cancel, self.progress)
        connect.assert_not_called()
        self.assertTrue(cr.is_cuda_runtime_installed())

    def test_zip_slip_rejected(self):
        self._without_torch_loaded()
        self._populate_cpu()
        bad_data, bad_size, bad_sha = _make_wheel({"../evil.txt": b"boom"})
        ta_data, ta_size, ta_sha = _make_wheel({
            "torchaudio/__init__.py": b"CUDA = True",
            "torchaudio-2.10.0+cu128.dist-info/METADATA": b"Name: torchaudio\n",
        })
        self.wheels_dir.mkdir()
        (self.wheels_dir / "bad.whl").write_bytes(bad_data)
        (self.wheels_dir / "ta.whl").write_bytes(ta_data)
        wheels = (
            {"filename": "bad.whl", "label": "bad", "size": bad_size, "sha256": bad_sha, "urls": ()},
            {"filename": "ta.whl", "label": "ta", "size": ta_size, "sha256": ta_sha, "urls": ()},
        )
        with patch.object(cr, "WHEELS", wheels), patch.object(cr, "RUNTIME_SIZE", bad_size + ta_size):
            with self.assertRaisesRegex(ValueError, "非法路径"):
                cr.install_cuda_runtime(self.cancel, self.progress)
        self.assertFalse((self.root / "evil.txt").exists())
        self.assertEqual((self.site / "torch" / "__init__.py").read_text(encoding="utf-8"), "CPU = True")

    def test_atomic_rollback_on_rename_failure(self):
        self._without_torch_loaded()
        self._populate_cpu()
        wheels, torch_data, ta_data = self._make_fake_wheels()
        self.wheels_dir.mkdir()
        (self.wheels_dir / wheels[0]["filename"]).write_bytes(torch_data)
        (self.wheels_dir / wheels[1]["filename"]).write_bytes(ta_data)

        real_rename = Path.rename
        install_calls = 0

        def flaky_rename(path_self, target):
            nonlocal install_calls
            if ".cuda_stage_" in str(path_self):
                install_calls += 1
                if install_calls == 2:
                    raise PermissionError("file locked")
            return real_rename(path_self, target)

        with patch.object(Path, "rename", flaky_rename), \
                self.assertRaisesRegex(RuntimeError, "被占用"):
            cr.install_cuda_runtime(self.cancel, self.progress)

        self.assertEqual((self.site / "torch" / "__init__.py").read_text(encoding="utf-8"), "CPU = True")
        self.assertEqual((self.site / "torchaudio" / "__init__.py").read_text(encoding="utf-8"), "CPU = True")
        self.assertTrue((self.site / "torch-2.10.0+cpu.dist-info").is_dir())
        self.assertFalse((self.site / "torch-2.10.0+cu128.dist-info").exists())

    def test_offline_wheels_verified_and_preserved(self):
        self._without_torch_loaded()
        self._populate_cpu()
        wheels, torch_data, ta_data = self._make_fake_wheels()
        self.wheels_dir.mkdir()
        p0 = self.wheels_dir / wheels[0]["filename"]
        p1 = self.wheels_dir / wheels[1]["filename"]
        p0.write_bytes(torch_data)
        p1.write_bytes(ta_data)

        with patch("backend.models.urlopen") as connect:
            cr.install_cuda_runtime(self.cancel, self.progress)
        connect.assert_not_called()
        self.assertTrue(cr.is_cuda_runtime_installed())
        self.assertEqual(p0.read_bytes(), torch_data)
        self.assertEqual(p1.read_bytes(), ta_data)

    def test_rejects_when_torch_already_loaded(self):
        self._populate_cpu()
        with patch.dict("sys.modules", torch=Mock()):
            with self.assertRaisesRegex(RuntimeError, "重启软件"):
                cr.install_cuda_runtime(self.cancel, self.progress)
