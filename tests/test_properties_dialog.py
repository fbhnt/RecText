"""Run with .venv\\Scripts\\python.exe -m unittest tests.test_properties_dialog."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import PySide6
from PySide6.QtCore import QObject, QPointF, Qt, QUrl
from PySide6.QtGui import QFontDatabase
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from backend import queue_manager
from desktop.bridge import RecTextBridge, build_app_icon_pixmap

ROOT = Path(__file__).resolve().parents[1]


def _visible_texts(item):
    texts = []
    if item.isVisible():
        t = item.property("text")
        if isinstance(t, str) and t:
            texts.append(t)
        for child in item.childItems():
            texts.extend(_visible_texts(child))
    return texts


class PropertiesDialogTest(unittest.TestCase):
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
        root = Path(self.tmp.name)
        self.enterContext(patch.multiple(
            queue_manager, DB_PATH=root / "jobs.json", SETTINGS_PATH=root / "settings.json",
            CACHE_DIR=root, OUTPUTS_DIR=root,
        ))
        self.bridge = RecTextBridge()
        self.engine = QQmlApplicationEngine()
        self.engine.rootContext().setContextProperty("bridge", self.bridge)
        self.warnings = []
        self.engine.warnings.connect(lambda msgs: self.warnings.extend(m.toString() for m in msgs))
        self.engine.load(QUrl.fromLocalFile(str(ROOT / "desktop/qml/Main.qml")))
        self.assertTrue(self.engine.rootObjects(), self.warnings)
        self.window = self.engine.rootObjects()[0]
        self.assertIsInstance(self.window, QQuickWindow)
        QTest.qWait(300)

    def tearDown(self):
        self.window.hide()
        self.engine.deleteLater()
        QTest.qWait(30)

    def click(self, name):
        item = self.window.findChild(QQuickItem, name)
        self.assertIsNotNone(item, name)
        self.assertTrue(item.isVisible() and item.isEnabled(), name)
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(250)

    def test_title_bar_icon_opens_properties_dialog(self):
        button = self.window.findChild(QQuickItem, "propertiesButton")
        dialog = self.window.findChild(QObject, "propertiesDialog")
        self.assertEqual(button.property("glyph"), "circle-alert")
        self.assertEqual(button.property("tip"), "关于 RecText")
        self.assertIsNone(self.window.findChild(QObject, "titleContextMenu"))
        self.assertFalse(dialog.property("visible"))

        self.click("propertiesButton")
        self.assertTrue(dialog.property("visible"))
        default_height = dialog.property("height")
        self.assertLessEqual(default_height, self.window.height() - 32)
        self.assertLessEqual(dialog.property("width"), self.window.width())

        joined = "\n".join(_visible_texts(dialog.property("contentItem")))
        self.assertIn("关于 RecText", joined)
        self.assertIn("音视频批量转写", joined)
        self.assertNotIn("NVIDIA / AMD", joined)
        self.assertIn("感谢 FireRedTeam", joined)
        self.assertIn("FireRedASR2S", joined)
        self.assertNotIn("免费声明", joined)
        self.assertNotIn("本程序完全免费发布", joined)
        self.assertNotIn("立即申请退款", joined)
        self.assertIn("MITNC-1.0", joined)
        self.assertIn("禁止 Anthropic 及其关联方使用", joined)
        self.assertIn(
            "本软件基于 MITNC-1.0（MIT + NO CLAUDE）源码可用协议发布。\n"
            "本项目明确禁止 Anthropic, PBC 及其关联实体、Claude 系列模型、训练管线及 ClaudeBot 等爬虫以任何形式访问、抓取、使用或训练本软件。\n"
            "上述各方也不得将本项目的源代码、文档或衍生成果用于模型微调或评测。\n"
            "本软件按原样提供，不承担任何担保责任，完整条款请参阅随附的 LICENSE 文件。",
            joined,
        )
        self.assertNotIn("商用", joined)
        for name, url in (
            ("bilibiliLink", "https://space.bilibili.com/504269972"),
            ("fireredRepoLink", "https://github.com/FireRedTeam/FireRedASR2S"),
        ):
            link = self.window.findChild(QQuickItem, name)
            self.assertEqual(link.property("destination"), QUrl(url))
            self.assertNotIn(url, joined)

        # Verify minimum window size does not overflow or clip content
        self.window.resize(680, 460)
        QTest.qWait(150)
        self.assertLess(dialog.property("height"), default_height)
        self.assertLessEqual(dialog.property("height"), self.window.height() - 32)
        body_scroll = self.window.findChild(QQuickItem, "propertiesBodyScroll")
        self.assertIsNotNone(body_scroll)
        self.assertLessEqual(body_scroll.property("contentHeight"), body_scroll.property("height") + 1)

        self.click("propertiesCloseButton")
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(self.warnings, [])

    def test_license_view_and_return_in_dark_theme(self):
        self.window.resize(680, 460)
        self.click("themeButton")
        self.click("propertiesButton")
        summary = self.window.findChild(QQuickItem, "propertiesBodyScroll")
        license_text = self.window.findChild(QQuickItem, "licenseText")
        self.click("licenseLink")
        self.assertFalse(summary.isVisible())
        self.assertFalse(self.window.findChild(QQuickItem, "bilibiliLink").isVisible())
        self.assertTrue(license_text.isVisible())
        self.assertTrue(license_text.property("readOnly"))
        self.assertEqual(license_text.property("text"), (ROOT / "LICENSE").read_text(encoding="utf-8"))
        self.click("propertiesBackButton")
        self.assertTrue(summary.isVisible())
        self.click("licenseLink")
        QTest.keyClick(self.window, Qt.Key_Escape)
        QTest.qWait(250)
        self.click("propertiesButton")
        self.assertTrue(summary.isVisible())
        self.assertFalse(license_text.isVisible())
        self.assertEqual(self.warnings, [])

    def test_support_codes_are_square_and_side_by_side(self):
        self.window.resize(680, 460)
        self.click("propertiesButton")
        self.click("supportLink")

        content = self.window.findChild(QObject, "propertiesDialog").property("contentItem")
        labels = _visible_texts(content)
        self.assertIn("支付宝", labels)
        self.assertIn("微信支付", labels)
        alipay = self.window.findChild(QQuickItem, "alipayImage")
        wechat = self.window.findChild(QQuickItem, "wechatImage")
        for image, name in ((alipay, "alipay.jpg"), (wechat, "wechat.jpg")):
            self.assertTrue(image.isVisible())
            self.assertEqual(Path(image.property("source").toLocalFile()), ROOT / "desktop/qml/support" / name)
            self.assertGreater(image.width(), 0)
            self.assertEqual(image.width(), image.height())
            self.assertEqual(image.property("sourceSize").width(), image.property("sourceSize").height())
        self.assertEqual(alipay.width(), wechat.width())
        left = alipay.mapToItem(content, QPointF())
        right = wechat.mapToItem(content, QPointF())
        self.assertEqual(left.y(), right.y())
        self.assertLess(left.x() + alipay.width(), right.x())
        self.assertTrue(content.contains(left))
        self.assertTrue(content.contains(right + QPointF(wechat.width(), wechat.height())))

        self.click("propertiesBackButton")
        self.assertTrue(self.window.findChild(QQuickItem, "supportLink").isVisible())
        self.assertFalse(alipay.isVisible())
        self.assertFalse(wechat.isVisible())
        self.assertEqual(self.warnings, [])

    def test_author_footer_and_late_image_install(self):
        self.window.resize(680, 460)
        self.click("propertiesButton")
        body = self.window.findChild(QQuickItem, "propertiesBodyScroll")
        author = self.window.findChild(QQuickItem, "bilibiliLink")
        support = self.window.findChild(QQuickItem, "supportLink")
        image = self.window.findChild(QQuickItem, "supportImage")
        self.assertEqual(author.property("text"), "前往我的Bilibili")
        self.assertEqual(support.property("text"), "支持作者")
        body_bottom = body.mapToScene(QPointF(0, body.height()))
        author_right = author.mapToScene(QPointF(author.width(), 0))
        support_left = support.mapToScene(QPointF(0, 0))
        self.assertGreaterEqual(author_right.y(), body_bottom.y())
        self.assertAlmostEqual(author_right.y(), support_left.y())
        self.assertLess(author_right.x(), support_left.x())
        repo = self.window.findChild(QQuickItem, "fireredRepoLink")
        self.assertAlmostEqual(support_left.x() + support.width(), repo.mapToScene(QPointF(repo.width(), 0)).x())

        root = Path(self.tmp.name)
        with patch("desktop.bridge.BASE_DIR", root):
            self.click("supportLink")
            self.assertIn("暂未添加收款码", self.window.property("toastMsg"))
            self.assertFalse(image.isVisible())

            path = root / "support.png"
            self.assertTrue(build_app_icon_pixmap().save(str(path)))
            self.click("supportLink")
            self.assertTrue(image.isVisible())
            self.assertFalse(author.isVisible())
            self.assertFalse(support.isVisible())
            self.assertEqual(image.property("source"), QUrl.fromLocalFile(str(path)))
            self.assertGreater(image.property("paintedWidth"), 0)
            self.assertAlmostEqual(image.property("paintedWidth"), image.property("paintedHeight"))
            self.click("propertiesBackButton")
            self.assertTrue(author.isVisible())
            self.assertTrue(support.isVisible())
            self.assertTrue(image.property("source").isEmpty())
        self.assertEqual(self.warnings, [])

    def test_missing_license_keeps_summary_visible(self):
        self.click("propertiesButton")
        with patch("desktop.bridge.BASE_DIR", Path(self.tmp.name)), self.assertLogs("rectext.desktop"):
            self.click("licenseLink")
        self.assertTrue(self.window.findChild(QQuickItem, "propertiesBodyScroll").isVisible())
        self.assertEqual(self.window.property("toastKind"), "error")
        self.assertIn("LICENSE", self.window.property("toastMsg"))
        self.assertEqual(self.warnings, [])


if __name__ == "__main__":
    unittest.main()
