from __future__ import annotations

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QIODevice,
    QObject,
    QPoint,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtGui import QGuiApplication, QImage, QPixmap, QPixmapCache
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from imgvault.paths import format_bytes, normal_path

REASON_TEXT = {
    "": "",
    "duplicate": "完全重复",
    "animated": "动画或多帧",
    "not_smaller": "WebP 未更小",
    "unsupported_mode": "色彩模式不支持",
    "unsupported_bit_depth": "位深不支持",
    "unidentified": "无法识别图片",
    "open_failed": "无法打开",
    "too_many_pixels": "像素数超限",
    "invalid_dimensions": "尺寸无效",
    "orientation_failed": "方向校正失败",
    "color_convert_failed": "色彩转换失败",
    "encoder_failed": "编码失败",
    "verify_failed": "输出校验失败",
    "file_too_large": "文件过大",
    "heic_unsupported": "HEIC/HEIF 不支持",
    "worker_crashed": "处理进程异常",
    "store_failed": "写入失败",
    "unknown_result": "未知结果",
    "different_dimensions": "尺寸不同，不做差异",
    "different_alpha": "透明通道不同，不做差异",
    "candidate": "可做差异",
    "source_missing": "源文件不存在",
    "source_sha_changed": "源文件已变化",
    "asset_removed": "库内副本已移除",
    "not_processed": "未处理",
    "asset_missing": "库内资产不存在",
    "asset_file_missing": "库内文件缺失",
    "asset_sha_mismatch": "库内文件哈希不一致",
    "asset_dimensions": "库内图片尺寸不符",
    "asset_pixel_mismatch": "库内图片像素不一致",
    "asset_decode_failed": "库内文件无法解码",
    "delta_metadata_missing": "差异元数据缺失",
    "delta_base_missing": "差异底图缺失",
    "sidecar_missing": "差异描述文件缺失",
    "sidecar_unreadable": "差异描述无法读取",
    "sidecar_blob_mismatch": "差异描述与残差文件不匹配",
    "sidecar_hash_mismatch": "差异描述的目标哈希不匹配",
    "dependency_cycle": "差异依赖出现循环",
    "verify_asset_missing": "验证失败：库内资产不存在",
    "verify_asset_file_missing": "验证失败：库内文件缺失",
    "verify_asset_sha_mismatch": "验证失败：库内文件哈希不一致",
    "verify_asset_pixel_mismatch": "验证失败：库内图片像素不一致",
}

STATUS_TEXT = {
    "success": "成功",
    "alias": "重复",
    "skipped": "跳过",
    "failed": "失败",
    "pending": "待处理",
}

CLEANUP_TEXT = {
    "pending": "待清理",
    "done": "已清理",
    "error": "异常",
    "missing": "丢失",
    "kept": "保留",
}


def set_variant(widget: QWidget, name: str) -> None:
    widget.setProperty("variant", name)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def set_tone(widget: QWidget, tone: str) -> None:
    widget.setProperty("tone", tone)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def reason_text(code: str, detail: str = "") -> str:
    if code in REASON_TEXT and REASON_TEXT[code]:
        base = REASON_TEXT[code]
        if detail and code not in ("duplicate",):
            return f"{base}：{detail}"
        return base
    return detail or code or "—"


def cleanup_text(state: str) -> str:
    return CLEANUP_TEXT.get(state, state or "—")


