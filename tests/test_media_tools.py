import hashlib
import io
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from backend import media_tools as media


class MediaToolsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tools = self.root / "tools"
        self.archive = self.tools / f"{media.BUILD}.zip"
        self.enterContext(patch.object(media, "TOOLS", self.tools))
        self.which = self.enterContext(patch("shutil.which", return_value=None))
        self.connect = self.enterContext(patch("backend.models.urlopen"))
        self.cancel = threading.Event()
        self.progress = Mock()

    def package(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as bundle:
            for name in ("LICENSE", "bin/ffmpeg.exe", "bin/ffprobe.exe", "bin/ffplay.exe", "../other"):
                bundle.writestr(f"{media.BUILD}/{name}", name.encode())
        data = stream.getvalue()
        self.enterContext(patch.multiple(media, ARCHIVE_SIZE=len(data), SHA256=hashlib.sha256(data).hexdigest()))
        return data

    def test_local_then_path_and_no_empty_tools(self):
        self.assertIsNone(media.find_tool("ffmpeg"))
        system = self.root / "ffmpeg.exe"
        system.write_bytes(b"system")
        self.which.return_value = str(system)
        self.assertEqual(media.find_tool("ffmpeg"), str(system))
        self.tools.mkdir()
        local = self.tools / "ffmpeg.exe"
        local.write_bytes(b"local")
        self.assertEqual(media.find_tool("ffmpeg"), str(local))
        local.write_bytes(b"")
        self.which.return_value = str(local)
        self.assertIsNone(media.find_tool("ffmpeg"))
        with self.assertRaisesRegex(FileExistsError, "无效文件"):
            media.install_media_tools(self.cancel, self.progress)
        self.connect.assert_not_called()

    def test_resume_and_install_only_tools_and_license(self):
        self.tools.mkdir()
        data = self.package()
        self.archive.with_suffix(".zip.part").write_bytes(data[:5])
        response = io.BytesIO(data[5:])
        response.headers = {"Content-Range": f"bytes 5-{len(data) - 1}/{len(data)}"}
        self.connect.return_value = response
        media.install_media_tools(self.cancel, self.progress)
        self.assertEqual(self.connect.call_args.args[0].get_header("Range"), "bytes=5-")
        self.assertCountEqual([p.name for p in self.tools.iterdir()],
                              ["ffmpeg.exe", "ffprobe.exe", "FFmpeg-LICENSE.txt"])
        self.assertEqual((self.tools / "ffmpeg.exe").read_bytes(), b"bin/ffmpeg.exe")
        self.assertFalse((self.root / "other").exists())

    def test_verify_existing_archive_and_preserve_user_files(self):
        self.tools.mkdir()
        data = self.package()
        self.archive.write_bytes(b"x" * len(data))
        with self.assertRaisesRegex(ValueError, "校验失败"):
            media.install_media_tools(self.cancel, self.progress)
        self.assertIsNone(media.find_tool("ffmpeg"))
        self.archive.write_bytes(data)
        (self.tools / "ffprobe.exe").write_bytes(b"custom")
        media.install_media_tools(self.cancel, self.progress)
        self.assertEqual(self.archive.read_bytes(), data)
        self.assertEqual((self.tools / "ffprobe.exe").read_bytes(), b"custom")
        self.assertTrue(media.find_tool("ffmpeg"))
        self.connect.assert_not_called()
