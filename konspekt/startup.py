"""Точка входа Windows: показываем заставку до загрузки модулей обработки сканов."""
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path


def main():
    if (os.getenv("KONSPEKT_SMOKE") or os.getenv("KONSPEKT_UPDATE_SELFTEST")
            or "--finish-update" in sys.argv or "--new" in sys.argv):
        from konspekt.gui import main as run_gui
        return run_gui()

    from PySide6.QtCore import QEventLoop, QSettings, QTimer
    from PySide6.QtWidgets import QApplication
    from konspekt.progress import InkSplash

    app = QApplication.instance() or QApplication(sys.argv)
    splash = InkSplash()
    screen = app.primaryScreen().availableGeometry()
    splash.move(screen.center() - splash.rect().center())
    splash.show()
    configured = os.environ.get("KONSPEKT_PROFILES") or QSettings("Konspekt", "Konspekt").value("profiles_dir", "")

    def preload():
        service = import_module("konspekt.service")
        service.list_profiles(Path(configured) if configured else service.default_profiles_dir())

    with ThreadPoolExecutor(max_workers=1) as pool:
        loaded = pool.submit(preload)
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if loaded.done() else None)
        timer.start(16)
        loop.exec()
        timer.stop()
        loaded.result()
    from konspekt.gui import main as run_gui
    return run_gui(splash=splash)
