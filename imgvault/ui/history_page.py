from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from imgvault.core.models import RunSummary
from imgvault.paths import format_bytes
from imgvault.ui.widgets import (
    Badge,
    Card,
    StatCard,
    helper_label,
    make_button,
    set_tone,
    short_path,
)

RUN_STATUS_TEXT = {
    "running": "进行中",
    "awaiting_cleanup": "待清理",
    "completed": "已完成",
    "cancelled": "已取消",
    "error": "错误",
}

PHASE_TEXT = {
    "created": "已创建",
    "compressing": "压缩中",
    "aliases": "合并重复",
    "groups": "相似分组",
    "cleanup": "清理中",
    "ready": "就绪",
    "cancelled": "已取消",
    "interrupted": "已中断",
    "error": "错误",
}


def _fmt_time(ms: int | None) -> str:
    if not ms:
        return "—"
    try:
        return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "—"


def _fmt_duration(start: int, end: int | None) -> str:
    if not end or end <= start:
        return "—"
    seconds = int((end - start) / 1000)
    if seconds < 60:
        return f"{seconds} 秒"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} 分 {sec:02d} 秒"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} 时 {minutes:02d} 分"


class HistoryPage(QWidget):
    HEADERS = ("运行", "开始时间", "用时", "状态", "图片", "结果", "压缩节省", "差异节省")

    def __init__(self, main, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.main = main
        self.runs: list[RunSummary] = []
        self.root = ""
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.card_runs = StatCard("运行次数", "—", "当前目录")
        self.card_saved = StatCard("累计节省", "—", "源文件与库内占用", "accent")
        self.card_delta = StatCard("差异节省", "—", "相对完整 WebP", "accent")
        for card in (self.card_runs, self.card_saved, self.card_delta):
            stats.addWidget(card)
        layout.addLayout(stats)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.summary = QLabel("当前目录还没有运行记录。")
        self.summary.setObjectName("Muted")
        self.summary.setWordWrap(True)
        refresh = make_button("刷新", "secondary")
        refresh.clicked.connect(self.main.refresh_views)
        bar.addWidget(self.summary, 1)
        bar.addWidget(refresh)
        layout.addLayout(bar)
        layout.addWidget(
            helper_label("历史为只读记录；清理与资产操作以当前图片库、处理页的运行状态为准")
        )

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_table())
        splitter.addWidget(self._build_detail())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        layout.addWidget(splitter, 1)

    def _build_table(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.horizontalHeader().setHighlightSections(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        self.table.setColumnWidth(0, 84)
        self.table.setColumnWidth(1, 150)
        self.table.setColumnWidth(2, 90)
        self.table.setColumnWidth(3, 86)
        self.table.setColumnWidth(4, 64)
        self.table.setColumnWidth(5, 220)
        self.table.setColumnWidth(6, 100)
        self.table.setColumnWidth(7, 100)
        self.table.itemSelectionChanged.connect(self._selection_changed)

        empty = QFrame()
        empty.setObjectName("Card")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title = QLabel("还没有运行记录")
        self.empty_title.setObjectName("EmptyTitle")
        self.empty_hint = QLabel("完成一次处理后，运行历史会显示在这里。")
        self.empty_hint.setObjectName("EmptyHint")
        empty_layout.addWidget(self.empty_title, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_hint, 0, Qt.AlignmentFlag.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(empty)
        layout.addWidget(self.stack)
        return container

    def _build_detail(self) -> QWidget:
        card = Card(inset=True)
        card.setMinimumWidth(320)
        card.setMaximumWidth(380)
        title_row = QHBoxLayout()
        self.detail_title = QLabel("运行详情")
        self.detail_title.setObjectName("SectionTitle")
        self.detail_badge = Badge("—")
        title_row.addWidget(self.detail_title)
        title_row.addStretch(1)
        title_row.addWidget(self.detail_badge)
        card.body.addLayout(title_row)

        self.detail_meta = QLabel("选择一条运行记录查看详情。")
        self.detail_meta.setObjectName("Muted")
        self.detail_meta.setWordWrap(True)
        self.detail_meta.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.body.addWidget(self.detail_meta)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.detail_fields: dict[str, QLabel] = {}
        for row, label in enumerate(("开始", "结束", "用时", "阶段", "待清理", "根目录")):
            caption = QLabel(label)
            caption.setObjectName("CardTitle")
            value = QLabel("—")
            value.setObjectName("Muted")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(caption, row, 0)
            grid.addWidget(value, row, 1)
            self.detail_fields[label] = value
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)

        self.config_label = QLabel("—")
        self.config_label.setObjectName("Faint")
        self.config_label.setWordWrap(True)
        card.body.addWidget(self.config_label)

        self.stats_label = QLabel("—")
        self.stats_label.setObjectName("Muted")
        self.stats_label.setWordWrap(True)
        card.body.addWidget(self.stats_label)
        card.body.addStretch(1)
        return card

    # --------------------------------------------------------------- data
    def set_data(self, runs: list[RunSummary], root: str) -> None:
        self.runs = list(runs)
        self.root = root
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for index, run in enumerate(self.runs):
            self.table.insertRow(index)
            self._fill_row(index, run)
        self.table.blockSignals(False)

        total_saved = sum(int(run.stats.get("saved_bytes") or 0) for run in self.runs)
        total_delta = sum(
            int(run.stats.get("delta_saved_bytes") or 0) for run in self.runs
        )
        if self.runs:
            self.card_runs.set_value(f"{len(self.runs):,}", short_path(root, 52))
            self.card_saved.set_value(format_bytes(total_saved), "所有运行合计")
            self.card_delta.set_value(format_bytes(total_delta), "差异存储贡献")
            self.summary.setText(
                f"当前目录：{short_path(root, 86)} · {len(self.runs):,} 次运行"
                f"（按时间倒序，最多显示最近 200 次）"
            )
            self.stack.setCurrentIndex(0)
            self.table.selectRow(0)
            if not self.table.selectionModel().selectedRows():
                self._show_detail(self.runs[0])
        else:
            self.card_runs.set_value("—", "尚无运行记录")
            self.card_saved.set_value("—")
            self.card_delta.set_value("—")
            self.summary.setText("当前目录还没有运行记录。")
            self.stack.setCurrentIndex(1)
            self._clear_detail()

    def _fill_row(self, row: int, run: RunSummary) -> None:
        stats = run.stats
        status = RUN_STATUS_TEXT.get(run.status, run.status or "—")
        result_text = (
            f"成功 {int(stats.get('success') or 0):,} · "
            f"重复 {int(stats.get('aliases') or 0):,} · "
            f"失败 {int(stats.get('failed') or 0):,} · "
            f"跳过 {int(stats.get('skipped') or 0):,}"
        )
        values = (
            f"#{run.id}",
            _fmt_time(run.started_at),
            _fmt_duration(run.started_at, run.ended_at),
            status,
            f"{int(stats.get('total') or 0):,}",
            result_text,
            format_bytes(int(stats.get("webp_saved_bytes") or 0)),
            format_bytes(int(stats.get("delta_saved_bytes") or 0)),
        )
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, run.id)
            self.table.setItem(row, column, item)

    def _selection_changed(self) -> None:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return
        row = indexes[0].row()
        if 0 <= row < len(self.runs):
            self._show_detail(self.runs[row])

    def _show_detail(self, run: RunSummary) -> None:
        stats = run.stats
        status = RUN_STATUS_TEXT.get(run.status, run.status or "—")
        self.detail_title.setText(f"运行 #{run.id}")
        self.detail_badge.setText(status)
        tone = {
            "awaiting_cleanup": "warning",
            "cancelled": "warning",
            "error": "danger",
            "completed": "accent",
            "running": "accent",
        }.get(run.status, "")
        set_tone(self.detail_badge, tone)
        self.detail_meta.setText(
            f"配置快照 · 创建于 {_fmt_time(run.started_at)}"
        )
        self.detail_fields["开始"].setText(_fmt_time(run.started_at))
        self.detail_fields["结束"].setText(_fmt_time(run.ended_at))
        self.detail_fields["用时"].setText(
            _fmt_duration(run.started_at, run.ended_at)
        )
        phase = PHASE_TEXT.get(run.phase, run.phase or "—")
        self.detail_fields["阶段"].setText(f"{status} · {phase}")
        self.detail_fields["待清理"].setText(
            f"{run.pending_cleanup:,} 个源文件"
            if run.pending_cleanup
            else "无"
        )
        self.detail_fields["根目录"].setText(short_path(run.root, 58))
        self.detail_fields["根目录"].setToolTip(run.root)

        config = run.config or {}
        if config:
            delta_enabled = bool(config.get("delta_enabled", True))
            ratio = float(config.get("delta_ratio", 0.90)) * 100
            min_saving = int(config.get("delta_min_saving", 4096))
            quality = int(config.get("quality", 95))
            method = int(config.get("method", 4))
            similarity = int(config.get("similarity_threshold", 8))
            workers = int(config.get("workers", 4))
            thumbnails = bool(config.get("generate_thumbnails", True))
            self.config_label.setText(
                f"WebP 质量 {quality} · 编码强度 {method} · 相似阈值 {similarity}\n"
                f"差异存储 {'开启' if delta_enabled else '关闭'}"
                f"（门槛 {ratio:.0f}% · 最小 {format_bytes(min_saving)}） · "
                f"并发 {workers} · 缩略图 {'开启' if thumbnails else '关闭'}"
            )
        else:
            self.config_label.setText("该运行没有可用的参数快照。")

        self.stats_label.setText(
            f"源文件：{int(stats.get('total') or 0):,} 张 / "
            f"{format_bytes(int(stats.get('source_bytes') or 0))}\n"
            f"成功 {int(stats.get('success') or 0):,} · "
            f"重复 {int(stats.get('aliases') or 0):,} · "
            f"失败 {int(stats.get('failed') or 0):,} · "
            f"跳过 {int(stats.get('skipped') or 0):,}\n"
            f"目标 WebP {format_bytes(int(stats.get('target_bytes') or 0))} · "
            f"库内占用 {format_bytes(int(stats.get('stored_bytes') or 0))}\n"
            f"压缩节省 {format_bytes(int(stats.get('webp_saved_bytes') or 0))} · "
            f"差异节省 {format_bytes(int(stats.get('delta_saved_bytes') or 0))} · "
            f"总节省 {format_bytes(int(stats.get('saved_bytes') or 0))}"
        )

    def _clear_detail(self) -> None:
        self.detail_title.setText("运行详情")
        self.detail_badge.setText("—")
        set_tone(self.detail_badge, "")
        self.detail_meta.setText("选择一条运行记录查看详情。")
        for label in self.detail_fields.values():
            label.setText("—")
        self.config_label.setText("—")
        self.stats_label.setText("—")