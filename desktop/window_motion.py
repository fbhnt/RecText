"""Present the startup and main windows only after their first rendered frame."""

import ctypes
import logging

from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickWindow

logger = logging.getLogger("rectext.desktop")


def _cloak(window: QQuickWindow, hidden: bool) -> None:
    if QGuiApplication.platformName() != "windows":
        return
    # DWMWA_CLOAK also hides the native border while Direct3D creates its swap chain.
    value = ctypes.c_int(hidden)
    hr = ctypes.windll.dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(int(window.winId())), 13, ctypes.byref(value), ctypes.sizeof(value)
    )
    if hr:
        logger.debug("DWM cloak unavailable: %s", hr)


def present_window(
    window: QQuickWindow, bridge, previous: QQuickWindow | None = None,
) -> QParallelAnimationGroup:
    screen = previous.screen() if previous else window.screen()
    window.setScreen(screen)
    bounds = screen.availableGeometry()
    window.setPosition(bounds.x() + (bounds.width() - window.width()) // 2,
                       bounds.y() + (bounds.height() - window.height()) // 2)
    window.setOpacity(0)
    _cloak(window, True)
    bridge.register_window_chrome(window, dark=False)

    motion = QParallelAnimationGroup(window)
    fade_in = QPropertyAnimation(window, b"opacity")
    fade_in.setEndValue(1.0)
    fade_in.setDuration(280 if previous else 180)
    fade_in.setEasingCurve(QEasingCurve.OutCubic)
    motion.addAnimation(fade_in)
    if previous:
        fade_out = QPropertyAnimation(previous, b"opacity")
        fade_out.setEndValue(0.0)
        fade_out.setDuration(210)
        fade_out.setEasingCurve(QEasingCurve.InQuad)
        motion.addAnimation(fade_out)
        motion.finished.connect(previous.close)
    motion.finished.connect(motion.deleteLater)

    # Some graphics drivers suppress frame notifications for hidden surfaces.
    fallback = QTimer(window)
    fallback.setSingleShot(True)
    presented = False

    def reveal():
        nonlocal presented
        if presented:
            return
        presented = True
        window.frameSwapped.disconnect(reveal)
        fallback.stop()
        fallback.deleteLater()
        _cloak(window, False)
        motion.start()

    window.frameSwapped.connect(reveal, Qt.QueuedConnection)
    fallback.timeout.connect(reveal)
    fallback.start(1200)
    window.show()
    return motion
