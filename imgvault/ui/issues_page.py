from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from imgvault.core.models import SourceRow
from imgvault.ui.models import IssueFilterProxy, IssueTableModel
from imgvault.ui.widgets import (
    Card,
    HelpIcon,
    StatCard,
    helper_label,
    make_button,
    open_in_explorer,
    reason_text,
)


class IssuesPage(QWidget):
    def __init__(self, main, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.main = main
        self.rows: list[SourceRow] = []
        self._build()
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self._apply_filters)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        self.mode_combo.currentIndexChanged.connect(self._apply_filters)
        self.reason_combo.currentIndexChanged.connect(self._apply_filters)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.card_failed = StatCard("失败", "—", "无法压缩或读取", "danger")
        self.card_skipped = StatCard("跳过", "—", "源文件保持不动")
        self.card_pending = StatCard("等待清理", "—", "失败原件将移入 failed", "warning")
        for card in (self.card_failed, self.card_skipped, self.card_pending):
            stats.addWidget(card)
        layout.addLayout(stats)

        toolbar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索路径、原因或详情，例如 broken.png 或 heic")
        self.search.setClearButtonEnabled(True)
        search_help = HelpIcon(
            "搜索问题",
            "按文件路径、原因或详情文本过滤当前失败/跳过列表。搜索不区分大小写，"
            "输入后约 180 毫秒自动生效。它与“状态”和“原因”筛选同时作用。",
        )
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("全部问题", "all")
        self.mode_combo.addItem("仅失败", "failed")
        self.mode_combo.addItem("仅跳过", "skipped")
        self.reason_combo = QComboBox()
        self.reason_combo.addItem("全部原因", "")
        self.reason_combo.setMinimumWidth(170)
        self.count_label = QLabel("0 条")
        self.count_label.setObjectName("Faint")
        refresh = make_button("刷新", "secondary")
        refresh.clicked.connect(self.main.refresh_views)
        toolbar.addWidget(self.search, 1)
        toolbar.addWidget(search_help)
        toolbar.addWidget(self.mode_combo)
        toolbar.addWidget(self.reason_combo)
        toolbar.addWidget(self.count_label)
        toolbar.addWidget(refresh)
        layout.addLayout(toolbar)
        layout.addWidget(
            helper_label("例：搜索 “heic” 只看 HEIC 失败项；原因下拉显示各原因的条目数")
        )

        self.model = IssueTableModel(self)
        self.proxy = IssueFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 70)
        self.table.setColumnWidth(2, 170)
        self.table.setColumnWidth(3, 330)
        self.table.setColumnWidth(4, 90)
        self.table.doubleClicked.connect(lambda _: self._locate())

        empty = QFrame()
        empty.setObjectName("Card")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title = QLabel("没有失败或跳过项")
        self.empty_title.setObjectName("EmptyTitle")
        self.empty_hint = QLabel("本次运行中未发现需要关注的问题。")
        self.empty_hint.setObjectName("EmptyHint")
        empty_layout.addWidget(self.empty_title, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_hint, 0, Qt.AlignmentFlag.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(empty)
        layout.addWidget(self.stack, 1)

        actions = QHBoxLayout()
        hint = QLabel("跳过与失败的源文件不会在未确认的情况下被删除。")
        hint.setObjectName("Faint")
        self.locate_button = make_button("定位选中文件", "secondary")
        self.copy_button = make_button("复制路径", "ghost")
        self.locate_button.clicked.connect(self._locate)
        self.copy_button.clicked.connect(self._copy_path)
        actions.addWidget(hint, 1)
        actions.addWidget(self.copy_button)
        actions.addWidget(self.locate_button)
        layout.addLayout(actions)

    def set_data(self, rows: list[SourceRow], stats: dict) -> None:
        issues = [row for row in rows if row.status in ("failed", "skipped")]
        self.rows = issues
        self.model.set_rows(issues)
        self._reason_items(issues)
        self._apply_filters()
        failed = [row for row in issues if row.status == "failed"]
        skipped = [row for row in issues if row.status == "skipped"]
        pending = [row for row in failed if row.cleanup_state == "pending"]
        self.card_failed.set_value(f"{len(failed):,}", "无法压缩或读取")
        self.card_skipped.set_value(f"{len(skipped):,}", "动画、不更小或模式不支持")
        self.card_pending.set_value(
            f"{len(pending):,}",
            "清理确认后移入 failed" if pending else "无待处理失败原件",
            "warning" if pending else "muted",
        )

    def _reason_items(self, rows: list[SourceRow]) -> None:
        current = str(self.reason_combo.currentData() or "")
        codes = sorted({row.reason_code for row in rows if row.reason_code})
        self.reason_combo.blockSignals(True)
        self.reason_combo.clear()
        self.reason_combo.addItem("全部原因", "")
        for code in codes:
            count = sum(1 for row in rows if row.reason_code == code)
            self.reason_combo.addItem(f"{reason_text(code)}（{count}）", code)
        index = self.reason_combo.findData(current)
        self.reason_combo.setCurrentIndex(index if index >= 0 else 0)
        self.reason_combo.blockSignals(False)

    def _apply_filters(self) -> None:
        self.proxy.set_mode(str(self.mode_combo.currentData()))
        self.proxy.set_reason(str(self.reason_combo.currentData() or ""))
        self.proxy.set_search(self.search.text())
        count = self.proxy.rowCount()
        self.count_label.setText(f"{count:,} 条")
        if count == 0 and self.rows:
            self.empty_title.setText("没有符合条件的问题")
            self.empty_hint.setText("尝试更换筛选条件或清空搜索。")
            self.stack.setCurrentIndex(1)
        elif not self.rows:
            self.empty_title.setText("没有失败或跳过项")
            self.empty_hint.setText("本次运行中未发现需要关注的问题。")
            self.stack.setCurrentIndex(1)
        else:
            self.stack.setCurrentIndex(0)

    def _selected_source(self) -> SourceRow | None:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return None
        source_index = self.proxy.mapToSource(indexes[0])
        return self.model.source_at(source_index.row())

    def _locate(self) -> None:
        source = self._selected_source()
        if source is None:
            QMessageBox.information(self, "未选择文件", "请先在表格中选择一条记录。")
            return
        if not open_in_explorer(source.abs_path, select=True):
            QMessageBox.warning(self, "无法定位", "源文件已不存在或资源管理器不可用。")

    def _copy_path(self) -> None:
        source = self._selected_source()
        if source is None:
            QMessageBox.information(self, "未选择文件", "请先在表格中选择一条记录。")
            return
        QApplication.clipboard().setText(source.abs_path)
        self.count_label.setText("路径已复制")
        QTimer.singleShot(1800, self._apply_filters)
