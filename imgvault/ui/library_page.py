from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, QTimer, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from imgvault.core.models import AssetRow, SourceRow
from imgvault.paths import compressed_root, format_bytes
from imgvault.ui.dialogs import ConfirmDialog
from imgvault.ui.models import SourceFilterProxy, SourceTableModel
from imgvault.ui.widgets import (
    Badge,
    Card,
    HelpIcon,
    StatCard,
    ThumbnailCache,
    cleanup_text,
    helper_label,
    load_scaled,
    make_button,
    open_in_explorer,
    reason_text,
    set_tone,
    short_path,
    STATUS_TEXT,
)


class LibraryPage(QWidget):
    def __init__(self, main, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.main = main
        self.thumbs = ThumbnailCache(self, size=256)
        self.rows: list[SourceRow] = []
        self.current_source: SourceRow | None = None
        self.current_asset: AssetRow | None = None
        self._build()
        self.thumbs.ready.connect(self._thumb_ready)
        main.controller.task_finished.connect(self._on_task_finished)
        main.controller.task_failed.connect(self._on_task_failed)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.card_total = StatCard("图片总数", "—", "当前运行")
        self.card_full = StatCard("完整 WebP", "—", "可直接打开", "accent")
        self.card_delta = StatCard("差异条目", "—", "需要底图还原")
        self.card_saved = StatCard("节省空间", "—", "源文件与库内占用", "accent")
        for card in (self.card_total, self.card_full, self.card_delta, self.card_saved):
            stats.addWidget(card)
        layout.addLayout(stats)

        toolbar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索文件名、路径或原因，例如 vacation 或 png")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(340)
        self.mode_combo = QComboBox()
        for label, value in (
            ("全部图片", "all"),
            ("成功（全部）", "success"),
            ("完整 WebP", "full"),
            ("差异存储", "delta"),
            ("完全重复", "alias"),
            ("跳过", "skipped"),
            ("失败", "failed"),
        ):
            self.mode_combo.addItem(label, value)
        self.count_label = QLabel("0 条")
        self.count_label.setObjectName("Faint")
        refresh = make_button("刷新", "secondary")
        refresh.clicked.connect(self.main.refresh_views)
        toolbar.addWidget(self.search, 1)
        toolbar.addWidget(
            HelpIcon(
                "筛选图片",
                "搜索文件名、路径、原因与库内路径，不区分大小写；与右侧存储形态筛选同时生效。"
                "结果只影响显示，不会修改库内资产。",
            )
        )
        toolbar.addWidget(self.mode_combo)
        toolbar.addWidget(self.count_label)
        toolbar.addWidget(refresh)
        layout.addLayout(toolbar)
        layout.addWidget(
            helper_label("例：选择“差异存储”只看需要底图还原的条目；搜索 “broken” 定位失败文件")
        )

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_table())
        splitter.addWidget(self._build_detail())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        layout.addWidget(splitter, 1)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self._apply_filters)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        self.mode_combo.currentIndexChanged.connect(self._apply_filters)

    def _build_table(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        self.model = SourceTableModel(self.thumbs, self)
        self.proxy = SourceFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.table.setShowGrid(False)
        self.table.setIconSize(QSize(52, 42))
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(58)
        self.table.horizontalHeader().setHighlightSections(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(52)
        self.table.setColumnWidth(0, 300)
        for column, width in ((1, 66), (2, 88), (3, 88), (4, 88), (5, 100), (6, 78)):
            self.table.setColumnWidth(column, width)
        self.table.setColumnWidth(7, 230)
        header.setToolTip("拖动列标题之间的分隔线可调整列宽，双击分隔线自动适应内容。")
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)

        empty = QFrame()
        empty.setObjectName("Card")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.setSpacing(6)
        empty_title = QLabel("还没有图片")
        empty_title.setObjectName("EmptyTitle")
        empty_hint = QLabel("完成一次处理后，压缩结果会出现在这里。")
        empty_hint.setObjectName("EmptyHint")
        empty_layout.addWidget(empty_title, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_hint, 0, Qt.AlignmentFlag.AlignCenter)
        self.empty_title = empty_title
        self.empty_hint = empty_hint
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(empty)
        layout.addWidget(self.stack)
        return container

    def _build_detail(self) -> QWidget:
        card = Card()
        card.setMinimumWidth(292)
        card.setMaximumWidth(340)
        body = card.body
        title_row = QHBoxLayout()
        title = QLabel("图片详情")
        title.setObjectName("SectionTitle")
        self.detail_badge = Badge("—")
        title_row.addWidget(title)
        title_row.addStretch(1)
        title_row.addWidget(self.detail_badge)
        body.addLayout(title_row)

        self.detail_thumb = QLabel("选择一张图片")
        self.detail_thumb.setMinimumHeight(150)
        self.detail_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_thumb.setObjectName("Muted")
        self.detail_thumb.setStyleSheet(
            "background: rgba(127, 139, 151, 0.08); border-radius: 10px;"
        )
        body.addWidget(self.detail_thumb)

        self.detail_path = QLabel("—")
        self.detail_path.setObjectName("Muted")
        self.detail_path.setWordWrap(True)
        self.detail_path.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        body.addWidget(self.detail_path)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(7)
        self.detail_fields: dict[str, QLabel] = {}
        for row, label in enumerate(
            ("源大小", "库内大小", "节省", "尺寸", "清理状态", "SHA-256")
        ):
            caption = QLabel(label)
            caption.setObjectName("CardTitle")
            value = QLabel("—")
            value.setObjectName("Faint" if label == "SHA-256" else "Muted")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(caption, row, 0)
            grid.addWidget(value, row, 1)
            self.detail_fields[label] = value
        grid.setColumnStretch(1, 1)
        body.addLayout(grid)

        self.detail_note = QLabel("")
        self.detail_note.setObjectName("Faint")
        self.detail_note.setWordWrap(True)
        body.addWidget(self.detail_note)
        body.addStretch(1)

        self.export_button = make_button("导出 WebP", "secondary")
        self.verify_button = make_button("验证", "secondary")
        self.materialize_button = make_button("展开为完整 WebP", "secondary")
        self.remove_button = make_button("移除库内副本", "danger")
        locate = make_button("定位源文件", "ghost")
        self.export_button.clicked.connect(self._export)
        self.verify_button.clicked.connect(self._verify)
        self.materialize_button.clicked.connect(self._materialize)
        self.remove_button.clicked.connect(self._remove)
        locate.clicked.connect(self._locate)
        body.addWidget(self.export_button)
        row1 = QHBoxLayout()
        row1.addWidget(self.verify_button)
        row1.addWidget(locate)
        body.addLayout(row1)
        body.addWidget(self.materialize_button)
        body.addWidget(self.remove_button)
        self._set_actions_enabled(False)
        return card

    def _set_actions_enabled(self, enabled: bool) -> None:
        for button in (
            self.export_button,
            self.verify_button,
            self.materialize_button,
            self.remove_button,
        ):
            button.setEnabled(enabled)
        self.materialize_button.setVisible(False)
        self.remove_button.setVisible(False)

    def set_data(self, rows: list[SourceRow], stats: dict) -> None:
        self.rows = rows
        self.model.set_rows(rows)
        self._apply_filters()
        total = int(stats.get("total") or 0)
        if total:
            self.card_total.set_value(f"{total:,}", "当前运行的全部源图片")
            self.card_full.set_value(
                f"{int(stats.get('full_count') or 0):,}",
                f"{format_bytes(int(stats.get('full_bytes') or 0))} 可直接访问",
            )
            self.card_delta.set_value(
                f"{int(stats.get('delta_count') or 0):,}",
                f"{format_bytes(int(stats.get('delta_bytes') or 0))} 残差与描述",
            )
            self.card_saved.set_value(
                format_bytes(int(stats.get("saved_bytes") or 0)),
                f"库内共 {format_bytes(int(stats.get('stored_bytes') or 0))}",
            )
        else:
            self.card_total.set_value("—", "尚无运行记录")
            self.card_full.set_value("—")
            self.card_delta.set_value("—")
            self.card_saved.set_value("—")
        if self.current_source is not None:
            match = next((row for row in rows if row.id == self.current_source.id), None)
            if match is None:
                self._clear_detail()
            else:
                self.current_source = match
                self._load_detail(match)

    def _apply_filters(self) -> None:
        self.proxy.set_mode(str(self.mode_combo.currentData()))
        self.proxy.set_search(self.search.text())
        count = self.proxy.rowCount()
        self.count_label.setText(f"{count:,} 条")
        if count == 0:
            if self.rows:
                self.empty_title.setText("没有符合条件的图片")
                self.empty_hint.setText("尝试更换筛选或清空搜索关键词。")
            else:
                self.empty_title.setText("还没有图片")
                self.empty_hint.setText("完成一次处理后，压缩结果会出现在这里。")
            self.stack.setCurrentIndex(1)
        else:
            self.stack.setCurrentIndex(0)

    def _selection_changed(self, *args) -> None:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            self._clear_detail()
            return
        source_index = self.proxy.mapToSource(indexes[0])
        source = self.model.source_at(source_index.row())
        if source is None:
            return
        self.current_source = source
        self._load_detail(source)

    def _asset_for(self, source: SourceRow) -> AssetRow | None:
        if source.asset_id is None:
            return None
        return self.main.read_asset(source.asset_id)

    def _load_detail(self, source: SourceRow) -> None:
        asset = self._asset_for(source)
        self.current_asset = asset
        self.detail_path.setText(short_path(source.abs_path, 120))
        self.detail_path.setToolTip(source.abs_path)
        status = STATUS_TEXT.get(source.status, source.status)
        badge_tone = {
            "success": "accent",
            "alias": "",
            "skipped": "warning",
            "failed": "danger",
        }.get(source.status, "")
        self.detail_badge.setText(status)
        set_tone(self.detail_badge, badge_tone)
        stored = source.asset_size if source.status == "success" else 0
        if source.status == "alias":
            stored_text = "共享底图"
            saved_text = format_bytes(source.size)
        elif source.status == "success":
            stored_text = format_bytes(stored)
            saved_text = format_bytes(max(0, source.size - stored))
        else:
            stored_text = "—"
            saved_text = "—"
        self.detail_fields["源大小"].setText(format_bytes(source.size))
        self.detail_fields["库内大小"].setText(stored_text)
        self.detail_fields["节省"].setText(saved_text)
        if asset:
            self.detail_fields["尺寸"].setText(
                f"{asset.width} × {asset.height}"
                + (" · RGBA" if asset.has_alpha else " · RGB")
            )
        else:
            self.detail_fields["尺寸"].setText("—")
        self.detail_fields["清理状态"].setText(cleanup_text(source.cleanup_state))
        sha = source.sha256 or (asset.file_sha256 if asset else "")
        self.detail_fields["SHA-256"].setText(
            f"{sha[:16]}…{sha[-8:]}" if sha else "—"
        )
        note = reason_text(source.reason_code, source.reason_detail)
        if asset and asset.kind == "delta":
            note = f"差异存储：由 {asset.base_asset_id} 号底图与残差还原"
        self.detail_note.setText(note or ("可直接打开" if asset else "库内资产已移除"))
        thumb_path = source.thumb_path
        if not thumb_path or not os.path.isfile(thumb_path):
            thumb_path = ""
        if (
            not thumb_path
            and asset is not None
            and asset.kind == "full"
            and self.main.root
        ):
            candidate = compressed_root(self.main.root) / asset.rel_path
            if candidate.is_file():
                thumb_path = str(candidate)
        pix = load_scaled(thumb_path, 280, 160)
        if pix is None:
            self.detail_thumb.setPixmap(self.empty_pixmap())
            self.detail_thumb.setText(
                "缩略图未生成" if not thumb_path else "无缩略图"
            )
        else:
            self.detail_thumb.setPixmap(pix)

        has_asset = asset is not None
        self.export_button.setEnabled(has_asset)
        self.verify_button.setEnabled(has_asset)
        self.materialize_button.setVisible(bool(asset and asset.kind == "delta"))
        self.materialize_button.setEnabled(bool(asset and asset.kind == "delta"))
        self.remove_button.setVisible(has_asset)
        self.remove_button.setEnabled(has_asset)

    def empty_pixmap(self):
        from PySide6.QtGui import QPixmap

        pix = QPixmap(280, 150)
        pix.fill(Qt.GlobalColor.transparent)
        return pix

    def _thumb_ready(self, path: str) -> None:
        self.table.viewport().update()
        if self.current_source and self.current_source.thumb_path == path:
            pix = load_scaled(path, 280, 160)
            if pix is not None:
                self.detail_thumb.setPixmap(pix)

    def _clear_detail(self) -> None:
        self.current_source = None
        self.current_asset = None
        self.detail_badge.setText("—")
        set_tone(self.detail_badge, "")
        self.detail_path.setText("—")
        for label in self.detail_fields.values():
            label.setText("—")
        self.detail_note.setText("")
        self.detail_thumb.clear()
        self.detail_thumb.setText("选择一张图片")
        self._set_actions_enabled(False)

    # ------------------------------------------------------------ actions
    def _require_selection(self) -> tuple[SourceRow, AssetRow] | None:
        if self.current_source is None or self.current_asset is None:
            QMessageBox.information(self, "未选择图片", "请先在左侧选择一条有库内资产的记录。")
            return None
        return self.current_source, self.current_asset

    def _verify(self) -> None:
        selected = self._require_selection()
        if selected is None:
            return
        _, asset = selected
        if self.main.controller.start_verify(self.main.root, asset.id):
            QMessageBox.information(
                self, "正在验证", "正在重新解码并校验像素哈希，请稍候。"
            )

    def _export(self) -> None:
        selected = self._require_selection()
        if selected is None:
            return
        source, asset = selected
        default = str(Path(self.main.root) / Path(source.rel_path).with_suffix(".webp").name)
        path, _ = QFileDialog.getSaveFileName(self, "导出 WebP", default, "WebP 图片 (*.webp)")
        if not path:
            return
        if self.main.controller.start_export(self.main.root, asset.id, path):
            QMessageBox.information(self, "正在导出", "正在生成可独立打开的 WebP。")

    def _materialize(self) -> None:
        selected = self._require_selection()
        if selected is None:
            return
        source, asset = selected
        if asset.kind != "delta":
            return
        dialog = ConfirmDialog(
            self,
            "展开差异存储",
            "把这幅图还原为完整 WebP？",
            f"当前仅保存残差（约 {format_bytes(asset.delta_size)}）。"
            f"展开后将写入无损 WebP，库内占用会增加到约 {format_bytes(asset.target_webp_size)}。"
            "像素与差异版本完全一致，底图不会被修改。",
            confirm_text="展开为完整 WebP",
        )
        if dialog.exec() == dialog.DialogCode.Accepted:
            self.main.controller.start_materialize(self.main.root, asset.id)

    def _remove(self) -> None:
        selected = self._require_selection()
        if selected is None:
            return
        source, asset = selected
        warning = ""
        if os.path.isfile(source.abs_path):
            warning = (
                "\n\n注意：源文件仍然存在。移除库内副本后，最终清理将不会再回收该源文件，"
                "该源文件会保持不动。"
            )
        dialog = ConfirmDialog(
            self,
            "移除库内副本",
            "确定要移除库内压缩结果吗？",
            f"将删除 compressed/{asset.rel_path} 及其差异/缩略图文件。"
            "此操作不可从软件内撤销，源文件不会被删除。" + warning,
            confirm_text="移除库内副本",
            danger=True,
            phrase="移除",
        )
        if dialog.exec() == dialog.DialogCode.Accepted:
            self.main.controller.start_remove_asset(self.main.root, asset.id)

    def _locate(self) -> None:
        if self.current_source is None:
            return
        if not open_in_explorer(self.current_source.abs_path, select=True):
            QMessageBox.warning(self, "无法定位", "源文件已不存在或资源管理器不可用。")

    def _on_task_finished(self, op: str, payload: object) -> None:
        if op == "verify":
            result = payload if isinstance(payload, dict) else {}
            if result.get("ok"):
                QMessageBox.information(self, "验证通过", "库内资产可完整还原并通过像素校验。")
            else:
                code = str(result.get("code") or "unknown")
                if code == "unknown":
                    detail = "验证任务没有返回有效结果，请重试；若持续出现请查看应用日志。"
                else:
                    detail = reason_text(code)
                QMessageBox.warning(self, "验证失败", f"资产不可验证：{detail}")
        elif op == "export":
            path = getattr(payload, "path", "")
            size = getattr(payload, "size", 0)
            if getattr(payload, "ok", False):
                QMessageBox.information(self, "导出完成", f"已导出到：\n{path}\n\n大小：{format_bytes(size)}")
            else:
                QMessageBox.warning(
                    self,
                    "导出失败",
                    reason_text(getattr(payload, "reason_code", ""), getattr(payload, "reason_detail", "")),
                )
        elif op == "materialize":
            if getattr(payload, "ok", False):
                QMessageBox.information(self, "已展开", "差异条目已还原为完整无损 WebP。")
            else:
                QMessageBox.warning(
                    self,
                    "展开失败",
                    reason_text(getattr(payload, "reason_code", ""), getattr(payload, "reason_detail", "")),
                )
            self.main.refresh_views()
        elif op == "remove":
            if getattr(payload, "ok", False):
                QMessageBox.information(self, "已移除", "库内副本已移除，源文件未受影响。")
                self._clear_detail()
            else:
                QMessageBox.warning(
                    self,
                    "移除失败",
                    reason_text(getattr(payload, "reason_code", ""), getattr(payload, "reason_detail", "")),
                )
            self.main.refresh_views()

    def _on_task_failed(self, op: str, detail: str) -> None:
        if op in ("verify", "export", "materialize", "remove"):
            QMessageBox.warning(self, "操作失败", f"{op}: {detail}")
