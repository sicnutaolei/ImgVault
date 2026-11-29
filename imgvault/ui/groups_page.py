from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from imgvault.core.models import AssetRow, GroupRow, MaterializeResult
from imgvault.core.similarity import SimilarGroup, non_delta_reasons
from imgvault.paths import compressed_root, format_bytes
from imgvault.ui.dialogs import ConfirmDialog
from imgvault.ui.lightbox import LightboxDialog, LightboxItem
from imgvault.ui.widgets import (
    Badge,
    Card,
    HelpIcon,
    ImageThumb,
    ThumbnailCache,
    helper_label,
    make_button,
    reason_text,
    short_path,
)

KIND_TEXT = {"full": "完整 WebP", "delta": "差异存储"}
MAIN_BOX = (320, 200)
THUMB_BOX = (78, 58)


class _GroupCard(Card):
    def __init__(
        self,
        page: "GroupPage",
        group: GroupRow,
        members: list[AssetRow],
        *,
        initial_id: int | None = None,
    ) -> None:
        super().__init__()
        self.page = page
        self.group = group
        self.members = members
        self.base = page.assets.get(group.base_asset_id)
        self.by_id = {asset.id: asset for asset in members}
        self.member_index = {asset.id: index for index, asset in enumerate(members)}
        self.selected_id = (
            initial_id
            if initial_id is not None and initial_id in self.by_id
            else (members[0].id if members else group.base_asset_id)
        )
        self.thumbs: dict[int, ImageThumb] = {}
        self.reasons = non_delta_reasons(
            SimilarGroup(
                base_id=group.base_asset_id,
                member_ids=[asset.id for asset in members],
                hamming_max=group.hamming_max,
                estimated_savings=group.estimated_savings,
            ),
            page.assets,
        )
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        delta_members = [a for a in self.members if a.kind == "delta"]
        full_members = [a for a in self.members if a.kind == "full"]
        total_target = sum(a.target_webp_size for a in self.members) or 0
        percent = (
            f"{self.group.estimated_savings * 100 / total_target:.1f}%"
            if total_target and self.group.estimated_savings
            else "0%"
        )

        header = QHBoxLayout()
        title = QLabel(f"相似组 #{self.group.id}")
        title.setObjectName("SectionTitle")
        header.addWidget(title)
        header.addWidget(Badge(f"{len(self.members)} 张"))
        header.addWidget(Badge(f"距离 ≤ {self.group.hamming_max}"))
        if self.group.ignored:
            header.addWidget(Badge("已忽略", "warning"))
        header.addStretch(1)
        header.addWidget(Badge(f"节省 {format_bytes(self.group.estimated_savings)}", "accent"))
        self.body.addLayout(header)

        base_row = QHBoxLayout()
        base_row.setSpacing(6)
        base_row.addWidget(Badge("底图", "accent"))
        base_path = QLabel(
            short_path(self.base.rel_path, 56) if self.base else "底图缺失"
        )
        base_path.setObjectName("Muted")
        base_path.setToolTip(self.base.rel_path if self.base else "")
        base_row.addWidget(base_path)
        base_row.addStretch(1)
        self.body.addLayout(base_row)

        size_text = (
            f"{self.base.width} × {self.base.height}"
            + (" · RGBA" if self.base.has_alpha else " · RGB")
            if self.base
            else "—"
        )
        meta = QLabel(
            f"{size_text} · 差异 {len(delta_members)} · 完整 {len(full_members)}"
            f" · 相对成员 WebP 总大小节省约 {percent}"
        )
        meta.setObjectName("Faint")
        meta.setWordWrap(True)
        self.body.addWidget(meta)

        content = QHBoxLayout()
        content.setSpacing(16)

        preview = QVBoxLayout()
        preview.setSpacing(6)
        self.main_label = ImageThumb(QSize(*MAIN_BOX), object_name="PreviewMain")
        self.main_label.setToolTip("点击打开灯箱，在组内全部图片间切换")
        self.main_label.clicked.connect(self._open_lightbox)
        preview.addWidget(self.main_label, 0, Qt.AlignmentFlag.AlignLeft)
        self.caption = QLabel("")
        self.caption.setObjectName("PreviewCaption")
        preview.addWidget(self.caption)

        strip = QScrollArea()
        strip.setWidgetResizable(True)
        strip.setFrameShape(QFrame.Shape.NoFrame)
        strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        strip.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        strip.setFixedHeight(THUMB_BOX[1] + 14)
        strip.setFixedWidth(MAIN_BOX[0] + 2)
        holder = QWidget()
        strip_layout = QHBoxLayout(holder)
        strip_layout.setContentsMargins(0, 0, 0, 0)
        strip_layout.setSpacing(6)
        for asset in self.members:
            thumb = ImageThumb(QSize(*THUMB_BOX))
            thumb.setToolTip(asset.rel_path)
            thumb.set_image(
                self.page.preview_path(asset),
                self._short_kind(asset),
            )
            thumb.clicked.connect(lambda asset_id=asset.id: self.select(asset_id))
            self.thumbs[asset.id] = thumb
            strip_layout.addWidget(thumb)
        strip_layout.addStretch(1)
        strip.setWidget(holder)
        preview.addWidget(strip)
        preview.addWidget(
            helper_label("点击缩略图切换预览；点击大图打开灯箱逐张查看")
        )
        preview.addStretch(1)
        content.addLayout(preview, 0)

        self.detail = Card(inset=True)
        self.detail.setMinimumWidth(240)
        detail_title = QLabel("图片详情")
        detail_title.setObjectName("SectionTitle")
        self.detail.body.addWidget(detail_title)
        self.detail_badges = QHBoxLayout()
        self.detail.body.addLayout(self.detail_badges)
        self.detail_path = QLabel("")
        self.detail_path.setObjectName("Muted")
        self.detail_path.setWordWrap(True)
        self.detail_path.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.detail.body.addWidget(self.detail_path)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self.detail_fields: dict[str, QLabel] = {}
        for row, label in enumerate(
            ("尺寸", "压缩后", "残差", "节省", "像素哈希", "差异底图")
        ):
            caption = QLabel(label)
            caption.setObjectName("CardTitle")
            value = QLabel("—")
            value.setObjectName("Faint" if label == "像素哈希" else "Muted")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(caption, row, 0)
            grid.addWidget(value, row, 1)
            self.detail_fields[label] = value
        grid.setColumnStretch(1, 1)
        self.detail.body.addLayout(grid)
        self.detail_note = QLabel("")
        self.detail_note.setObjectName("Faint")
        self.detail_note.setWordWrap(True)
        self.detail.body.addWidget(self.detail_note)
        self.detail.body.addStretch(1)
        content.addWidget(self.detail, 1)
        self.body.addLayout(content)

        actions = QHBoxLayout()
        actions.addStretch(1)
        if delta_members:
            expand = make_button(f"展开差异（{len(delta_members)}）", "secondary")
            expand.setToolTip("把差异条目还原为完整无损 WebP，底图保持不变")
            expand.clicked.connect(
                lambda: self.page.materialize(self.group, delta_members)
            )
            actions.addWidget(expand)
        else:
            empty = QLabel("本组没有可展开的差异条目")
            empty.setObjectName("Faint")
            actions.addWidget(empty)
        ignore_text = "取消忽略" if self.group.ignored else "忽略此组"
        ignore = make_button(ignore_text, "ghost")
        ignore.clicked.connect(lambda: self.page.toggle_ignore(self.group))
        actions.addWidget(ignore)
        self.body.addLayout(actions)

        self._refresh_selection()

    # --------------------------------------------------------------- state
    def _short_kind(self, asset: AssetRow) -> str:
        if asset.id == self.group.base_asset_id:
            return "底图"
        return "差异" if asset.kind == "delta" else "完整"

    def _open_lightbox(self) -> None:
        items = []
        for asset in self.members:
            items.append(
                LightboxItem(
                    title=asset.rel_path,
                    subtitle=(
                        f"{self._short_kind(asset)} · {asset.width} × {asset.height}"
                        f" · {KIND_TEXT.get(asset.kind, asset.kind)}"
                        f" · 与底图距离 ≤ {self.group.hamming_max}"
                    ),
                    image_path=self.page.full_path(asset),
                    note=self._asset_note(asset),
                )
            )
        index = self.member_index.get(self.selected_id, 0)
        dialog = LightboxDialog(self, items, index)
        dialog.exec()
        if dialog.index != index and self.members:
            self.select(self.members[dialog.index].id)

    def select(self, asset_id: int) -> None:
        if asset_id not in self.by_id:
            return
        self.selected_id = asset_id
        self.page.remember_selection(self.group.id, asset_id)
        self._refresh_selection()

    def _refresh_selection(self) -> None:
        asset = self.by_id.get(self.selected_id)
        if asset is None:
            return
        for asset_id, thumb in self.thumbs.items():
            thumb.set_selected(asset_id == self.selected_id)
        self.main_label.set_image(
            self.page.full_path(asset), self._short_kind(asset)
        )
        position = self.member_index.get(self.selected_id, 0)
        self.caption.setText(
            f"第 {position + 1} / {len(self.members)} 张 · {self._short_kind(asset)}"
            " · 点击大图查看灯箱"
        )
        while self.detail_badges.count():
            item = self.detail_badges.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        if asset.id == self.group.base_asset_id:
            self.detail_badges.addWidget(Badge("底图", "accent"))
        elif asset.kind == "delta":
            self.detail_badges.addWidget(Badge("差异条目", "accent"))
        else:
            self.detail_badges.addWidget(Badge("完整 WebP"))
        self.detail_badges.addStretch(1)
        self.detail_path.setText(asset.rel_path)
        self.detail_path.setToolTip(asset.rel_path)
        self.detail_fields["尺寸"].setText(
            f"{asset.width} × {asset.height}"
            + (" · RGBA" if asset.has_alpha else " · RGB")
        )
        self.detail_fields["压缩后"].setText(format_bytes(asset.target_webp_size))
        self.detail_fields["残差"].setText(
            format_bytes(asset.delta_size) if asset.kind == "delta" else "—"
        )
        if asset.kind == "delta":
            saved = max(0, asset.target_webp_size - asset.delta_size)
            saved_text = format_bytes(saved)
        elif asset.id == self.group.base_asset_id:
            saved_text = "底图（共享）"
        else:
            reason = self.reasons.get(asset.id, "")
            saved_text = (
                "尺寸/通道不同"
                if reason and reason != "candidate"
                else "未达节省门槛"
            )
        self.detail_fields["节省"].setText(saved_text)
        pixel = asset.pixel_hash or ""
        self.detail_fields["像素哈希"].setText(
            f"{pixel[:16]}…{pixel[-8:]}" if pixel else "—"
        )
        self.detail_fields["差异底图"].setText(
            f"#{asset.base_asset_id}" if asset.kind == "delta" and asset.base_asset_id
            else "—"
        )
        self.detail_note.setText(self._asset_note(asset))

    def _asset_note(self, asset: AssetRow) -> str:
        if asset.id == self.group.base_asset_id:
            return "本组完整底图；其余成员可依赖它还原。"
        if asset.kind == "delta":
            return (
                f"仅保存像素残差（{format_bytes(asset.delta_size)}），"
                f"可由底图 #{asset.base_asset_id} 与残差精确还原为 "
                f"{format_bytes(asset.target_webp_size)} 的完整 WebP。"
            )
        reason = self.reasons.get(asset.id, "")
        if reason and reason != "candidate":
            return reason_text(reason)
        return "完整 WebP；因残差收益未达门槛而未被差异存储。"


