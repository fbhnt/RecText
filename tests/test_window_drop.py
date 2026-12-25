"""Run with .venv\\Scripts\\python.exe -m unittest discover -s tests."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import PySide6
from PySide6.QtCore import QEventLoop, QMimeData, QObject, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QFontDatabase, QWheelEvent,
)
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from backend import queue_manager
from desktop.bridge import RecTextBridge

ROOT = Path(__file__).resolve().parents[1]


class WindowDropTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt = Path(PySide6.__file__).parent
        dirs = (ROOT / "runtime", ROOT / "tools", qt, qt.parent / "shiboken6")
        for directory in dirs:
            if os.name == "nt" and directory.is_dir():
                cls.enterClassContext(os.add_dll_directory(str(directory)))
        cls.env = patch.dict(os.environ, {
            "PATH": os.pathsep.join(map(str, dirs)) + os.pathsep + os.environ["PATH"],
            "QT_QPA_PLATFORM": "offscreen",
            "QT_QUICK_BACKEND": "software",
            "QT_QUICK_CONTROLS_STYLE": "Basic",
        })
        cls.env.start()
        cls.addClassCleanup(cls.env.stop)
        cls.app = QApplication.instance() or QApplication([])
        if not QFontDatabase.families():
            for name in ("msyh.ttc", "segoeui.ttf"):
                QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.enterContext(patch.multiple(
            queue_manager, DB_PATH=self.root / "jobs.json", SETTINGS_PATH=self.root / "settings.json",
            CACHE_DIR=self.root, OUTPUTS_DIR=self.root,
        ))
        self.load_window()

    def load_window(self):
        self.bridge = RecTextBridge()
        self.engine = QQmlApplicationEngine()
        self.engine.rootContext().setContextProperty("bridge", self.bridge)
        warnings = []
        self.engine.warnings.connect(lambda messages: warnings.extend(m.toString() for m in messages))
        self.engine.load(QUrl.fromLocalFile(str(ROOT / "desktop/qml/Main.qml")))
        self.assertTrue(self.engine.rootObjects(), warnings)
        self.window = self.engine.rootObjects()[0]
        self.assertIsInstance(self.window, QQuickWindow)
        QTest.qWait(300)

    def tearDown(self):
        self.window.hide()
        self.engine.deleteLater()
        QTest.qWait(30)

    def send(self, event):
        self.app.sendEvent(self.window, event)
        return event.isAccepted()

    def toggle_section(self, section, x=30):
        point = section.mapToScene(QPointF(x, 18)).toPoint()
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(300)

    def complete_job(self, name, text):
        source = self.root / name
        source.touch()
        queue = self.bridge.queue
        engine = Mock()
        engine.get_status.return_value = {"status": "ready"}
        engine.transcribe.return_value = {"text": text}
        with patch.object(queue, "engine", engine), patch.object(queue_manager, "_extract_audio_16k"), \
                patch.object(self.bridge, "_show_windows_notification"):
            jid = queue.add_job(str(source), auto_start=True)["id"]
            queue._process_one(jid)
            self.app.processEvents()
        source.unlink()
        return jid

    def test_export_collision_preserves_every_text_before_clear(self):
        target = self.root / "exports"
        target.mkdir()
        self.bridge.updateSettings({"clear_exported_jobs": True, "merge_export_dir": str(target)})
        self.complete_job("a.mp3", "one")
        self.complete_job("a.wav", "two")
        self.complete_job("a_2.mp4", "three")
        (target / "a.txt").write_text("existing")
        finished = QEventLoop()
        self.bridge.toast.connect(lambda msg, kind: finished.quit() if not msg.startswith("正在") else None)
        self.bridge.batchExportToDir("txt", str(target))
        QTimer.singleShot(3000, finished, finished.quit)
        finished.exec()
        self.assertEqual((target / "a.txt").read_text(), "existing")
        self.assertEqual(self.bridge.queue.list_jobs(), [])
        self.assertTrue(self.bridge.exportMergedText("first merge"))
        self.assertTrue(self.bridge.exportMergedText("second merge"))
        self.assertCountEqual([p.read_text() for p in target.iterdir()],
                              ["existing", "one", "two", "three", "first merge", "second merge"])

    def test_dirty_editor_protects_draft_on_close_and_failed_save(self):
        jid = self.complete_job("clip.wav", "original")
        self.bridge.selectJob(jid)
        dialog = self.window.findChild(QObject, "detailDialog")
        dialog.open()
        QTest.qWait(310)
        preview = dialog.property("contentItem").property("item")
        prompt = preview.findChild(QObject, "leaveConfirm")
        editor = preview.findChild(QQuickItem, "transcriptEditor")

        def click(name):
            button = preview.findChild(QQuickItem, name)
            point = button.mapToScene(button.boundingRect().center()).toPoint()
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
            QTest.qWait(280)

        click("editTranscript")
        editor.setProperty("text", "new text")
        self.assertTrue(preview.property("dirty"))
        self.window.close()
        QTest.qWait(270)
        self.assertTrue(self.window.isVisible() and prompt.property("visible"))
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(220)
        self.assertFalse(prompt.property("visible"))
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(280)
        self.assertTrue(prompt.property("visible"))
        with patch.object(Path, "replace", side_effect=PermissionError("locked")), \
                self.assertLogs(queue_manager.logger, "WARNING"):
            click("saveDraft")
        self.assertTrue(preview.property("dirty"))
        self.assertEqual(editor.property("text"), "new text")
        self.assertIsNone(self.bridge.queue.get_job(jid)["edited_text"])
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(3, 3))
        QTest.qWait(290)
        self.assertTrue(prompt.property("visible"))
        click("saveDraft")
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(self.bridge.queue.get_job(jid)["edited_text"], "new text")

    def test_switch_transcript_tab_requires_discard_and_auto_dir_can_be_cleared(self):
        self.bridge.updateSettings({"auto_save_dir": str(self.root)})
        sheet = self.window.findChild(QQuickItem, "settingsSheet")
        sheet.setProperty("open", True)
        QTest.qWait(290)
        self.toggle_section(sheet.findChildren(QQuickItem, "settingsSection")[1])
        clear = sheet.findChild(QQuickItem, "autoClearBtn")
        self.assertTrue(clear.isVisible())
        clear.clicked.emit()
        self.assertFalse(clear.isVisible())
        self.assertEqual(queue_manager.load_settings()["auto_save_dir"], "")
        sheet.setProperty("open", False)
        jid = self.complete_job("clip.wav", "original")
        self.bridge.selectJob(jid)
        dialog = self.window.findChild(QObject, "detailDialog")
        dialog.open()
        QTest.qWait(310)
        preview = dialog.property("contentItem").property("item")
        preview.findChild(QQuickItem, "editTranscript").clicked.emit()
        preview.findChild(QQuickItem, "transcriptEditor").setProperty("text", "draft")
        tab = preview.findChild(QQuickItem, "transcriptTabs")
        srt = next(c for c in tab.childItems() if c.objectName() == "transcriptTab_srt")
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier,
                         srt.mapToScene(srt.boundingRect().center()).toPoint())
        QTest.qWait(270)
        self.assertEqual(preview.property("currentTab"), "plain")
        self.assertTrue(preview.findChild(QObject, "leaveConfirm").property("visible"))
        preview.findChild(QQuickItem, "discardDraft").clicked.emit()
        self.assertEqual(preview.property("currentTab"), "srt")
        self.assertIsNone(self.bridge.queue.get_job(jid)["edited_text"])

    def test_pause_cancel_last_and_block_engine_changes(self):
        self.complete_job("history.wav", "history")
        source = self.root / "later.wav"
        source.touch()
        job = self.bridge.queue.add_job(str(source), auto_start=True)
        QTest.qWait(310)
        self.assertEqual(self.bridge.batchProgress["total"], 1)
        self.assertEqual(self.bridge.batchProgress["finished"], 0)
        with patch.object(self.bridge.engine, "unload") as unload, \
                patch.object(self.bridge, "_load_engine_worker") as reload:
            self.bridge.unloadEngine()
            self.bridge.reloadEngine()
            unload.assert_not_called()
            reload.assert_not_called()
        self.bridge.togglePause()
        self.bridge.cancelJob(job["id"])
        QTest.qWait(320)
        self.assertFalse(self.bridge.batchProgress["active"])
        self.assertEqual(self.window.findChild(QQuickItem, "queueButton").property("text"), "开始全部")

    def test_export_dialogs_use_main_window_and_preserve_format(self):
        clip = self.root / "clip.wav"
        clip.touch()
        job = self.bridge.queue.add_job(str(clip))
        self.bridge.queue.events.publish("job", {**job, "status": "completed"})
        QTest.qWait(300)
        row = self.window.findChild(QQuickItem, "batchFormats")
        buttons = [item for item in row.childItems() if item.property("modelData")]
        formats = ["txt", "srt", "vtt", "json"]
        self.assertEqual([b.property("text").lower() for b in buttons], formats)
        with patch("desktop.bridge.run_centered_native_dialog") as picker, \
                patch.object(self.bridge, "batchExportToDir") as batch, \
                patch.object(self.bridge, "exportJobToFile") as single:
            picker.return_value = str(self.root)
            for button in buttons:
                point = button.mapToScene(button.boundingRect().center()).toPoint()
                QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
            picker.return_value = ""
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
            self.assertEqual(batch.call_args_list, [call(fmt, str(self.root)) for fmt in formats])

            for fmt in [*formats, "txt_ts"]:
                picker.return_value = (str(self.root / "output"), "")
                self.bridge.pickJobExportFile(job["id"], fmt)
                ext = "txt" if fmt == "txt_ts" else fmt
                single.assert_called_with(job["id"], fmt, str(self.root / f"output.{ext}"))
            picker.return_value = ("", "")
            self.bridge.pickJobExportFile(job["id"], "txt")
            self.assertEqual(single.call_count, 5)
            self.assertEqual(picker.call_count, 11)
            self.assertTrue(all(c.args[0] is self.window for c in picker.call_args_list))

    def test_secondary_dialog_transitions(self):
        for name in ("mergeDialog", "clearAllConfirm", "detailDialog"):
            with self.subTest(name=name):
                dialog = self.window.findChild(QObject, name)
                frames = []
                dialog.opacityChanged.connect(lambda: frames.append(dialog.property("opacity")))
                dialog.open()
                QTest.qWait(300)
                self.assertTrue(dialog.property("opened"))
                self.assertTrue(any(0 < opacity < 1 for opacity in frames))
                self.assertEqual(dialog.property("scale"), 1)
                frames.clear()
                QTest.keyClick(self.window, Qt.Key_Escape)
                QTest.qWait(210)
                self.assertTrue(any(0 < opacity < 1 for opacity in frames))
                self.assertFalse(dialog.property("visible"))

    def test_theme_switch_updates_upload_and_gpu_immediately(self):
        button = self.window.findChild(QQuickItem, "themeButton")
        center = button.mapToScene(button.boundingRect().center()).toPoint()
        icon = self.window.findChild(QQuickItem, "dropIcon")
        gpu = self.window.findChild(QQuickItem, "gpuStatus")

        def colors():
            return [item.property("color") for item in (icon, icon.parentItem(), gpu)]

        for _ in range(2):
            before = colors()
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, center)
            immediate = colors()
            for old, new in zip(before, immediate):
                self.assertNotEqual(old, new)
            QTest.qWait(260)
            self.assertEqual(colors(), immediate)

    def test_settings_header_hover_does_not_flash(self):
        self.window.findChild(QQuickItem, "settingsSheet").setProperty("open", True)
        QTest.qWait(300)
        section = self.window.findChild(QQuickItem, "settingsSection")
        # Sample the empty space between the heading and its arrow.
        point = section.mapToScene(QPointF(section.width() * 0.75, 19)).toPoint()

        def lightness():
            frame = self.window.grabWindow()
            scale = frame.width() / self.window.width()
            return frame.pixelColor(point * scale).lightness()

        outside = QPoint(50, 50)
        QTest.mouseMove(self.window, outside)
        QTest.qWait(180)
        for target in (point, outside):
            samples = [lightness()]
            QTest.mouseMove(self.window, target)
            for _ in range(12):
                QTest.qWait(16)
                samples.append(lightness())
            ends = (samples[0], samples[-1])
            self.assertNotEqual(*ends)
            self.assertGreaterEqual(min(samples), min(ends) - 1)
            self.assertLessEqual(max(samples), max(ends) + 1)

    def load_splash(self):
        self.engine.load(QUrl.fromLocalFile(str(ROOT / "desktop/qml/Startup.qml")))
        self.assertEqual(len(self.engine.rootObjects()), 2)
        return self.engine.rootObjects()[-1]

    def test_startup_prepares_hidden_main_before_model_is_ready(self):
        self.bridge._startup_pending = True
        splash = self.load_splash()
        loader = splash.findChild(QQuickItem, "mainLoader")
        loaded = QSignalSpy(loader.loaded)
        ready = QSignalSpy(splash.mainReady)
        splash.prepareMain(QUrl.fromLocalFile(str(ROOT / "desktop/qml/Main.qml")))
        self.assertTrue(loaded.count() or loaded.wait(3000))
        main = loader.property("item")
        self.assertIsInstance(main, QQuickWindow)
        self.assertIsNone(main.transientParent())
        self.assertFalse(main.isVisible())
        self.assertEqual(ready.count(), 0)
        self.bridge.queue.events.publish("engine", {"status": "ready"})
        self.assertTrue(ready.wait(1000))
        self.assertIs(ready.at(0)[0], main)
        main.show()
        splash.close()
        self.bridge.queue.events.publish("engine", {"status": "ready"})
        QTest.qWait(100)
        self.assertTrue(main.isVisible())
        self.assertEqual(ready.count(), 1)
        main.hide()

    def test_startup_model_error_before_main_load_still_opens_main(self):
        self.bridge._startup_pending = True
        splash = self.load_splash()
        ready = QSignalSpy(splash.mainReady)
        self.bridge.queue.events.publish("engine", {"status": "error"})
        self.app.processEvents()
        self.assertFalse(self.bridge.startupPending)
        self.assertEqual(ready.count(), 0)
        splash.prepareMain(QUrl.fromLocalFile(str(ROOT / "desktop/qml/Main.qml")))
        self.assertTrue(ready.count() or ready.wait(3000))
        self.assertIsInstance(ready.at(0)[0], QQuickWindow)
        self.assertEqual(ready.count(), 1)
        splash.close()

    def test_startup_indicator_moves_left_to_right(self):
        splash = self.load_splash()
        QTest.qWait(180)

        def labels():
            return [item.property("text") for item in splash.findChildren(QQuickItem)
                    if item.property("text")]

        icon = splash.findChild(QQuickItem, "startupIcon")
        self.assertFalse(icon.property("sourceSize").isEmpty())
        self.assertCountEqual(labels(), ["RecText", "正在检测显卡与识别模型…"])
        self.bridge.queue.events.publish("engine", {"active_backend": "pytorch", "status": "loading"})
        indicator = splash.findChild(QQuickItem, "startupIndicator")
        track = indicator.parentItem()
        QTest.qWait(60)
        self.assertCountEqual(labels(), ["RecText", "正在加载识别模型，请稍候…"])
        # XAnimator moves the rendered pixels, not the item's GUI-thread x property.
        center = track.mapToScene(QPointF(0, track.height() / 2))
        color = indicator.property("color")
        positions = []
        for _ in range(18):
            frame = splash.grabWindow()
            scale = frame.width() / splash.width()
            hits = [x for x in range(int(track.width()))
                    if frame.pixelColor(round((center.x() + x) * scale), round(center.y() * scale)) == color]
            if hits:
                positions.append((hits[0] + hits[-1]) / 2)
            QTest.qWait(100)
        splash.close()
        # The only leftward jump should be a wrap from the right edge.
        wraps = [(a, b) for a, b in zip(positions, positions[1:]) if b < a]
        self.assertTrue(wraps)
        for before, after in wraps:
            self.assertGreater(before, track.width() * 0.8)
            self.assertLess(after, track.width() * 0.2)

    def test_drop_prompt_and_cancel(self):
        win = self.window
        self.assertFalse(win.flags() & Qt.WindowMaximizeButtonHint)
        title = win.findChild(QObject, "dropTitle")
        icon = win.findChild(QObject, "dropIcon")
        hint = win.findChild(QObject, "dropHintText")
        self.assertEqual(title.property("text"), "拖入音视频或文件夹")
        self.assertEqual(icon.property("glyph"), "upload")
        mime = QMimeData()
        urls = [QUrl.fromLocalFile(str(self.root / f"{i}.wav")) for i in range(500)]
        mime.setUrls(urls)
        args = (Qt.CopyAction | Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        size = win.size()
        before = win.grabWindow()
        with patch.object(self.bridge, "importPaths") as submit:
            self.assertTrue(self.send(QDragEnterEvent(QPointF(0, 0), *args)))
            self.assertTrue(self.bridge.fileDragActive)
            self.assertEqual(title.property("text"), "松开鼠标即可导入")
            self.assertEqual(icon.property("glyph"), "download")
            self.assertFalse(hint.property("visible"))
            for x, y in [(0, size.height()-1), (size.width()-1, size.height()-1),
                         (size.width()-1, 0), (300, 24), (300, 320)]:
                self.assertTrue(self.send(QDragMoveEvent(QPointF(x, y), *args)))
            QTest.qWait(200)
            self.assertEqual(size, win.size())
            self.assertNotEqual(before, win.grabWindow())
            self.send(QDragLeaveEvent())
            self.assertFalse(self.bridge.fileDragActive)
            self.assertEqual(icon.property("glyph"), "download")
            QTest.qWait(105)
            self.assertEqual(icon.property("glyph"), "upload")
            QTest.qWait(160)
            self.assertEqual(before, win.grabWindow())
            submit.assert_not_called()
            mime.setUrls([QUrl("https://example.org/media.wav")])
            self.assertFalse(self.send(QDragEnterEvent(QPointF(40, 40), *args)))
            self.assertFalse(self.bridge.fileDragActive)
            self.send(QDragLeaveEvent())
            mime.setUrls(urls)
            self.assertTrue(self.send(QDragEnterEvent(QPointF(40, 40), *args)))
            release = QDropEvent(QPointF(2, 2), *args)
            self.assertTrue(self.send(release))
            self.assertEqual(release.dropAction(), Qt.CopyAction)
            submit.assert_called_once_with(urls, True, False)
            self.assertEqual(title.property("text"), "松开鼠标即可导入")
            QTest.qWait(105)
            self.assertEqual(title.property("text"), "拖入音视频或文件夹")
            self.assertEqual(icon.property("glyph"), "upload")

    def test_filter_switch_motion_and_rapid_retarget(self):
        statuses = ["pending", "completed", "completed", "failed", "cancelled"]
        self.bridge.queue.events.publish("jobs_batch", [
            {"id": str(i), "name": f"clip-{i}.wav", "status": status}
            for i, status in enumerate(statuses)
        ])
        QTest.qWait(300)
        strip = self.window.findChild(QQuickItem, "filterStrip")
        indicator = strip.findChild(QQuickItem, "filterIndicator")
        tabs = {item.objectName(): item for item in strip.childItems()}

        def pick(key, expected):
            tab = tabs["filter_" + key]
            point = tab.mapToScene(tab.boundingRect().center()).toPoint()
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
            self.assertEqual(self.window.property("currentFilter"), key)
            model = self.bridge.jobModel
            self.assertEqual([model.data(model.index(i, 0), model.StatusRole)
                              for i in range(model.rowCount())], expected)

        def aligned(key):
            tab = tabs["filter_" + key]
            self.assertTrue(tab.property("checked"))
            self.assertAlmostEqual(indicator.x(), tab.x())
            self.assertAlmostEqual(indicator.width(), tab.width())

        aligned("all")
        frames = []
        indicator.xChanged.connect(lambda: frames.append((indicator.x(), indicator.width())))
        pick("failed", ["failed", "cancelled"])
        QTest.qWait(340)
        aligned("failed")
        self.assertTrue(any(tabs["filter_all"].x() < x < indicator.x() and width > indicator.width()
                            for x, width in frames))

        pick("all", statuses)
        QTest.qWait(75)
        pick("active", ["pending"])
        QTest.qWait(45)
        pick("completed", ["completed", "completed"])
        self.window.setWidth(self.window.minimumWidth())
        QTest.qWait(340)
        aligned("completed")
        self.bridge.queue.events.publish("jobs_batch", [{"id": "next", "status": "pending"}])
        QTest.qWait(340)
        aligned("all")

    def test_batch_toolbar_motion(self):
        self.enterContext(patch("desktop.bridge.missing_files", return_value=[]))
        self.enterContext(patch("desktop.bridge.find_tool", return_value="ffmpeg.exe"))
        self.bridge.queue.events.publish("engine", {"status": "ready", "active_backend": "pytorch"})
        self.window.setWidth(self.window.minimumWidth())
        button = self.window.findChild(QQuickItem, "queueButton")
        actions = self.window.findChild(QQuickItem, "batchActions")
        queue = self.bridge.queue
        clip = self.root / "clip.wav"
        clip.touch()
        jobs, _ = queue.add_local_paths([str(clip)])
        QTest.qWait(350)

        right = button.parentItem().width()
        start_x, actions_x = button.x(), actions.x()
        self.assertEqual(button.property("text"), "开始全部")
        self.assertAlmostEqual(start_x + button.width(), right)
        self.assertAlmostEqual(actions_x + actions.width() + actions.property("spacing"), start_x)
        center = button.mapToScene(button.boundingRect().center()).toPoint()
        for label in ("暂停队列", "继续队列", "暂停队列"):
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, center)
            QTest.qWait(80)
            self.assertEqual(button.property("text"), label)
            self.assertAlmostEqual(button.x(), start_x)

        # Sample actual frames instead of assuming a particular refresh rate.
        slide, reflow = [], []
        button.xChanged.connect(lambda: slide.append((button.x(), actions.x())))
        actions.xChanged.connect(lambda: reflow.append(actions.x()))
        with patch.object(self.bridge, "_show_windows_notification"):
            queue.events.publish("job", {**jobs[0], "status": "completed", "progress": 1})
            queue.events.publish("queue_state", {"counts": {"total": 1, "completed": 1}})
            QTest.qWait(850)
        self.assertTrue(any(start_x < x < right and row_x == actions_x for x, row_x in slide))
        self.assertFalse(button.isVisible())
        self.assertGreaterEqual(button.mapToScene(QPointF()).x(), self.window.width())
        self.assertGreater(max(reflow), actions.x())
        self.assertAlmostEqual(actions.x() + actions.width(), right)

        queue.events.publish("jobs_batch", [{"id": "next", "name": "next.wav", "status": "pending"}])
        QTest.qWait(350)
        self.assertTrue(button.isVisible() and button.isEnabled())
        self.assertEqual(button.property("text"), "开始全部")
        self.assertAlmostEqual(button.x(), start_x)
        self.assertAlmostEqual(actions.x(), actions_x)

    def click_item(self, item):
        self.assertTrue(item.isVisible() and item.isEnabled(), item.objectName())
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(270)

    def test_missing_models_prompt_once_then_block_transcription(self):
        self.bridge.updateSettings({"models_dir": str(self.root), "auto_load_model": False})
        self.enterContext(patch("desktop.bridge.find_tool", return_value="ffmpeg.exe"))
        download = self.enterContext(patch("desktop.bridge.download_models"))
        self.enterContext(patch.object(self.bridge.queue, "start"))
        detected = {"status": "idle", "active_backend": "pytorch"}
        with patch.object(self.bridge.engine, "detect_device", return_value=detected) as check, \
                patch.object(self.bridge.engine, "load") as load:
            self.window.hide()
            self.bridge.start_services()
            QTest.qWait(150)
            check.assert_called_once()
            load.assert_not_called()
        dialog = self.window.findChild(QObject, "setupDialog")
        self.assertFalse(dialog.property("visible"))
        self.window.show()
        QTest.qWait(300)
        self.assertTrue(dialog.property("opened"))
        self.assertTrue(dialog.property("modal"))
        self.assertEqual(self.window.findChild(QQuickItem, "setupTitle").property("text"), "补齐识别模型")
        self.assertIn("无法开始转写", self.window.findChild(QQuickItem, "setupHint").property("text"))
        self.assertEqual(self.window.findChild(QQuickItem, "setupScheme").property("label"), "NVIDIA 方案")
        self.click_item(self.window.findChild(QQuickItem, "dismissSetup"))
        self.bridge.scanModels()
        QTest.qWait(100)
        self.assertFalse(dialog.property("visible"))
        self.click_item(self.window.findChild(QQuickItem, "gpuStatus"))
        self.assertTrue(dialog.property("visible"))
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(220)
        self.assertFalse(dialog.property("visible"))
        with patch.object(self.bridge.queue, "start_all") as start:
            self.bridge.startAll()
            QTest.qWait(350)
            start.assert_not_called()
        self.assertTrue(dialog.property("visible"))
        self.click_item(self.window.findChild(QQuickItem, "manageModels"))
        sheet = self.window.findChild(QQuickItem, "settingsSheet")
        self.assertTrue(sheet.property("open"))
        self.assertTrue(sheet.findChild(QQuickItem, "downloadModels").isVisible())
        self.assertTrue(self.bridge.modelPlan["missing"])
        download.assert_not_called()

    def test_amd_setup_names_required_resources(self):
        self.enterContext(patch("desktop.bridge.find_tool", return_value=None))
        self.bridge.updateSettings({"models_dir": str(self.root)})
        self.bridge.queue.events.publish("engine", {"status": "idle", "active_backend": "onnx_dml"})
        QTest.qWait(300)
        self.assertTrue(self.window.findChild(QObject, "setupDialog").property("opened"))
        self.assertEqual(self.window.findChild(QQuickItem, "setupTitle").property("text"), "补齐必要资源")
        scheme = self.window.findChild(QQuickItem, "setupScheme")
        self.assertTrue(scheme.isVisible())
        self.assertEqual(scheme.property("label"), "AMD 方案")

    def test_nvidia_missing_cuda_runtime_setup_and_reprobe(self):
        self.bridge.updateSettings({"models_dir": str(self.root), "auto_load_model": False})
        runtime_ready = False
        self.enterContext(patch("desktop.bridge.cuda_runtime_available", side_effect=lambda: runtime_ready))
        missing = self.enterContext(patch("desktop.bridge.missing_files", return_value=["FireRedLID/model.pth.tar"]))
        tools = self.enterContext(patch("desktop.bridge.find_tool", return_value=None))
        self.bridge.queue.events.publish("engine", {
            "status": "idle", "active_backend": "pytorch", "needs_cuda_runtime": True,
            "gpu": {"device_name": "NVIDIA GeForce RTX 5070", "cuda_available": False, "vram_total_mb": 12288},
        })
        QTest.qWait(300)
        dialog = self.window.findChild(QObject, "setupDialog")
        self.assertTrue(dialog.property("opened"))
        self.assertEqual(self.window.findChild(QQuickItem, "setupTitle").property("text"), "补齐必要资源")
        cuda_row = self.window.findChild(QQuickItem, "setupCudaRuntime")
        self.assertTrue(cuda_row.isVisible())
        self.assertEqual(cuda_row.property("label"), "CUDA 运行库")
        self.assertEqual(cuda_row.property("sizeText"), "2.7 GB")
        scheme = self.window.findChild(QQuickItem, "setupScheme")
        self.assertTrue(scheme.isVisible())
        self.assertEqual(scheme.property("label"), "NVIDIA 方案")

        # When only CUDA runtime is missing, title specifically prompts for CUDA runtime and blocks startAll
        missing.return_value = []
        tools.return_value = "ffmpeg.exe"
        self.bridge.scanModels()
        QTest.qWait(100)
        self.assertEqual(self.window.findChild(QQuickItem, "setupTitle").property("text"), "补齐 CUDA 运行库")
        with patch.object(self.bridge.queue, "start_all") as start:
            self.bridge.startAll()
            start.assert_not_called()

        # Restore all 3 missing resources and verify download order + re-probe
        missing.return_value = ["FireRedLID/model.pth.tar"]
        tools.return_value = None
        self.bridge.scanModels()
        QTest.qWait(100)
        order = []

        def do_runtime(cancel, report):
            nonlocal runtime_ready
            order.append("runtime")
            runtime_ready = True
            report("CUDA 运行库", 1, 1)

        def do_tools(cancel, report):
            order.append("tools")
            tools.return_value = "ffmpeg.exe"
            report("FFmpeg", 1, 1)

        def do_models(root, paths, cancel, report):
            order.append("models")
            missing.return_value = []
            report(paths[0], 1, 1)

        self.enterContext(patch("desktop.bridge.install_cuda_runtime", side_effect=do_runtime))
        self.enterContext(patch("desktop.bridge.install_media_tools", side_effect=do_tools))
        self.enterContext(patch("desktop.bridge.download_models", side_effect=do_models))
        with patch.object(self.bridge, "_check_device") as reprobe:
            self.click_item(self.window.findChild(QQuickItem, "downloadSetup"))
            QTest.qWait(200)
            self.assertEqual(order, ["runtime", "tools", "models"])
            reprobe.assert_called_once()
        self.assertFalse(self.bridge.modelTransfer["running"])
        self.assertFalse(dialog.property("visible"))

    def test_only_ffmpeg_blocks_when_models_present(self):
        self.enterContext(patch("desktop.bridge.missing_files", return_value=[]))
        tools = self.enterContext(patch("desktop.bridge.find_tool", return_value=None))
        self.complete_job("history.wav", "history")
        self.bridge.queue.events.publish("engine", {"status": "idle", "active_backend": "pytorch"})
        QTest.qWait(300)
        dialog = self.window.findChild(QObject, "setupDialog")
        self.assertTrue(dialog.property("opened"))
        self.assertIn("历史记录", self.window.findChild(QQuickItem, "setupHint").property("text"))
        self.assertEqual(self.window.findChild(QQuickItem, "setupTitle").property("text"), "补齐媒体工具")
        tools.side_effect = lambda name: "ffmpeg.exe" if name == "ffmpeg" else None
        self.bridge.scanModels()
        QTest.qWait(220)
        self.assertFalse(dialog.property("visible"))
        self.assertTrue(self.bridge.modelPlan["needsProbe"])
        with patch.object(self.bridge.queue, "start_all") as start:
            self.bridge.startAll()
            start.assert_called_once()

    def test_complete_models_without_optional_probe_skip_prompt(self):
        self.enterContext(patch("desktop.bridge.missing_files", return_value=[]))
        self.enterContext(patch("desktop.bridge.find_tool", side_effect=lambda name: name == "ffmpeg"))
        dialog = self.window.findChild(QObject, "setupDialog")
        self.bridge.queue.events.publish("engine", {"status": "ready", "active_backend": "onnx_dml"})
        QTest.qWait(300)
        self.assertTrue(self.bridge.modelPlan["needsProbe"])
        self.assertFalse(dialog.property("visible"))
        with patch.object(self.bridge.queue, "start_all") as start:
            self.bridge.startAll()
            start.assert_called_once()

    def test_download_setup_only_on_click_then_close(self):
        self.bridge.updateSettings({"models_dir": str(self.root), "auto_load_model": False})
        missing = self.enterContext(patch("desktop.bridge.missing_files", return_value=["FireRedLID/model.pth.tar"]))
        tools = self.enterContext(patch("desktop.bridge.find_tool", return_value=None))
        def install(cancel, report):
            tools.return_value = "installed"
            report("FFmpeg", 1, 1)

        def fetch(root, paths, cancel, report):
            missing.return_value = []
            report(paths[0], 1, 1)

        install_tools = self.enterContext(patch("desktop.bridge.install_media_tools", side_effect=install))
        download = self.enterContext(patch("desktop.bridge.download_models", side_effect=fetch))
        reload = self.enterContext(patch.object(self.bridge, "reloadEngine"))
        self.bridge.queue.events.publish("engine", {"status": "idle", "active_backend": "pytorch"})
        QTest.qWait(300)
        dialog = self.window.findChild(QObject, "setupDialog")
        self.assertTrue(dialog.property("opened"))
        self.assertEqual(self.bridge.modelPlan["modules"], "方言分类")
        install_tools.assert_not_called()
        download.assert_not_called()
        self.click_item(self.window.findChild(QQuickItem, "downloadSetup"))
        QTest.qWait(150)
        install_tools.assert_called_once()
        download.assert_called_once()
        self.assertFalse(self.bridge.modelTransfer["running"])
        self.assertFalse(dialog.property("visible"))
        reload.assert_not_called()

    def test_gpu_error_does_not_offer_model_download(self):
        self.bridge.queue.events.publish("engine", {"status": "error", "active_backend": "auto", "error": "显卡不可用"})
        QTest.qWait(300)
        dialog = self.window.findChild(QObject, "setupDialog")
        self.assertTrue(dialog.property("opened"))
        self.assertTrue(dialog.property("gpuError"))
        self.assertEqual(self.window.findChild(QQuickItem, "downloadSetup").property("text"), "重新检测")
        with patch("desktop.bridge.download_models") as download, \
                patch("desktop.bridge.install_media_tools") as tools:
            self.bridge.toggleSetupDownload()
            self.assertFalse(self.bridge.modelTransfer["running"])
            tools.assert_not_called()
            download.assert_not_called()

    def test_engine_and_decoder_selection(self):
        self.bridge.updateSettings({"models_dir": str(self.root)})
        self.enterContext(patch("desktop.bridge.find_tool", return_value="installed"))
        sheet = self.window.findChild(QQuickItem, "settingsSheet")
        sheet.setProperty("open", True)
        QTest.qWait(300)
        self.toggle_section(sheet.findChild(QQuickItem, "settingsSection"))
        def option(row, name):
            choices = sheet.findChild(QQuickItem, row).childItems()
            return next(item for item in choices if item.objectName() == name)

        self.assertIsNone(sheet.findChild(QQuickItem, "backendOptions"))
        device = sheet.findChild(QQuickItem, "detectedEngine")
        ctc = option("decoderOptions", "decoder_ctc")
        half = sheet.findChild(QQuickItem, "cudaHalf")
        self.assertFalse(half.isVisible() or ctc.isVisible())
        self.bridge.queue.events.publish("engine", {"status": "idle", "active_backend": "pytorch"})
        QTest.qWait(270)
        self.assertIn("NVIDIA CUDA", device.property("text"))
        self.assertTrue(half.isVisible())
        self.assertFalse(ctc.isVisible())
        self.bridge.queue.events.publish("engine", {"status": "idle", "active_backend": "onnx_dml"})
        QTest.qWait(270)
        self.assertIn("AMD DirectML", device.property("text"))
        self.assertTrue(ctc.isVisible())
        self.assertFalse(half.isVisible())
        self.click_item(ctc)
        self.assertEqual(queue_manager.load_settings()["onnx_decoder_mode"], "ctc")
        self.assertNotIn("backend", queue_manager.load_settings())
        needed = self.bridge.modelPlan["missing"]
        self.assertIn("FireRedASR2-AED-ONNX/ctc.int8.onnx", needed)
        self.assertNotIn("FireRedASR2-AED-ONNX/decoder.int8.onnx", needed)
        self.assertTrue(sheet.findChild(QQuickItem, "downloadModels").isVisible())
        self.bridge.queue.events.publish("engine", {"status": "idle", "active_backend": "pytorch"})
        QTest.qWait(270)
        self.assertFalse(ctc.isVisible())
        self.assertTrue(half.isVisible())
        self.assertFalse(any("ONNX" in path for path in self.bridge.modelPlan["missing"]))

    def test_settings_sections_expand_independently(self):
        sheet = self.window.findChild(QQuickItem, "settingsSheet")
        sheet.setProperty("open", True)
        QTest.qWait(300)
        scroll = sheet.findChild(QQuickItem, "settingsScroll")
        sections = sheet.findChildren(QQuickItem, "settingsSection")
        self.assertEqual([s.property("title") for s in sections], [
            "引擎功能模块", "TXT 排版与自动保存", "合并文案导出", "批次行为",
        ])
        self.assertFalse(any(s.property("expanded") for s in sections))
        original = self.bridge.settings

        engine, txt, merge, batch = sections
        initial_height = engine.height()
        initial_y = txt.y()
        frames = []
        engine.heightChanged.connect(lambda: frames.append(engine.height()))
        self.toggle_section(engine)
        self.assertTrue(engine.property("expanded"))
        self.assertTrue(any(initial_height < h < engine.height() for h in frames))
        self.assertGreater(txt.y(), initial_y)
        self.assertFalse(any(s.property("expanded") for s in (txt, merge, batch)))
        self.toggle_section(engine, engine.width() - 9)
        self.assertAlmostEqual(engine.height(), initial_height)
        self.assertAlmostEqual(txt.y(), initial_y)
        self.assertEqual(queue_manager.load_settings(), original)

        for section in (merge, txt):
            self.toggle_section(section)
        viewport = scroll.property("contentItem")
        viewport.setProperty("contentY", scroll.property("contentHeight") - scroll.height())
        QTest.qWait(50)
        self.toggle_section(batch)
        self.assertTrue(batch.property("expanded"))
        self.assertLessEqual(batch.mapToItem(scroll, QPointF(0, batch.height())).y(), scroll.height())
        self.assertEqual([s.property("expanded") for s in sections], [False, True, True, True])

    def test_settings_layout_survives_reopen_and_restart(self):
        def open_settings():
            sheet = self.window.findChild(QQuickItem, "settingsSheet")
            sheet.setProperty("open", True)
            QTest.qWait(300)
            scroll = sheet.findChild(QQuickItem, "settingsScroll")
            return sheet.findChildren(QQuickItem, "settingsSection"), scroll.property("contentItem")

        self.bridge.updateSettings({"enable_lid": False, "auto_save_dir": str(self.root)})
        sections, viewport = open_settings()
        self.toggle_section(sections[1])
        self.toggle_section(sections[0])
        viewport.setProperty("contentY", 90)
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(220)
        self.assertEqual(queue_manager.load_settings()["ui_settings_scroll_y"], 90)
        sections, viewport = open_settings()
        self.assertEqual([s.property("expanded") for s in sections], [True, True, False, False])
        self.assertEqual(viewport.property("contentY"), 90)

        viewport.setProperty("contentY", 120)
        with patch.object(self.bridge.engine, "unload"):
            self.window.close()
        self.engine.deleteLater()
        QTest.qWait(30)
        self.load_window()
        sections, viewport = open_settings()
        self.assertEqual([s.property("expanded") for s in sections], [True, True, False, False])
        self.assertEqual(viewport.property("contentY"), 120)
        self.assertFalse(self.bridge.settings["enable_lid"])
        self.assertEqual(self.bridge.settings["auto_save_dir"], str(self.root))

    def test_successive_imports_append_in_submission_order(self):
        folder = self.root / "batch"
        folder.mkdir()
        first = self.root / "first.wav"
        last = self.root / "last.wav"
        names = [f"part-{i}.wav" for i in range(8)]
        for path in [first, last, *(folder / name for name in reversed(names))]:
            path.touch()

        queue = self.bridge.queue
        queue.add_job(str(first))
        imported = QEventLoop()
        batches = []

        def on_import(count):
            batches.append(count)
            if len(batches) == 2:
                imported.quit()

        self.bridge.jobsImported.connect(on_import)
        self.bridge.importPaths([str(folder)], True, False)
        self.bridge.importPaths([str(last)], True, False)
        QTimer.singleShot(3000, imported, imported.quit)
        imported.exec()
        self.assertEqual(batches, [len(names), 1])
        expected = [first.name, *names, last.name]
        self.assertEqual([j["name"] for j in queue.list_jobs()], expected)
        model = self.bridge.jobModel
        self.assertEqual([model.data(model.index(i, 0), model.NameRole)
                          for i in range(model.rowCount())], expected)
        QTest.qWait(260)
        view = self.window.findChild(QQuickItem, "jobList")
        self.assertGreater(view.property("contentY"), 0)

    def test_import_scroll_and_preview(self):
        dialog = self.window.findChild(QObject, "detailDialog")
        preview = dialog.property("contentItem")
        self.assertIsNone(preview.property("item"))
        folder = self.root / "batch"
        folder.mkdir()
        for i in range(12):
            (folder / f"{i}.wav").touch()
        single = self.root / "clip %20.mp4"
        single.touch()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in (single, folder)])
        args = (Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        hint = self.window.findChild(QObject, "dropHintText")
        hint_changes = []
        hint.visibleChanged.connect(lambda: hint_changes.append(hint.property("visible")))
        imported = QEventLoop()
        self.bridge.jobsImported.connect(imported.quit)
        self.assertTrue(self.send(QDragEnterEvent(QPointF(100, 24), *args)))
        self.assertTrue(self.send(QDropEvent(QPointF(100, 24), *args)))
        QTimer.singleShot(3000, imported, imported.quit)
        imported.exec()
        self.assertEqual(self.bridge.counts["startable"], 13)
        self.assertEqual(self.bridge.selectedJobId, "")
        self.assertEqual(self.bridge.queue.list_jobs()[0]["name"], single.name)
        QTest.qWait(300)
        self.assertEqual(hint_changes, [])
        point = QPointF(120, 180)
        self.assertTrue(self.send(QDragEnterEvent(point, *args)))
        self.assertTrue(hint.property("visible"))
        self.assertEqual(hint.property("text"), "松开鼠标即可导入")
        self.send(QDragLeaveEvent())
        QTest.qWait(10)
        self.assertTrue(self.send(QDragEnterEvent(point, *args)))
        QTest.qWait(105)
        self.assertEqual(hint_changes, [True])
        self.send(QDragLeaveEvent())
        QTest.qWait(105)
        self.assertFalse(hint.property("visible"))
        self.send(QWheelEvent(point, point, QPoint(), QPoint(0, -120), Qt.NoButton,
                              Qt.NoModifier, Qt.NoScrollPhase, False))
        QTest.qWait(450)
        self.assertGreater(self.window.findChild(QObject, "jobList").property("contentY"), 0)
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point.toPoint())
        QTest.qWait(300)
        self.assertTrue(dialog.property("visible"))
        self.assertIsNotNone(preview.property("item"))
        self.assertTrue(self.bridge.selectedJobId)
        with patch.object(self.bridge, "importPaths") as submit:
            self.assertTrue(self.send(QDragEnterEvent(point, *args)))
            self.assertTrue(hint.property("visible"))
            self.assertTrue(self.send(QDropEvent(point, *args)))
            submit.assert_called_once_with(mime.urls(), True, False)
            self.assertTrue(hint.property("visible"))
            QTest.qWait(105)
            self.assertFalse(hint.property("visible"))
        dialog.close()
        QTest.qWait(250)
        self.assertIsNone(preview.property("item"))
        self.assertEqual(self.bridge.selectedJobId, "")
