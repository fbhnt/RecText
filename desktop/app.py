from __future__ import annotations

import ctypes
import logging
import os
import site
import sys
import traceback
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
_log_dir = ROOT_DIR / "data"
_log_dir.mkdir(parents=True, exist_ok=True)
_log_file = _log_dir / "desktop.log"


def _fatal_popup(title: str, message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, message, title, 0x10)  # MB_ICONERROR
    except Exception:
        pass


# Under pythonw.exe (no console), sys.stdout/stderr are None, which crashes
# tqdm / transformers / torch when printing progress bars during model loading.
_stderr_is_log_file = False
if sys.stdout is None or sys.stderr is None:
    _stream = open(_log_file, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = _stream
    if sys.stderr is None:
        sys.stderr = _stream
        _stderr_is_log_file = True

# Enforce native DirectX 11 hardware-accelerated rendering (zero Chromium / WebEngine)
os.environ.setdefault("QSG_RHI_BACKEND", "d3d11")
os.environ.setdefault("QSG_RENDER_LOOP", "threaded")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia.ffmpeg=false")

# Ensure project root & bundled venv site-packages + DLL directories are registered (portable mode)
_venv_site = ROOT_DIR / ".venv" / "Lib" / "site-packages"
if _venv_site.exists():
    site.addsitedir(str(_venv_site))

for _dll_dir in (
    ROOT_DIR / "runtime",
    ROOT_DIR / "tools",
    ROOT_DIR / ".venv" / "Scripts",
    _venv_site / "PySide6",
    _venv_site / "shiboken6",
    _venv_site / "torch" / "lib",
):
    if _dll_dir.exists():
        os.environ["PATH"] = str(_dll_dir) + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(str(_dll_dir))
            except OSError:
                pass

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

_log_handlers: list[logging.Handler] = [logging.FileHandler(_log_file, encoding="utf-8")]
if not _stderr_is_log_file:
    _log_handlers.append(logging.StreamHandler(sys.stderr))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=_log_handlers,
)
logger = logging.getLogger("rectext.desktop")


APP_USER_MODEL_ID = "RecText.Desktop"


def _set_process_aumid() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception as exc:
        logger.debug("Failed to set AppUserModelID: %s", exc)


def _register_windows_notification_identity(icon_path: Path | None = None) -> None:
    if sys.platform != "win32":
        return
    try:
        import winreg

        key_path = rf"Software\Classes\AppUserModelId\{APP_USER_MODEL_ID}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "RecText")
            winreg.SetValueEx(key, "ShowInSettings", 0, winreg.REG_DWORD, 1)
            if icon_path is not None and icon_path.exists():
                winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(icon_path))
    except Exception as exc:
        logger.debug("Failed to register notification identity: %s", exc)


def _api_name(api) -> str:
    from PySide6.QtQuick import QSGRendererInterface

    mapping = {
        QSGRendererInterface.GraphicsApi.Direct3D11: "DX11",
        QSGRendererInterface.GraphicsApi.Direct3D12: "DX12",
        QSGRendererInterface.GraphicsApi.Vulkan: "Vulkan",
        QSGRendererInterface.GraphicsApi.OpenGL: "OpenGL",
        QSGRendererInterface.GraphicsApi.Metal: "Metal",
        QSGRendererInterface.GraphicsApi.Software: "Software",
    }
    return mapping.get(api, "GPU")


def main() -> int:
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    _set_process_aumid()

    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtGui import QFont, QGuiApplication, QIcon
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QSGRendererInterface, QQuickWindow
    from PySide6.QtWidgets import QApplication, QMessageBox

    from desktop.bridge import RecTextBridge, build_app_icon_pixmap
    from desktop.window_motion import present_window

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.Direct3D11)

    app = QApplication(sys.argv)
    app.setApplicationName("RecText")
    app.setApplicationDisplayName("RecText")
    app.setOrganizationName("RecText")

    icon_pm = build_app_icon_pixmap(128)
    app.setWindowIcon(QIcon(icon_pm))
    icon_path = _log_dir / "rectext.png"
    try:
        if not icon_path.exists():
            icon_pm.save(str(icon_path), "PNG")
    except Exception as exc:
        logger.debug("Failed to save app icon: %s", exc)
    _register_windows_notification_identity(icon_path)
    screen = app.primaryScreen()
    if screen is not None:
        logger.info(
            "Display scaling initialized: %.0f%% (dpr=%.2f, logical=%dx%d)",
            screen.devicePixelRatio() * 100,
            screen.devicePixelRatio(),
            screen.size().width(),
            screen.size().height(),
        )

    # Crisp native DirectWrite Chinese font
    font = QFont("Microsoft YaHei UI", 10)
    font.setHintingPreference(QFont.HintingPreference.PreferDefaultHinting)
    app.setFont(font)

    bridge = RecTextBridge()
    engine = QQmlApplicationEngine()
    qml_warnings: list[str] = []
    engine.warnings.connect(lambda ws: qml_warnings.extend(w.toString() for w in ws))
    engine.rootContext().setContextProperty("bridge", bridge)

    qml_dir = Path(__file__).resolve().parent / "qml"
    engine.addImportPath(str(qml_dir))
    startup_qml = qml_dir / "Startup.qml"
    main_qml = qml_dir / "Main.qml"

    def _show_load_error(path: Path) -> None:
        details = "\n".join(qml_warnings[:10])
        logger.error("Failed to load UI from %s\n%s", path, details)
        QMessageBox.critical(
            None,
            "RecText 启动失败",
            f"界面加载失败：{path}\n\n{details}\n\n详情见日志：{_log_file}",
        )

    show_splash = bridge.startupPending
    first_qml = startup_qml if show_splash else main_qml
    engine.setInitialProperties({"visible": False})
    engine.load(QUrl.fromLocalFile(str(first_qml)))
    if not engine.rootObjects():
        _show_load_error(first_qml)
        return 1

    first_win = engine.rootObjects()[0]
    startup_win = first_win if show_splash else None
    app.aboutToQuit.connect(bridge.shutdown)

    def _open_main(main_win: QQuickWindow | None) -> None:
        if not isinstance(main_win, QQuickWindow):
            _show_load_error(main_qml)
            app.quit()
            return

        def _on_sg_init() -> None:
            ri = main_win.rendererInterface()
            if ri:
                name = _api_name(ri.graphicsApi())
                logger.info("Active Qt Quick RHI Graphics API: %s", name)
                bridge.set_renderer_name(name)

        main_win.sceneGraphInitialized.connect(_on_sg_init, Qt.QueuedConnection)
        present_window(main_win, bridge, previous=startup_win)

    if startup_win:
        startup_win.mainReady.connect(_open_main, Qt.QueuedConnection)
        # QML plugin initialization can briefly occupy the GUI thread during fade-in.
        fade_in = present_window(startup_win, bridge)
        fade_in.finished.connect(lambda: startup_win.prepareMain(QUrl.fromLocalFile(str(main_qml))))
    else:
        _open_main(first_win)
    bridge.start_services()

    code = app.exec()
    bridge.shutdown()
    for h in logging.getLogger().handlers:
        try:
            h.flush()
        except Exception:
            pass
    os._exit(code)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        tb = traceback.format_exc()
        logger.error("Fatal startup error:\n%s", tb)
        _fatal_popup(
            "RecText 启动错误",
            f"软件启动时遇到错误：\n\n{tb[-900:]}\n\n完整日志已保存到：\n{_log_file}",
        )
        raise SystemExit(1)
