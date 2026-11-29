from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from imgvault.core.models import CleanupPlan, SourceRow
from imgvault.core.policy import exclusion_preview
from imgvault.paths import format_bytes
from imgvault.ui.widgets import helper_label, make_button, set_tone


def _norm(value: str) -> str:
    text = value.strip().strip('"')
    if not text:
        return ""
    try:
        return os.path.normcase(os.path.abspath(text))
    except OSError:
        return ""


class _DialogBase(QDialog):
    def __init__(self, parent: QWidget | None, title: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(560)
        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(24, 22, 24, 20)
        self.root_layout.setSpacing(14)

    def add_header(self, title: str, subtitle: str = "") -> None:
        heading = QLabel(title)
        heading.setObjectName("SectionTitle")
        heading.setWordWrap(True)
        self.root_layout.addWidget(heading)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("Muted")
            sub.setWordWrap(True)
            self.root_layout.addWidget(sub)

    def add_buttons(self, cancel_text: str, confirm_text: str, danger: bool = False) -> QPushButton:
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = make_button(cancel_text, "secondary")
        cancel.clicked.connect(self.reject)
        confirm = make_button(confirm_text, "danger" if danger else "primary")
        confirm.setAutoDefault(False)
        confirm.setDefault(False)
        confirm.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(confirm)
        self.root_layout.addLayout(row)
        return confirm

    def add_scroll_text(self, text: str, height: int = 150) -> None:
        frame = QFrame()
        frame.setObjectName("InsetCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumHeight(height)
        scroll.setWidget(label)
        layout.addWidget(scroll)
        self.root_layout.addWidget(frame)


class DriveRootDialog(_DialogBase):
    def __init__(
        self,
        parent: QWidget | None,
        root: str,
        preview: object | None,
    ) -> None:
        super().__init__(parent, "确认处理盘符根目录")
        self.root = root
        self.add_header(
            "即将处理整个磁盘根目录",
            "ImgVault 会跳过系统目录、隐藏库目录与链接目录。压缩阶段只读取源文件，"
            "任何删除都会在最终清理前再次确认。",
        )

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        counts: list[tuple[str, str]] = []
        if preview is not None and hasattr(preview, "items"):
            counts.append(("可处理图片", f"{len(preview.items):,} 张"))
            counts.append(("总大小", format_bytes(preview.total_bytes)))
            counts.append(("忽略的非图片", f"{preview.ignored_files:,} 个"))
            counts.append(("已跳过目录", f"{len(preview.excluded_dirs):,} 个"))
        else:
            counts.append(("扫描预览", "尚未预扫描"))
        for index, (label, value) in enumerate(counts):
            caption = QLabel(label)
            caption.setObjectName("CardTitle")
            value_label = QLabel(value)
            value_label.setObjectName("StatValue")
            value_label.setStyleSheet("font-size: 17px;")
            grid.addWidget(caption, index, 0)
            grid.addWidget(value_label, index, 1)
        grid.setColumnStretch(1, 1)
        wrapper = QFrame()
        wrapper.setObjectName("Card")
        wrapper.setLayout(grid)
        grid.setContentsMargins(16, 12, 16, 12)
        self.root_layout.addWidget(wrapper)

        excluded = "、".join(exclusion_preview())
        self.add_scroll_text(
            f"固定排除目录：\n{excluded}\n\n"
            "另外会跳过重解析点（junction / symlink）、compressed、failed 与 .imgvault。\n"
            "处理不会永久删除任何源文件；成功项只会进入系统回收站。",
            height=128,
        )

        note = QLabel(f"请输入完整路径以确认：<b>{root}</b>")
        note.setObjectName("Muted")
        note.setTextFormat(Qt.TextFormat.RichText)
        note.setWordWrap(True)
        self.root_layout.addWidget(note)
        self.confirm_input = QLineEdit()
        self.confirm_input.setPlaceholderText(root)
        self.root_layout.addWidget(self.confirm_input)
        self.root_layout.addWidget(
            helper_label("例：" + root + "（需完整输入，可包含盘符与目录层级）")
        )

        self.confirm_button = self.add_buttons("取消", "确认处理整个盘符", danger=True)
        self.confirm_button.setEnabled(False)
        self.confirm_input.textChanged.connect(self._validate)

    def _validate(self, text: str) -> None:
        self.confirm_button.setEnabled(bool(text.strip()) and _norm(text) == _norm(self.root))


class TypedConfirmDialog(_DialogBase):
    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        heading: str,
        body: str,
        phrase: str,
        confirm_text: str,
    ) -> None:
        super().__init__(parent, title)
        self.phrase = phrase
        self.add_header(heading, body)
        note = QLabel(f"请输入 <b>{phrase}</b> 继续：")
        note.setTextFormat(Qt.TextFormat.RichText)
        note.setObjectName("Muted")
        self.root_layout.addWidget(note)
        self.input = QLineEdit()
        self.input.setPlaceholderText(phrase)
        self.root_layout.addWidget(self.input)
        self.root_layout.addWidget(
            helper_label(f"例：{phrase}（必须完全一致，区分大小写）")
        )
        self.confirm_button = self.add_buttons("取消", confirm_text, danger=True)
        self.confirm_button.setEnabled(False)
        self.input.textChanged.connect(
            lambda text: self.confirm_button.setEnabled(text.strip() == self.phrase)
        )


class CleanupDialog(_DialogBase):
    def __init__(
        self,
        parent: QWidget | None,
        plan: CleanupPlan,
        samples_trash: list[SourceRow],
        samples_move: list[SourceRow],
        drive_root: bool = False,
    ) -> None:
        super().__init__(parent, "确认清理源文件")
        self.add_header(
            "最终确认：清理本次已处理的源文件",
            "成功与重复项进入系统回收站；失败原件移动到 failed 目录；其余文件保持不动。"
            "执行前会逐项复核源文件哈希与库内资产。回收站失败时源文件会保留，"
            "绝不会降级为永久删除。",
        )

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(4)
        rows = (
            ("进入回收站", plan.trash_count, plan.bytes_trash, "#2fb98a"),
            ("移入 failed", plan.move_count, plan.bytes_move, "#c49a45"),
            ("保持不动", plan.keep_count, 0, "#8c9aa8"),
        )
        for index, (label, count, size, color) in enumerate(rows):
            caption = QLabel(label)
            caption.setObjectName("CardTitle")
            value = QLabel(f"{count:,}")
            value.setObjectName("StatValue")
            value.setStyleSheet(f"font-size: 22px; color: {color};")
            detail = QLabel(format_bytes(size) if size else "")
            detail.setObjectName("StatHint")
            grid.addWidget(caption, 0, index)
            grid.addWidget(value, 1, index)
            grid.addWidget(detail, 2, index)
        card = QFrame()
        card.setObjectName("Card")
        card.setLayout(grid)
        grid.setContentsMargins(16, 12, 16, 12)
        self.root_layout.addWidget(card)

        sample_lines: list[str] = []
        for source in samples_trash[:4]:
            sample_lines.append(f"回收站  {source.rel_path}")
        for source in samples_move[:4]:
            sample_lines.append(f"failed  {source.rel_path}")
        if plan.problem_count:
            sample_lines.append("")
            sample_lines.append(f"发现 {plan.problem_count} 个问题，相关源文件将保留：")
            sample_lines.extend(plan.problems[:6])
        if sample_lines:
            self.add_scroll_text("\n".join(sample_lines), height=130)

        if drive_root:
            warning = QLabel(
                "当前根目录是盘符根目录。确认后还会再要求输入一次盘符路径。"
            )
            warning.setWordWrap(True)
            warning.setObjectName("Muted")
            self.root_layout.addWidget(warning)

        self.checkbox = QCheckBox("我已核对将回收与移动的文件范围")
        self.root_layout.addWidget(self.checkbox)
        self.confirm_input = QLineEdit()
        self.confirm_input.setPlaceholderText("输入“清理”")
        self.root_layout.addWidget(self.confirm_input)
        self.root_layout.addWidget(
            helper_label("例：清理（同时勾选上方核对项后才可执行）")
        )
        self.confirm_button = self.add_buttons("取消", "执行清理", danger=True)
        self.confirm_button.setEnabled(False)
        self.checkbox.toggled.connect(self._validate)
        self.confirm_input.textChanged.connect(self._validate)

    def _validate(self, *args) -> None:
        self.confirm_button.setEnabled(
            self.checkbox.isChecked() and self.confirm_input.text().strip() == "清理"
        )


class ConfirmDialog(_DialogBase):
    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        heading: str,
        body: str,
        confirm_text: str = "确认",
        danger: bool = False,
        phrase: str | None = None,
        checkbox_text: str | None = None,
    ) -> None:
        super().__init__(parent, title)
        self.phrase = phrase
        self.add_header(heading, body)
        self.checkbox: QCheckBox | None = None
        if checkbox_text:
            self.checkbox = QCheckBox(checkbox_text)
            self.root_layout.addWidget(self.checkbox)
        self.input: QLineEdit | None = None
        if phrase:
            note = QLabel(f"请输入 <b>{phrase}</b> 继续：")
            note.setTextFormat(Qt.TextFormat.RichText)
            note.setObjectName("Muted")
            self.root_layout.addWidget(note)
            self.input = QLineEdit()
            self.input.setPlaceholderText(phrase)
            self.root_layout.addWidget(self.input)
            self.root_layout.addWidget(
                helper_label(f"例：{phrase}（必须完全一致，区分大小写）")
            )
        self.confirm_button = self.add_buttons("取消", confirm_text, danger=danger)
        self.confirm_button.setEnabled(phrase is None and checkbox_text is None)
        if self.checkbox is not None:
            self.checkbox.toggled.connect(self._validate)
        if self.input is not None:
            self.input.textChanged.connect(self._validate)

    def _validate(self, *args) -> None:
        ok = True
        if self.checkbox is not None and not self.checkbox.isChecked():
            ok = False
        if self.phrase is not None:
            ok = ok and bool(self.input and self.input.text().strip() == self.phrase)
        self.confirm_button.setEnabled(ok)