class GroupPage(QWidget):
    PAGE_SIZE = 40

    def __init__(self, main, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.main = main
        self.groups: list[GroupRow] = []
        self.assets: dict[int, AssetRow] = {}
        self.thumbs = ThumbnailCache(self, size=256)
        self._shown = self.PAGE_SIZE
        self._selection: dict[int, int] = {}
        self._build()
        main.controller.task_finished.connect(self._on_task_finished)
        main.controller.task_failed.connect(self._on_task_failed)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        bar = QHBoxLayout()
        self.summary = QLabel("相似组会显示在这里。")
        self.summary.setObjectName("Muted")
        self.show_ignored = QCheckBox("显示已忽略")
        self.show_ignored.toggled.connect(self._rebuild)
        refresh = make_button("刷新", "secondary")
        refresh.clicked.connect(self.main.refresh_views)
        bar.addWidget(self.summary, 1)
        bar.addWidget(
            HelpIcon(
                "相似分组",
                "分组依据 pHash / dHash 的最小汉明距离；距离越小越相似。"
                "点击组内缩略图可在左侧大图与右侧详情之间同步切换，点击大图打开灯箱逐张查看。"
                "“展开差异”把残差条目还原为完整无损 WebP；“忽略此组”不会删除任何文件。",
                popover=True,
            )
        )
        bar.addWidget(self.show_ignored)
        bar.addWidget(refresh)
        layout.addLayout(bar)
        layout.addWidget(
            helper_label("例：点击任一缩略图，左侧大图与右侧图片详情会同步更新；蓝框表示当前选中")
        )

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content = QWidget()
        self.list_layout = QVBoxLayout(self.content)
        self.list_layout.setContentsMargins(0, 0, 8, 16)
        self.list_layout.setSpacing(10)
        self.list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.content)
        layout.addWidget(self.scroll, 1)

    # --------------------------------------------------------------- data
    def set_data(self, groups: list[GroupRow], assets: dict[int, AssetRow]) -> None:
        self.groups = groups
        self.assets = assets
        self._shown = self.PAGE_SIZE
        valid_groups = {group.id for group in groups}
        self._selection = {
            group_id: asset_id
            for group_id, asset_id in self._selection.items()
            if group_id in valid_groups and asset_id in assets
        }
        self._rebuild()

    def remember_selection(self, group_id: int, asset_id: int) -> None:
        self._selection[group_id] = asset_id

    def preview_path(self, asset: AssetRow) -> str:
        if asset.thumb_path and os.path.isfile(asset.thumb_path):
            return asset.thumb_path
        root = getattr(self.main, "root", "")
        if root and asset.rel_path:
            candidate = compressed_root(root) / asset.rel_path
            if candidate.is_file():
                return str(candidate)
        return ""

    def full_path(self, asset: AssetRow) -> str:
        root = getattr(self.main, "root", "")
        if root and asset.rel_path and asset.kind != "delta":
            candidate = compressed_root(root) / asset.rel_path
            if candidate.is_file():
                return str(candidate)
        return self.preview_path(asset)

    def _clear(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _rebuild(self) -> None:
        self._clear()
        visible = [
            group
            for group in self.groups
            if self.show_ignored.isChecked() or not group.ignored
        ]
        ignored = sum(1 for group in self.groups if group.ignored)
        delta_total = 0
        for group in visible:
            delta_total += sum(
                1
                for asset in self.assets.values()
                if asset.group_id == group.id and asset.kind == "delta"
            )
        self.summary.setText(
            f"{len(visible):,} 个相似组 · {delta_total:,} 个差异条目"
            + (f" · {ignored:,} 个已忽略" if ignored else "")
        )
        if not self.groups:
            self._add_empty(
                "还没有相似分组",
                "完成一次处理后会基于 pHash / dHash 自动标记相似图片。",
            )
            return
        if not visible:
            self._add_empty("相似组已全部忽略", "取消勾选“显示已忽略”可重新查看。")
            return
        for group in visible[: self._shown]:
            self.list_layout.addWidget(
                _GroupCard(
                    self,
                    group,
                    self._members(group),
                    initial_id=self._selection.get(group.id),
                )
            )
        if len(visible) > self._shown:
            more = make_button(
                f"加载更多（剩余 {len(visible) - self._shown:,} 组）", "secondary"
            )
            more.clicked.connect(self._load_more)
            self.list_layout.addWidget(more, 0, Qt.AlignmentFlag.AlignHCenter)

    def _load_more(self) -> None:
        self._shown += self.PAGE_SIZE
        self._rebuild()

    def _add_empty(self, title: str, hint: str) -> None:
        card = Card()
        card.body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading = QLabel(title)
        heading.setObjectName("EmptyTitle")
        text = QLabel(hint)
        text.setObjectName("EmptyHint")
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card.body.addWidget(heading, 0, Qt.AlignmentFlag.AlignCenter)
        card.body.addWidget(text, 0, Qt.AlignmentFlag.AlignCenter)
        self.list_layout.addWidget(card)

    def _members(self, group: GroupRow) -> list[AssetRow]:
        members = [
            a
            for a in self.assets.values()
            if a.id == group.base_asset_id or a.group_id == group.id
        ]
        by_id = {asset.id: asset for asset in members}
        if group.base_asset_id in self.assets and group.base_asset_id not in by_id:
            members.append(self.assets[group.base_asset_id])
        members.sort(key=lambda a: (a.id != group.base_asset_id, a.id))
        return members

    # ------------------------------------------------------------ actions
    def materialize(self, group: GroupRow, delta_members: list[AssetRow]) -> None:
        current = sum(a.delta_size for a in delta_members)
        expanded = sum(a.target_webp_size for a in delta_members)
        dialog = ConfirmDialog(
            self,
            "展开相似组",
            f"把组内 {len(delta_members)} 个差异条目展开为完整 WebP？",
            f"当前残差约 {format_bytes(current)}，展开后库内将增加到约 {format_bytes(expanded)}。"
            "展开结果是无损 WebP，像素与现在完全一致；底图保持不变。",
            confirm_text="展开全部",
        )
        if dialog.exec() == dialog.DialogCode.Accepted:
            self.main.controller.start_group_materialize(self.main.root, group.id)

    def toggle_ignore(self, group: GroupRow) -> None:
        self.main.controller.start_group_ignore(self.main.root, group.id, not group.ignored)

    def _on_task_finished(self, op: str, payload: object) -> None:
        if op == "group_materialize":
            results = payload if isinstance(payload, list) else []
            ok = sum(1 for r in results if isinstance(r, MaterializeResult) and r.ok)
            failed = len(results) - ok
            if failed:
                QMessageBox.warning(
                    self,
                    "部分展开失败",
                    f"成功 {ok} 个，失败 {failed} 个。失败项保持差异存储状态。",
                )
            else:
                QMessageBox.information(self, "展开完成", f"已展开 {ok} 个差异条目。")
            self.main.refresh_views()
        elif op == "group_ignore":
            self.main.refresh_views()

    def _on_task_failed(self, op: str, detail: str) -> None:
        if op in ("group_materialize", "group_ignore"):
            QMessageBox.warning(self, "操作失败", f"{op}: {detail}")