def short_path(path: str, limit: int = 64) -> str:
    text = normal_path(path)
    if len(text) <= limit:
        return text
    head = max(10, limit // 3)
    tail = max(10, limit - head - 3)
    return f"{text[:head]}…{text[-tail:]}"


def open_in_explorer(path: str, select: bool = False) -> bool:
    target = normal_path(path)
    if not target:
        return False
    if select:
        if not os.path.exists(target):
            return False
        try:
            subprocess.Popen(["explorer", "/select,", target])
            return True
        except OSError:
            return False
    folder = target if os.path.isdir(target) else os.path.dirname(target)
    if not folder or not os.path.isdir(folder):
        return False
    try:
        subprocess.Popen(["explorer", folder])
        return True
    except OSError:
        return False


def choose_directory(parent: QWidget, current: str = "") -> str:
    start = current if current and os.path.isdir(current) else str(Path.home())
    path = QFileDialog.getExistingDirectory(parent, "选择要处理的目录", start)
    return path or ""


def make_button(text: str, variant: str = "default", parent: QWidget | None = None) -> QPushButton:
    button = QPushButton(text, parent)
    if variant != "default":
        set_variant(button, variant)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


class HelpPopover(QFrame):
    def __init__(self, parent: QWidget, title: str, body: str) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("HelpPopover")
        self.setFixedWidth(372)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("HelpPopoverTitle")
        heading.setWordWrap(True)
        content = QLabel(body)
        content.setObjectName("HelpPopoverBody")
        content.setWordWrap(True)
        content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(heading)
        layout.addWidget(content)

    def open_for(self, anchor: QWidget) -> None:
        self.adjustSize()
        screen = anchor.screen()
        area = screen.availableGeometry() if screen is not None else None
        pos = anchor.mapToGlobal(QPoint(0, anchor.height() + 6))
        x = pos.x() - self.width() + anchor.width()
        y = pos.y()
        if area is not None:
            x = max(area.left() + 8, min(x, area.right() - self.width() - 8))
            if y + self.height() > area.bottom() - 8:
                y = anchor.mapToGlobal(QPoint(0, 0)).y() - self.height() - 6
        self.move(x, y)
        self.show()
        self.raise_()


class HelpIcon(QLabel):
    def __init__(
        self,
        title: str,
        text: str,
        parent: QWidget | None = None,
        *,
        popover: bool | None = None,
    ) -> None:
        super().__init__("?", parent)
        self.setObjectName("HelpIcon")
        self.setFixedSize(16, 16)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title = title
        self._text = text
        self._popover: HelpPopover | None = None
        self._use_popover = (len(text) > 90) if popover is None else popover
        if self._use_popover:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip("点击查看详细说明")
        else:
            self.setToolTip(f"{title}\n{text}")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._use_popover and event.button() == Qt.MouseButton.LeftButton:
            if self._popover is None:
                self._popover = HelpPopover(self, self._title, self._text)
            if self._popover.isVisible():
                self._popover.hide()
            else:
                self._popover.open_for(self)
            event.accept()
            return
        super().mousePressEvent(event)


class ImageThumb(QLabel):
    clicked = Signal()

    def __init__(
        self,
        box: QSize,
        parent: QWidget | None = None,
        *,
        object_name: str = "ImageThumb",
    ) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setFixedSize(box)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._source = QPixmap()
        self.setProperty("selected", "false")

    def set_image(self, path: str | None, placeholder: str = "") -> None:
        pix = QPixmap(path) if path and os.path.isfile(path) else QPixmap()
        if pix.isNull():
            self._source = QPixmap()
            self.clear()
            self.setText(placeholder)
            return
        self._source = pix
        self.setText("")
        self._render()

    def _render(self) -> None:
        if self._source.isNull():
            return
        self.setPixmap(fit_pixmap(self._source, self.size()))

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        style = self.style()
        style.unpolish(self)
        style.polish(self)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._render()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


def helper_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("HelperText")
    label.setWordWrap(True)
    return label


def help_row(widget: QWidget, icon: HelpIcon) -> QWidget:
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    layout.addWidget(widget)
    layout.addWidget(icon)
    layout.addStretch(1)
    return container


class Card(QFrame):
    def __init__(self, parent: QWidget | None = None, *, inset: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("InsetCard" if inset else "Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(8)


class StatCard(Card):
    def __init__(
        self,
        title: str,
        value: str = "0",
        hint: str = "",
        tone: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.body.setSpacing(3)
        caption = QLabel(title)
        caption.setObjectName("CardTitle")
        self.value_label = QLabel(value)
        self.value_label.setObjectName("StatValue")
        if tone:
            set_tone(self.value_label, tone)
        self.hint_label = QLabel(hint)
        self.hint_label.setObjectName("StatHint")
        self.hint_label.setWordWrap(True)
        self.body.addWidget(caption)
        self.body.addWidget(self.value_label)
        self.body.addWidget(self.hint_label)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, value: str, hint: str | None = None, tone: str | None = None) -> None:
        self.value_label.setText(value)
        if hint is not None:
            self.hint_label.setText(hint)
        if tone is not None:
            set_tone(self.value_label, tone)


class Badge(QLabel):
    def __init__(self, text: str = "", tone: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Badge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if tone:
            set_tone(self, tone)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)


class DropZone(QFrame):
    clicked = Signal()
    directory_dropped = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(132)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title = QLabel("拖入文件夹，或点击选择目录")
        self.title.setObjectName("DropTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint = QLabel("支持盘符根目录；先扫描预览，不会直接修改文件")
        self.hint.setObjectName("DropHint")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.path_label = QLabel("尚未选择目录")
        self.path_label.setObjectName("Mono")
        self.path_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title)
        layout.addWidget(self.hint)
        layout.addWidget(self.path_label)

    def set_path(self, path: str) -> None:
        self.path_label.setText(short_path(path, 96) if path else "尚未选择目录")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and os.path.isdir(url.toLocalFile()):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            if url.isLocalFile() and os.path.isdir(url.toLocalFile()):
                self.directory_dropped.emit(url.toLocalFile())
                event.acceptProposedAction()
                return
        event.ignore()


class _ThumbSignals(QObject):
    loaded = Signal(str, bytes)


class _ThumbLoader(QRunnable):
    def __init__(self, path: str, signals: _ThumbSignals, size: int) -> None:
        super().__init__()
        self.path = path
        self.signals = signals
        self.size = size
        self.setAutoDelete(True)

    def run(self) -> None:
        image = QImage(self.path)
        if image.isNull():
            self.signals.loaded.emit(self.path, b"")
            return
        image = image.scaled(
            QSize(self.size, self.size),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            self.signals.loaded.emit(self.path, b"")
            return
        self.signals.loaded.emit(self.path, bytes(buffer.data()))


class ThumbnailCache(QObject):
    ready = Signal(str)

    def __init__(self, parent: QObject | None = None, size: int = 128) -> None:
        super().__init__(parent)
        self.size = size
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(4)
        self._pending: set[str] = set()
        self._signals = _ThumbSignals(self)
        self._signals.loaded.connect(self._on_loaded)
        QPixmapCache.setCacheLimit(64 * 1024)

    @staticmethod
    def _key(path: str, size: int) -> str:
        return f"ivthumb:{size}:{path}"

    def pixmap(self, path: str | None) -> QPixmap | None:
        if not path or not os.path.isfile(path):
            return None
        key = self._key(path, self.size)
        pix = QPixmapCache.find(key)
        if pix is not None:
            return pix
        if path not in self._pending:
            self._pending.add(path)
            self.pool.start(_ThumbLoader(path, self._signals, self.size))
        return None

    def _on_loaded(self, path: str, data: bytes) -> None:
        self._pending.discard(path)
        if not data:
            return
        pix = QPixmap()
        if pix.loadFromData(data, "PNG"):
            QPixmapCache.insert(self._key(path, self.size), pix)
            self.ready.emit(path)


def load_scaled(path: str | None, width: int, height: int) -> QPixmap | None:
    if not path or not os.path.isfile(path):
        return None
    pix = QPixmap(path)
    if pix.isNull():
        return None
    return fit_pixmap(pix, QSize(width, height))


def fit_pixmap(pix: QPixmap, box: QSize) -> QPixmap:
    if pix.isNull() or box.isEmpty():
        return pix
    if pix.width() <= box.width() and pix.height() <= box.height():
        return pix
    return pix.scaled(
        box,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def formatted_bytes(value: int) -> str:
    return format_bytes(value)


def screen_ratio(widget: QWidget) -> float:
    screen = widget.screen() or QGuiApplication.primaryScreen()
    if screen is None:
        return 1.0
    return screen.devicePixelRatio()


def top_down_texts() -> tuple[str, ...]:
    return ("成功", "跳过", "失败")


def hline() -> QFrame:
    line = QFrame()
    line.setObjectName("Divider")
    line.setFrameShape(QFrame.Shape.HLine)
    return line


def row(*widgets: QWidget, spacing: int = 8) -> QWidget:
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for widget in widgets:
        layout.addWidget(widget)
    return container


def elide_label(text: str, limit: int = 40) -> str:
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


__all__ = [
    "Badge",
    "Card",
    "DropZone",
    "HelpIcon",
    "HelpPopover",
    "ImageThumb",
    "StatCard",
    "ThumbnailCache",
    "choose_directory",
    "cleanup_text",
    "elide_label",
    "fit_pixmap",
    "formatted_bytes",
    "help_row",
    "helper_label",
    "hline",
    "load_scaled",
    "make_button",
    "open_in_explorer",
    "reason_text",
    "row",
    "screen_ratio",
    "set_tone",
    "set_variant",
    "short_path",
    "STATUS_TEXT",
]
