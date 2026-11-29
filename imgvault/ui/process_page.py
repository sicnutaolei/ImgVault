from __future__ import annotations

import os
import time

from PySide6.QtCore import QElapsedTimer, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from imgvault.config import PipelineConfig
from imgvault.core.models import PipelineResult, ScanSummary
from imgvault.paths import compressed_root, format_bytes, is_drive_root
from imgvault.ui.widgets import (
    Card,
    DropZone,
    HelpIcon,
    StatCard,
    choose_directory,
    helper_label,
    make_button,
    short_path,
)

PHASE_TEXT = {
    "scan": "扫描目录",
    "compress": "压缩图片",
    "aliases": "合并完全重复",
    "groups": "检测相似图片",
    "delta": "构建差异存储",
    "cleanup": "清理源文件",
    "thumb_backfill": "补齐缩略图",
    "integrity": "完整性检查",
    "backup": "备份数据库",
    "restore": "恢复数据库",
    "ready": "处理完成",
    "cancelled": "已取消",
}


def _format_duration(seconds: float) -> str:
    if seconds < 0 or seconds != seconds:
        return "—"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} 秒"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} 分 {sec:02d} 秒"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} 时 {minutes:02d} 分"


class ProcessPage(QWidget):
    root_changed = Signal(str)
    scan_requested = Signal(str)
    start_requested = Signal()
    resume_requested = Signal()
    cancel_requested = Signal()
    cleanup_requested = Signal()
    open_output_requested = Signal()

    def __init__(self, settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._root = ""
        self._last_scan: ScanSummary | None = None
        self._scan_root = ""
        self._busy = False
        self._phase_started = time.monotonic()
        self._run_started = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 2, 8, 16)
        layout.setSpacing(14)

        self.drop = DropZone()
        self.drop.clicked.connect(self._browse)
        self.drop.directory_dropped.connect(self._set_root_from_drop)
        layout.addWidget(self.drop)

        root_row = QHBoxLayout()
        root_row.setSpacing(8)
        self.root_edit = QLineEdit()
        self.root_edit.setPlaceholderText("目录路径，例如 E:\\图片 或 E:\\")
        self.root_edit.editingFinished.connect(self._root_edited)
        browse = make_button("选择目录", "secondary")
        browse.clicked.connect(self._browse)
        self.scan_button = make_button("预扫描", "secondary")
        self.scan_button.clicked.connect(self._request_scan)
        self.scan_button.setToolTip("只读扫描，统计图片数量、大小与排除项，不修改任何文件")
        root_row.addWidget(self.root_edit, 1)
        root_row.addWidget(browse)
        root_row.addWidget(self.scan_button)
        layout.addLayout(root_row)

        root_hint = QHBoxLayout()
        root_hint.setSpacing(6)
        root_helper = helper_label(
            "例：E:\\图片 或 E:\\（盘符根目录）；输出写入 compressed/ 与 failed/"
        )
        root_hint.addWidget(root_helper, 1)
        root_hint.addWidget(
            HelpIcon(
                "处理目录",
                "选择或拖入一个目录，支持盘符根目录（如 E:\\）。ImgVault 会在该目录下创建 "
                "compressed/ 与 failed/，并按源目录结构镜像输出。压缩阶段只读取源文件；"
                "最终清理会再次逐项校验并需要你确认。盘符根目录必须先预扫描并输入路径确认。",
                popover=True,
            )
        )
        layout.addLayout(root_hint)

        self.scan_info = QLabel("选择目录后可先预扫描，再开始处理。")
        self.scan_info.setObjectName("Faint")
        self.scan_info.setWordWrap(True)
        layout.addWidget(self.scan_info)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.card_total = StatCard("候选图片", "—", "等待扫描或处理")
        self.card_success = StatCard("压缩成功", "—", "严格更小且通过校验", "accent")
        self.card_issues = StatCard("失败 / 跳过", "—", "原因可在对应页面查看")
        self.card_saved = StatCard("库内节省", "—", "与源文件总大小比较", "accent")
        for card in (self.card_total, self.card_success, self.card_issues, self.card_saved):
            stats.addWidget(card)
        layout.addLayout(stats)

        split = QHBoxLayout()
        split.setSpacing(14)
        split.addWidget(self._build_options(), 0)
        split.addWidget(self._build_progress(), 1)
        layout.addLayout(split, 1)

    def _build_options(self) -> QWidget:
        card = Card()
        card.setFixedWidth(334)
        body = card.body
        body.setSpacing(10)
        title = QLabel("处理选项")
        title.setObjectName("SectionTitle")
        body.addWidget(title)

        quality_row = QHBoxLayout()
        quality_row.setSpacing(6)
        quality_label = QLabel("WebP 质量")
        quality_label.setObjectName("Muted")
        quality_row.addWidget(quality_label)
        quality_row.addWidget(
            HelpIcon(
                "WebP 质量",
                "0–100 的有损压缩质量，默认 95。越高越接近原图，但文件也更大。"
                "只有输出严格小于源文件才会判定成功，否则源文件保持不动。",
            )
        )
        self.quality_value = QLabel("95")
        self.quality_value.setObjectName("Badge")
        self.quality_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        quality_row.addStretch(1)
        quality_row.addWidget(self.quality_value)
        body.addLayout(quality_row)
        self.quality_slider = QSlider(Qt.Orientation.Horizontal)
        self.quality_slider.setRange(40, 100)
        self.quality_slider.setValue(self._int_setting("quality", 95))
        self.quality_slider.valueChanged.connect(
            lambda value: self.quality_value.setText(str(value))
        )
        body.addWidget(self.quality_slider)
        body.addWidget(helper_label("例：95（接近原图）；85（体积更小）"))

        method_row = QHBoxLayout()
        method_row.setSpacing(6)
        method_label = QLabel("编码强度")
        method_label.setObjectName("Muted")
        method_row.addWidget(method_label)
        method_row.addWidget(
            HelpIcon(
                "编码强度",
                "Pillow 的 WebP method 参数，范围 0–6。0 编码最快，6 最慢但通常体积更小。"
                "默认 4 是速度与压缩率的平衡点。",
            )
        )
        self.method_combo = QComboBox()
        for level in range(0, 7):
            self.method_combo.addItem(f"{level} · {'最快' if level == 0 else '最佳' if level >= 6 else '平衡'}", level)
        self.method_combo.setCurrentIndex(max(0, min(6, self._int_setting("method", 4))))
        method_row.addStretch(1)
        method_row.addWidget(self.method_combo)
        body.addLayout(method_row)
        body.addWidget(helper_label("例：4（平衡，默认）；6（更小但更慢）"))

        threshold_row = QHBoxLayout()
        threshold_row.setSpacing(6)
        threshold_label = QLabel("相似阈值")
        threshold_label.setObjectName("Muted")
        threshold_row.addWidget(threshold_label)
        threshold_row.addWidget(
            HelpIcon(
                "相似阈值",
                "pHash / dHash 的汉明距离阈值，范围 0–24，默认 8。数值越大判定越宽松，"
                "更容易把相近图片归入同一组。相似标记只用于审阅与差异存储，"
                "不会触发任何删除。",
                popover=True,
            )
        )
        self.threshold_value = QLabel(str(self._int_setting("similarity", 8)))
        self.threshold_value.setObjectName("Badge")
        threshold_row.addStretch(1)
        threshold_row.addWidget(self.threshold_value)
        body.addLayout(threshold_row)
        self.threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.threshold_slider.setRange(0, 24)
        self.threshold_slider.setValue(self._int_setting("similarity", 8))
        self.threshold_slider.valueChanged.connect(
            lambda value: self.threshold_value.setText(str(value))
        )
        body.addWidget(self.threshold_slider)
        body.addWidget(helper_label("例：8（默认）；0 仅合并哈希完全一致的图片"))

        delta_row = QHBoxLayout()
        delta_row.setSpacing(6)
        self.delta_check = QCheckBox("自动构建相似图差异存储")
        self.delta_check.setChecked(self._bool_setting("delta_enabled", True))
        delta_row.addWidget(self.delta_check)
        delta_row.addWidget(
            HelpIcon(
                "差异存储",
                "对同尺寸且高度相似的图片，只保留一张完整底图和其余图片的像素残差。"
                "残差与底图一起可精确还原原像素，且可随时“展开”为完整 WebP。"
                "仅当残差容器明显小于目标 WebP 时才会启用。",
                popover=True,
            )
        )
        delta_row.addStretch(1)
        body.addLayout(delta_row)
        body.addWidget(
            helper_label("仅同尺寸、同透明通道且确有节省时启用；可随时展开还原")
        )

        workers_row = QHBoxLayout()
        workers_row.setSpacing(6)
        workers_label = QLabel("压缩并发")
        workers_label.setObjectName("Muted")
        workers_row.addWidget(workers_label)
        workers_row.addWidget(
            HelpIcon(
                "压缩并发",
                "同时压缩图片的进程数，范围 1–16。默认取 CPU 核数与 4 的较小值。"
                "机械硬盘或低内存环境建议保持较低值；并发过高可能增加内存占用。",
            )
        )
        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(1, 16)
        self.workers_spin.setValue(self._int_setting("workers", min(4, os.cpu_count() or 1)))
        workers_row.addStretch(1)
        workers_row.addWidget(self.workers_spin)
        body.addLayout(workers_row)
        body.addWidget(helper_label(f"例：4（默认）；本机 CPU 逻辑核心数 {os.cpu_count() or 1}"))

        body.addStretch(1)
        self.cleanup_button = make_button("清理源文件", "danger")
        self.cleanup_button.setVisible(False)
        self.cleanup_button.clicked.connect(self.cleanup_requested.emit)
        body.addWidget(self.cleanup_button)

        start_row = QHBoxLayout()
        self.start_button = make_button("开始处理", "primary")
        self.start_button.setMinimumHeight(38)
        self.start_button.clicked.connect(self.start_requested.emit)
        self.cancel_button = make_button("取消", "secondary")
        self.cancel_button.setEnabled(False)
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self.cancel_requested.emit)
        start_row.addWidget(self.start_button, 1)
        start_row.addWidget(self.cancel_button)
        body.addLayout(start_row)
        self.start_button.setEnabled(False)

        self.resume_button = make_button("继续上次处理", "secondary")
        self.resume_button.setVisible(False)
        self.resume_button.clicked.connect(self.resume_requested.emit)
        body.addWidget(self.resume_button)

        safety = QLabel("压缩阶段不改动源文件。最终清理前会再次核对每一项资产。")
        safety.setObjectName("Faint")
        safety.setWordWrap(True)
        body.addWidget(safety)
        return card

    def _build_progress(self) -> QWidget:
        card = Card()
        body = card.body
        top = QHBoxLayout()
        self.phase_label = QLabel("等待开始")
        self.phase_label.setObjectName("SectionTitle")
        self.progress_percent = QLabel("0%")
        self.progress_percent.setObjectName("Badge")
        top.addWidget(self.phase_label)
        top.addStretch(1)
        top.addWidget(self.progress_percent)
        body.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        body.addWidget(self.progress)

        self.progress_meta = QLabel("选择目录后开始处理；可随时取消。")
        self.progress_meta.setObjectName("Faint")
        self.progress_meta.setWordWrap(True)
        body.addWidget(self.progress_meta)

        log_row = QHBoxLayout()
        log_title = QLabel("运行日志")
        log_title.setObjectName("CardTitle")
        open_output = make_button("打开输出目录", "ghost")
        open_output.clicked.connect(self.open_output_requested.emit)
        log_row.addWidget(log_title)
        log_row.addStretch(1)
        log_row.addWidget(open_output)
        body.addLayout(log_row)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("LogView")
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("运行日志会显示在这里")
        self.log_view.setMinimumHeight(300)
        body.addWidget(self.log_view, 1)
        return card

    # ------------------------------------------------------------- helpers
    def _int_setting(self, key: str, default: int) -> int:
        try:
            return int(self.settings.value(key, default))
        except (TypeError, ValueError):
            return default

    def _bool_setting(self, key: str, default: bool) -> bool:
        value = self.settings.value(key, default)
        if isinstance(value, bool):
            return value
        return str(value).lower() in ("1", "true", "yes", "on")

    def config(self) -> PipelineConfig:
        ratio = self._float_setting("delta_ratio", 0.90)
        min_saving = self._int_setting("delta_min_saving", 4096)
        return PipelineConfig(
            quality=self.quality_slider.value(),
            method=int(self.method_combo.currentData() or 4),
            similarity_threshold=self.threshold_slider.value(),
            delta_enabled=self.delta_check.isChecked(),
            generate_thumbnails=self._bool_setting("thumbnails_enabled", True),
            delta_ratio=ratio,
            delta_min_saving=min_saving,
            workers=self.workers_spin.value(),
        ).clipped()

    def _float_setting(self, key: str, default: float) -> float:
        try:
            return float(self.settings.value(key, default))
        except (TypeError, ValueError):
            return default

    @property
    def root(self) -> str:
        return self._root

    def set_root(self, root: str, *, notify: bool = False) -> None:
        root = os.path.abspath(root) if root else ""
        if root == self._root:
            if notify and root:
                self.root_changed.emit(root)
            return
        self._root = root
        self.root_edit.setText(root)
        self.drop.set_path(root)
        self._last_scan = None
        self._scan_root = ""
        self.scan_info.setText(
            "盘符根目录：开始前必须先预扫描。"
            if root and is_drive_root(root)
            else "选择目录后可先预扫描，再开始处理。"
        )
        self.cleanup_button.setVisible(False)
        self.resume_button.setVisible(False)
        self.start_button.setEnabled(bool(root) and not self._busy)
        if notify and root:
            self.root_changed.emit(root)

    def reload_settings(self) -> None:
        self.quality_slider.setValue(self._int_setting("quality", 95))
        self.method_combo.setCurrentIndex(
            max(0, min(6, self._int_setting("method", 4)))
        )
        self.threshold_slider.setValue(self._int_setting("similarity", 8))
        self.delta_check.setChecked(self._bool_setting("delta_enabled", True))
        self.workers_spin.setValue(
            self._int_setting("workers", min(4, os.cpu_count() or 1))
        )

    def _set_root_from_drop(self, path: str) -> None:
        self.set_root(path, notify=True)

    def choose_root(self) -> str:
        path = choose_directory(self, self._root)
        if path:
            self.set_root(path, notify=True)
        return path

    def _browse(self) -> None:
        self.choose_root()

    def _root_edited(self) -> None:
        raw = self.root_edit.text().strip().strip('"')
        if not raw:
            return
        if not os.path.isdir(raw):
            self.scan_info.setText("目录不存在或不可访问，请重新选择。")
            return
        self.set_root(raw, notify=True)

    def _request_scan(self) -> None:
        raw = self.root_edit.text().strip().strip('"')
        if not raw or not os.path.isdir(raw):
            self.scan_info.setText("请先选择一个存在的目录。")
            return
        if os.path.abspath(raw) != self._root:
            self.set_root(raw, notify=True)
        self.scan_requested.emit(self._root)

    # -------------------------------------------------------------- events
    def set_scan_summary(self, summary: ScanSummary) -> None:
        self._last_scan = summary
        self._scan_root = os.path.abspath(summary.root)
        text = (
            f"扫描摘要：{len(summary.items):,} 张图片 · {format_bytes(summary.total_bytes)}"
            f" · 跳过 {len(summary.excluded_dirs):,} 个目录"
            f" · 忽略 {summary.ignored_files:,} 个非图片"
        )
        if summary.errors:
            text += f" · {len(summary.errors):,} 个访问错误"
        if summary.drive_root:
            text += " · 盘符根目录"
        self.scan_info.setText(text)
        tips = []
        if summary.excluded_dirs:
            tips.append("已跳过目录：\n" + "\n".join(summary.excluded_dirs[:20]))
        if summary.errors:
            tips.append("访问错误：\n" + "\n".join(f"{p}: {e}" for p, e in summary.errors[:10]))
        self.scan_info.setToolTip("\n\n".join(tips))
        self.card_total.set_value(
            f"{len(summary.items):,}", f"源文件共 {format_bytes(summary.total_bytes)}"
        )

    def has_scan_for(self, root: str) -> bool:
        return bool(
            self._last_scan is not None
            and self._scan_root
            and os.path.normcase(self._scan_root) == os.path.normcase(os.path.abspath(root))
        )

    def last_scan(self) -> ScanSummary | None:
        return self._last_scan

    def reset_run_view(self) -> None:
        self._timer.stop()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress_percent.setText("0%")
        self.phase_label.setText("等待开始")
        self.progress_meta.setText("选择目录后开始处理；可随时取消。")
        self.card_total.set_value("—", "等待扫描或处理")
        self.card_success.set_value("—", "严格更小且通过校验")
        self.card_issues.set_value("—", "原因可在对应页面查看")
        self.card_saved.set_value("—", "与源文件总大小比较")
        self.cleanup_button.setVisible(False)
        self.resume_button.setVisible(False)
        self.log_view.clear()
        self.start_button.setEnabled(bool(self._root) and not self._busy)

    def set_busy(self, busy: bool, *, cancellable: bool = False) -> None:
        self._busy = busy
        self.start_button.setEnabled(not busy and bool(self._root))
        self.resume_button.setEnabled(not busy)
        self.scan_button.setEnabled(not busy and bool(self._root))
        self.root_edit.setEnabled(not busy)
        self.drop.setEnabled(not busy)
        self.quality_slider.setEnabled(not busy)
        self.method_combo.setEnabled(not busy)
        self.threshold_slider.setEnabled(not busy)
        self.delta_check.setEnabled(not busy)
        self.workers_spin.setEnabled(not busy)
        self.cancel_button.setVisible(busy and cancellable)
        self.cancel_button.setEnabled(busy and cancellable)
        if busy:
            self._run_started = time.monotonic()
            self._phase_started = time.monotonic()
            self._timer.start()
        else:
            self._timer.stop()

    def set_cancelling(self) -> None:
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("正在取消…")

    def reset_cancel_text(self) -> None:
        self.cancel_button.setText("取消")

    def start_run_ui(self) -> None:
        self.resume_button.setVisible(False)
        self.progress.setRange(0, 0)
        self.progress_percent.setText("…")
        self.phase_label.setText("准备中")
        self.progress_meta.setText("正在启动处理任务…")
        self.log_view.clear()
        self.reset_cancel_text()

    def update_progress(self, phase: str, done: int, total: int, message: str) -> None:
        if phase != getattr(self, "_phase", None):
            self._phase = phase
            self._phase_started = time.monotonic()
        self.phase_label.setText(PHASE_TEXT.get(phase, phase))
        if total > 0:
            value = max(0, min(100, int(done * 100 / total)))
            self.progress.setRange(0, 100)
            self.progress.setValue(value)
            self.progress_percent.setText(f"{value}%")
            elapsed = time.monotonic() - self._phase_started
            eta = (elapsed / done) * (total - done) if done > 0 else 0
            meta = f"{done:,} / {total:,} · 阶段已用 {_format_duration(elapsed)}"
            if 0 < done < total:
                meta += f" · 预计剩余 {_format_duration(eta)}"
        else:
            self.progress.setRange(0, 0)
            self.progress_percent.setText("…")
            meta = message or "正在处理…"
        if message:
            meta = f"{meta}\n{short_path(message, 88)}"
        self.progress_meta.setText(meta)

    def _tick(self) -> None:
        elapsed = time.monotonic() - self._run_started
        self.progress_meta.setToolTip(f"本次任务已用 {_format_duration(elapsed)}")

    def append_log(self, message: str) -> None:
        if not message:
            return
        stamp = time.strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"{stamp}  {message}")
        if self.log_view.blockCount() > 4000:
            self.log_view.setPlainText(
                "\n".join(self.log_view.toPlainText().splitlines()[-2500:])
            )
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def append_separator(self, text: str) -> None:
        self.log_view.appendPlainText("")
        self.log_view.appendPlainText(f"— {text} —")

    def apply_result(self, result: PipelineResult) -> None:
        self._timer.stop()
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.progress_percent.setText("100%")
        phase = "cancelled" if result.cancelled else "ready"
        self.phase_label.setText(PHASE_TEXT.get(phase, phase))
        stats = result.stats or {}
        total = int(stats.get("total") or 0)
        stored = int(stats.get("stored_bytes") or 0)
        source = int(stats.get("source_bytes") or 0)
        saved = int(stats.get("saved_bytes") or 0)
        self.card_total.set_value(f"{total:,}", f"源文件共 {format_bytes(source)}")
        self.card_success.set_value(
            f"{int(stats.get('success') or 0):,}",
            f"另有 {int(stats.get('aliases') or 0):,} 张完全重复",
        )
        issues = int(stats.get("failed") or 0) + int(stats.get("skipped") or 0)
        self.card_issues.set_value(
            f"{issues:,}",
            f"失败 {int(stats.get('failed') or 0):,} · 跳过 {int(stats.get('skipped') or 0):,}",
            "warning" if issues else "muted",
        )
        self.card_saved.set_value(
            format_bytes(saved),
            f"库内 {format_bytes(stored)} · 差异条目 {int(stats.get('delta_count') or 0):,}",
        )
        duration = _format_duration(result.elapsed_seconds)
        if result.cancelled:
            self.progress_meta.setText(f"处理已取消，已用 {duration}。已完成的部分会保留。")
        else:
            self.progress_meta.setText(
                f"处理完成，用时 {duration}。"
                f"相似分组 {result.groups} 个，差异存储 {result.delta_assets} 张，"
                f"额外节省 {format_bytes(result.delta_saved)}。"
            )
        self.append_separator("处理结束")
        self.append_log(
            f"成功 {result.success} · 重复 {result.aliases} · 失败 {result.failed}"
            f" · 跳过 {result.skipped} · 用时 {duration}"
        )
        for error in result.errors[:30]:
            self.append_log(f"错误：{error}")
        self.reset_cancel_text()

    def apply_stats(self, stats: dict, cleanup_pending: int = 0) -> None:
        total = int(stats.get("total") or 0)
        if total:
            source = int(stats.get("source_bytes") or 0)
            issues = int(stats.get("failed") or 0) + int(stats.get("skipped") or 0)
            self.card_total.set_value(f"{total:,}", f"源文件共 {format_bytes(source)}")
            self.card_success.set_value(
                f"{int(stats.get('success') or 0):,}",
                f"另有 {int(stats.get('aliases') or 0):,} 张完全重复",
            )
            self.card_issues.set_value(
                f"{issues:,}",
                f"失败 {int(stats.get('failed') or 0):,}"
                f" · 跳过 {int(stats.get('skipped') or 0):,}",
                "warning" if issues else "muted",
            )
            self.card_saved.set_value(
                format_bytes(int(stats.get("saved_bytes") or 0)),
                f"差异条目 {int(stats.get('delta_count') or 0):,}",
            )
            if cleanup_pending:
                self.phase_label.setText("等待最终清理")
                self.progress_meta.setText(
                    f"上次运行有 {cleanup_pending:,} 个源文件等待清理确认。"
                )
        self.set_cleanup_available(cleanup_pending)

    def set_cleanup_available(self, count: int) -> None:
        self.cleanup_button.setVisible(count > 0)
        self.cleanup_button.setText(f"清理源文件（{count:,}）")

    def set_resume_available(self, plan) -> None:
        if plan is None or not getattr(plan, "ok", False):
            self.resume_button.setVisible(False)
            return
        self.resume_button.setText(
            f"继续上次处理（{int(getattr(plan, 'pending_count', 0)):,} 张未完成）"
        )
        self.resume_button.setToolTip(
            f"运行 #{getattr(plan, 'run_id', 0)} · "
            f"已完成 {int(getattr(plan, 'completed_count', 0)):,} 张；"
            "续跑会先验证已完成资产，只处理未完成项"
        )
        self.resume_button.setVisible(not self._busy)
        self.resume_button.setEnabled(not self._busy)

    def set_cleanup_running(self, running: bool) -> None:
        if running:
            self.cleanup_button.setEnabled(False)
            self.cleanup_button.setText("正在清理…")
        else:
            self.cleanup_button.setEnabled(True)

    def output_dir(self) -> str:
        return str(compressed_root(self._root)) if self._root else ""