class IntegrityDialog(_DialogBase):
    def __init__(self, parent: QWidget | None, report: object) -> None:
        super().__init__(parent, "完整性检查结果")
        self.report = report
        errors = int(getattr(report, "error_count", 0))
        warnings = int(getattr(report, "warning_count", 0))
        cancelled = bool(getattr(report, "cancelled", False))
        self.add_header(
            "库完整性检查结果",
            f"错误 {errors} · 警告 {warnings}"
            + (" · 检查已取消，结果不完整" if cancelled else ""),
        )
        meta = QLabel(
            f"根目录：{getattr(report, 'root', '')}\n"
            f"运行 {getattr(report, 'run_count', 0)} · "
            f"源文件 {getattr(report, 'source_count', 0)} · "
            f"资产 {getattr(report, 'asset_count', 0)} · "
            f"耗时 {getattr(report, 'duration_seconds', 0):.2f} 秒"
        )
        meta.setObjectName("Muted")
        meta.setWordWrap(True)
        meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.root_layout.addWidget(meta)

        self.text = QPlainTextEdit()
        self.text.setObjectName("LogView")
        self.text.setReadOnly(True)
        self.text.setPlainText(
            report.render_text() if hasattr(report, "render_text") else str(report)
        )
        self.text.setMinimumHeight(360)
        self.root_layout.addWidget(self.text, 1)

        row = QHBoxLayout()
        copy = make_button("复制报告", "secondary")
        copy.clicked.connect(self._copy)
        close = make_button("关闭", "primary")
        close.clicked.connect(self.accept)
        row.addStretch(1)
        row.addWidget(copy)
        row.addWidget(close)
        self.root_layout.addLayout(row)

    def _copy(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.text.toPlainText())
