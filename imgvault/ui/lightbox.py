from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from imgvault.ui.widgets import fit_pixmap, make_button


@dataclass(slots=True)
class LightboxItem:
    title: str
    subtitle: str = ""
    image_path: str = ""
    note: str = ""


class LightboxDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        items: list[LightboxItem],
        index: int = 0,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Lightbox")
        self.setWindowTitle("图片预览 · 灯箱")
        self.setModal(True)
        self.resize(1000, 740)
        self.items = list(items)
        self.index = max(0, min(int(index), len(self.items) - 1)) if self.items else 0
        self._source = QPixmap()
        self._build()
        self._show_current()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title_label = QLabel("")
        self.title_label.setObjectName("LightboxTitle")
        self.title_label.setWordWrap(True)
        self.subtitle_label = QLabel("")
        self.subtitle_label.setObjectName("LightboxMeta")
        self.subtitle_label.setWordWrap(True)
        titles.addWidget(self.title_label)
        titles.addWidget(self.subtitle_label)
        header.addLayout(titles, 1)
        self.counter_label = QLabel("")
        self.counter_label.setObjectName("LightboxCounter")
        header.addWidget(self.counter_label, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        self.image_label = QLabel()
        self.image_label.setObjectName("LightboxImage")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumSize(640, 420)
        self.image_label.setSizePolicy(
            self.image_label.sizePolicy().horizontalPolicy(),
            self.image_label.sizePolicy().verticalPolicy(),
        )
        layout.addWidget(self.image_label, 1)

        self.note_label = QLabel("")
        self.note_label.setObjectName("LightboxHint")
        self.note_label.setWordWrap(True)
        layout.addWidget(self.note_label)

        controls = QHBoxLayout()
        hint = QLabel("← / → 切换 · Esc 关闭 · 关闭后保留最后查看的图片选中状态")
        hint.setObjectName("LightboxHint")
        controls.addWidget(hint, 1)
        self.prev_button = make_button("◀ 上一张", "secondary")
        self.next_button = make_button("下一张 ▶", "secondary")
        close_button = make_button("关闭", "primary")
        self.prev_button.clicked.connect(self.previous)
        self.next_button.clicked.connect(self.next)
        close_button.clicked.connect(self.accept)
        controls.addWidget(self.prev_button)
        controls.addWidget(self.next_button)
        controls.addWidget(close_button)
        layout.addLayout(controls)

    # ----------------------------------------------------------- navigation
    def _show_current(self) -> None:
        total = len(self.items)
        if not self.items:
            self.title_label.setText("没有可预览的图片")
            self.subtitle_label.setText("")
            self.counter_label.setText("0 / 0")
            self.note_label.setText("")
            self.image_label.setText("无预览")
            self.prev_button.setEnabled(False)
            self.next_button.setEnabled(False)
            return
        item = self.items[self.index]
        self.title_label.setText(item.title)
        self.subtitle_label.setText(item.subtitle)
        self.counter_label.setText(f"{self.index + 1} / {total}")
        self.note_label.setText(item.note)
        self._source = QPixmap(item.image_path) if item.image_path else QPixmap()
        if self._source.isNull():
            self.image_label.setText("无法加载预览图")
            self.image_label.setPixmap(QPixmap())
        else:
            self._rescale()
        self.prev_button.setEnabled(total > 1)
        self.next_button.setEnabled(total > 1)

    def _rescale(self) -> None:
        if self._source.isNull():
            return
        box = self.image_label.size()
        if box.width() <= 1 or box.height() <= 1:
            return
        self.image_label.setPixmap(fit_pixmap(self._source, box))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._rescale()

    def next(self) -> None:
        if len(self.items) < 2:
            return
        self.index = (self.index + 1) % len(self.items)
        self._show_current()

    def previous(self) -> None:
        if len(self.items) < 2:
            return
        self.index = (self.index - 1) % len(self.items)
        self._show_current()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Right or event.key() == Qt.Key.Key_Down:
            self.next()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Left or event.key() == Qt.Key.Key_Up:
            self.previous()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)