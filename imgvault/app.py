from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from imgvault import APP_NAME, APP_TITLE, APP_VERSION, ORG_NAME
from imgvault.logging_setup import configure_logging


def _app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#38d6a4"))
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
    painter.setPen(QColor("#04140e"))
    font = QFont("Segoe UI", 24, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "IV")
    painter.end()
    return QIcon(pixmap)


def run_app(argv: list[str]) -> int:
    settings = QSettings(ORG_NAME, APP_NAME)
    level_name = str(settings.value("log_level", "INFO")).upper()
    configure_logging(getattr(logging, level_name, logging.INFO))
    logging.getLogger("imgvault").info("%s %s 启动", APP_NAME, APP_VERSION)

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseHighDpiPixmaps, True)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_TITLE)
    app.setOrganizationName(ORG_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    app.setWindowIcon(_app_icon())

    from imgvault.ui.theme import apply_theme, ui_font
    from imgvault.ui.main_window import MainWindow

    app.setFont(ui_font())
    theme_key = str(settings.value("theme", "dark"))
    apply_theme(app, theme_key)

    window = MainWindow(settings)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run_app(sys.argv))
