from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QIcon

from imgvault.core.models import SourceRow
from imgvault.paths import format_bytes
from imgvault.ui.widgets import (
    STATUS_TEXT,
    ThumbnailCache,
    cleanup_text,
    fit_pixmap,
    reason_text,
)

STATUS_COLORS = {
    "success": QColor("#2fb98a"),
    "alias": QColor("#8c9aa8"),
    "skipped": QColor("#c49a45"),
    "failed": QColor("#d96666"),
    "pending": QColor("#8c9aa8"),
}

ASSET_KIND_TEXT = {"full": "完整 WebP", "delta": "差异存储"}


class SourceTableModel(QAbstractTableModel):
    HEADERS = ("图片", "状态", "原始大小", "存储大小", "节省", "存储形态", "清理", "说明")
    THUMB_BOX = QSize(52, 42)

    def __init__(self, thumbs: ThumbnailCache, parent=None) -> None:
        super().__init__(parent)
        self.thumbs = thumbs
        self.rows: list[SourceRow] = []

    def set_rows(self, rows: list[SourceRow]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def source_at(self, row: int) -> SourceRow | None:
        if 0 <= row < len(self.rows):
            return self.rows[row]
        return None

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return str(section + 1)

    def _cleanup_state(self, source: SourceRow) -> str:
        return cleanup_text(source.cleanup_state)

    def _note(self, source: SourceRow) -> str:
        if source.status in ("failed", "skipped"):
            return reason_text(source.reason_code, source.reason_detail)
        if source.status == "alias":
            return source.reason_detail or "完全重复，共享同一 WebP"
        if source.asset_kind == "delta":
            return "由底图与残差重建"
        return ""

    def _stored_text(self, source: SourceRow) -> str:
        if source.status == "alias":
            return "共享"
        if source.status == "success" and source.asset_size > 0:
            return format_bytes(source.asset_size)
        return "—"

    def _saved_bytes(self, source: SourceRow) -> int:
        if source.status == "alias":
            return source.size
        if source.status == "success" and source.asset_size > 0:
            return max(0, source.size - source.asset_size)
        return 0

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        source = self.rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return source.rel_path
            if column == 1:
                return STATUS_TEXT.get(source.status, source.status)
            if column == 2:
                return format_bytes(source.size)
            if column == 3:
                return self._stored_text(source)
            if column == 4:
                saved = self._saved_bytes(source)
                return f"-{format_bytes(saved)}" if saved else "—"
            if column == 5:
                if source.status == "alias":
                    return "共享 WebP"
                if source.asset_kind:
                    return ASSET_KIND_TEXT.get(source.asset_kind, source.asset_kind)
                return "—"
            if column == 6:
                return self._cleanup_state(source)
            if column == 7:
                return self._note(source)
        elif role == Qt.ItemDataRole.DecorationRole and column == 0:
            pix = self.thumbs.pixmap(source.thumb_path)
            if pix is None or pix.isNull():
                return None
            fitted = fit_pixmap(pix, self.THUMB_BOX)
            return QIcon(fitted)
        elif role == Qt.ItemDataRole.SizeHintRole and column == 0:
            return QSize(self.THUMB_BOX.width() + 16, self.THUMB_BOX.height() + 12)
        elif role == Qt.ItemDataRole.ToolTipRole:
            parts = [source.abs_path, f"状态：{STATUS_TEXT.get(source.status, source.status)}"]
            if source.asset_rel_path:
                parts.append(f"库内：compressed/{source.asset_rel_path}")
            if not source.thumb_path:
                parts.append("缩略图：未生成")
            note = self._note(source)
            if note:
                parts.append(note)
            if source.sha256:
                parts.append(f"SHA-256：{source.sha256[:24]}…")
            return "\n".join(parts)
        elif role == Qt.ItemDataRole.TextAlignmentRole and column in (2, 3, 4):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif role == Qt.ItemDataRole.ForegroundRole and column == 1:
            color = STATUS_COLORS.get(source.status)
            return color if color else None
        elif role == Qt.ItemDataRole.UserRole:
            if column == 0:
                return source.rel_path.lower()
            if column == 1:
                return STATUS_TEXT.get(source.status, source.status)
            if column == 2:
                return source.size
            if column == 3:
                return -1 if source.status == "alias" else source.asset_size
            if column == 4:
                return self._saved_bytes(source)
            if column == 5:
                return source.asset_kind or ""
            if column == 6:
                return self._cleanup_state(source)
            if column == 7:
                return self._note(source)
        return None

    def refresh_row(self, row: int) -> None:
        if 0 <= row < len(self.rows):
            left = self.index(row, 0)
            right = self.index(row, len(self.HEADERS) - 1)
            self.dataChanged.emit(left, right)


class SourceFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.mode = "all"
        self.search = ""
        self.setDynamicSortFilter(True)
        self.setSortRole(Qt.ItemDataRole.UserRole)

    def set_mode(self, mode: str) -> None:
        self.beginFilterChange()
        self.mode = mode
        self.endFilterChange()

    def set_search(self, text: str) -> None:
        self.beginFilterChange()
        self.search = text.strip().lower()
        self.endFilterChange()

    def source_rows(self) -> list[SourceRow]:
        model = self.sourceModel()
        if not isinstance(model, SourceTableModel):
            return []
        return [
            model.rows[self.mapToSource(self.index(row, 0)).row()]
            for row in range(self.rowCount())
        ]

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:  # noqa: N802
        model = self.sourceModel()
        if not isinstance(model, SourceTableModel):
            return True
        source = model.source_at(source_row)
        if source is None:
            return False
        if self.mode == "success" and source.status != "success":
            return False
        if self.mode == "delta":
            if source.status != "success" or source.asset_kind != "delta":
                return False
        if self.mode == "full":
            if source.status != "success" or source.asset_kind != "full":
                return False
        if self.mode in ("alias", "skipped", "failed") and source.status != self.mode:
            return False
        if self.search:
            haystack = " ".join(
                filter(
                    None,
                    (
                        source.rel_path,
                        source.abs_path,
                        source.reason_code,
                        source.reason_detail,
                        source.asset_rel_path or "",
                    ),
                )
            ).lower()
            if self.search not in haystack:
                return False
        return True


class IssueTableModel(QAbstractTableModel):
    HEADERS = ("文件", "状态", "原因", "详情", "大小")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: list[SourceRow] = []

    def set_rows(self, rows: list[SourceRow]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        source = self.rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return source.rel_path
            if column == 1:
                return STATUS_TEXT.get(source.status, source.status)
            if column == 2:
                return reason_text(source.reason_code)
            if column == 3:
                return source.reason_detail or "—"
            if column == 4:
                return format_bytes(source.size)
        elif role == Qt.ItemDataRole.ToolTipRole:
            return f"{source.abs_path}\n{reason_text(source.reason_code, source.reason_detail)}"
        elif role == Qt.ItemDataRole.ForegroundRole and column == 1:
            color = STATUS_COLORS.get(source.status)
            return color if color else None
        elif role == Qt.ItemDataRole.TextAlignmentRole and column == 4:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif role == Qt.ItemDataRole.UserRole:
            if column == 0:
                return source.rel_path.lower()
            if column == 1:
                return STATUS_TEXT.get(source.status, source.status)
            if column == 2:
                return reason_text(source.reason_code)
            if column == 3:
                return source.reason_detail
            if column == 4:
                return source.size
        return None

    def source_at(self, row: int) -> SourceRow | None:
        if 0 <= row < len(self.rows):
            return self.rows[row]
        return None


class IssueFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.mode = "all"
        self.search = ""
        self.reason = ""
        self.setDynamicSortFilter(True)
        self.setSortRole(Qt.ItemDataRole.UserRole)

    def set_mode(self, mode: str) -> None:
        self.beginFilterChange()
        self.mode = mode
        self.endFilterChange()

    def set_reason(self, reason: str) -> None:
        self.beginFilterChange()
        self.reason = reason
        self.endFilterChange()

    def set_search(self, text: str) -> None:
        self.beginFilterChange()
        self.search = text.strip().lower()
        self.endFilterChange()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:  # noqa: N802
        model = self.sourceModel()
        if not isinstance(model, IssueTableModel):
            return True
        source = model.source_at(source_row)
        if source is None:
            return False
        if self.mode != "all" and source.status != self.mode:
            return False
        if self.reason and source.reason_code != self.reason:
            return False
        if self.search:
            haystack = " ".join(
                filter(
                    None,
                    (
                        source.rel_path,
                        source.abs_path,
                        source.reason_code,
                        source.reason_detail,
                    ),
                )
            ).lower()
            if self.search not in haystack:
                return False
        return True
