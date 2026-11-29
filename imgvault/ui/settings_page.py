from __future__ import annotations

import logging
import os
import platform
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from imgvault import APP_TITLE, APP_VERSION
from imgvault.config import PipelineConfig
from imgvault.core.backup import inspect_backup
from imgvault.core.relocate import plan_relocation
from imgvault.logging_setup import log_directory
from imgvault.paths import ensure_dir, format_bytes, vault_dir
from imgvault.ui.dialogs import ConfirmDialog, IntegrityDialog
from imgvault.ui.widgets import (
    Card,
    HelpIcon,
    helper_label,
    make_button,
    open_in_explorer,
    set_tone,
)


class SettingsPage(QWidget):
    theme_changed = Signal(str)
    settings_saved = Signal()

    def __init__(self, settings, main=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.main = main
        self._build()
        self.load_values()
        if main is not None:
            main.controller.task_finished.connect(self._on_task_finished)
            main.controller.task_failed.connect(self._on_task_failed)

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

        layout.addWidget(self._appearance_card())
        layout.addWidget(self._defaults_card())
        layout.addWidget(self._thumbnails_card())
        layout.addWidget(self._maintenance_card())
        layout.addWidget(self._logging_card())
        layout.addWidget(self._safety_card())
        layout.addWidget(self._about_card())

        save_row = QHBoxLayout()
        self.save_status = QLabel("")
        self.save_status.setObjectName("Faint")
        save_row.addWidget(self.save_status, 1)
        reset = make_button("恢复默认", "secondary")
        reset.clicked.connect(self._reset)
        save = make_button("保存设置", "primary")
        save.clicked.connect(self.save_values)
        save_row.addWidget(reset)
        save_row.addWidget(save)
        layout.addLayout(save_row)
        layout.addStretch(1)

    def _appearance_card(self) -> QWidget:
        card = Card()
        title = QLabel("外观")
        title.setObjectName("SectionTitle")
        card.body.addWidget(title)
        hint = QLabel("切换界面主题，立即生效。图形界面与处理结果无关。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        card.body.addWidget(hint)
        row = QHBoxLayout()
        row.setSpacing(6)
        label = QLabel("界面主题")
        row.addWidget(label)
        row.addWidget(
            HelpIcon(
                "界面主题",
                "深色适合长时间浏览图片；浅色适合明亮环境。切换立即预览，保存后下次启动沿用。",
            )
        )
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("深色 · Midnight", "dark")
        self.theme_combo.addItem("浅色 · Daylight", "light")
        self.theme_combo.currentIndexChanged.connect(self._theme_preview)
        row.addStretch(1)
        row.addWidget(self.theme_combo)
        card.body.addLayout(row)
        card.body.addWidget(helper_label("例：深色 · Midnight（默认）；浅色 · Daylight"))
        return card

    def _defaults_card(self) -> QWidget:
        card = Card()
        title = QLabel("默认处理参数")
        title.setObjectName("SectionTitle")
        card.body.addWidget(title)
        hint = QLabel("处理页面会以这些值作为初始选项；单次运行仍可在处理页调整。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        card.body.addWidget(hint)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(12)

        self.quality_spin = QSpinBox()
        self.quality_spin.setRange(40, 100)
        self.quality_spin.setSuffix(" / 100")
        self.method_combo = QComboBox()
        for level in range(0, 7):
            self.method_combo.addItem(
                f"{level} · {'最快' if level == 0 else '最佳' if level >= 6 else '平衡'}",
                level,
            )
        self.similarity_spin = QSpinBox()
        self.similarity_spin.setRange(0, 24)
        self.similarity_spin.setToolTip("pHash / dHash 汉明距离阈值；越大越宽松")
        self.delta_check = QCheckBox("自动构建差异存储")
        self.ratio_spin = QSpinBox()
        self.ratio_spin.setRange(30, 99)
        self.ratio_spin.setSuffix(" %")
        self.ratio_spin.setToolTip("残差容器 + 描述必须小于目标 WebP 的这个比例")
        self.min_saving_spin = QSpinBox()
        self.min_saving_spin.setRange(0, 65536)
        self.min_saving_spin.setSuffix(" KB")
        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(1, 16)

        rows = [
            (
                "WebP 质量",
                self.quality_spin,
                "有损压缩质量，范围 40–100。",
                "数值越高越接近原图，体积也越大。只有输出严格小于源文件才会判定成功，"
                "否则源文件保持不动。",
                "例：95（默认，接近原图）；85（体积优先）",
                False,
            ),
            (
                "编码强度",
                self.method_combo,
                "Pillow WebP method，范围 0–6。",
                "0 编码最快，6 最慢但通常压缩率更高。默认 4 在速度与体积之间平衡。",
                "例：4（默认）；6（更小但更慢）",
                False,
            ),
            (
                "相似阈值",
                self.similarity_spin,
                "pHash / dHash 汉明距离阈值，范围 0–24。",
                "数值越大判定越宽松，更容易把相近图片归入同一组。相似标记只影响审阅与"
                "差异存储，不会触发任何删除。阈值 0 仅合并哈希完全一致的图片。",
                "例：8（默认）；0（仅完全一致）；16（宽松）",
                True,
            ),
            (
                "差异节省门槛",
                self.ratio_spin,
                "残差容器 + 描述必须小于目标 WebP 的该比例。",
                "默认 90%。只有“残差容器 + 描述文件”小于目标完整 WebP 的这个比例时，"
                "才会把图片转为差异存储；否则保留完整 WebP。",
                "例：90%（默认）；70%（更保守，只在大幅节省时启用）",
                False,
            ),
            (
                "最小绝对节省",
                self.min_saving_spin,
                "低于该节省量时保留完整 WebP。",
                "即使比例达标，如果绝对节省少于该值，也不会生成差异条目，避免为很小收益"
                "引入额外的依赖与文件。默认 4 KB。",
                "例：4 KB（默认）；16 KB（只接受明显收益）",
                False,
            ),
            (
                "压缩并发",
                self.workers_spin,
                "ProcessPool 工作进程数，范围 1–16。",
                f"同时压缩图片的进程数。默认取 CPU 核数与 4 的较小值。"
                f"本机检测到 {os.cpu_count() or 1} 个逻辑核心；机械硬盘或内存紧张时建议调低。",
                "例：4（默认）；8（多核、SSD 环境）",
                True,
            ),
        ]
        for index, (label, widget, tip, detail, example, popover) in enumerate(rows):
            caption_row = QHBoxLayout()
            caption_row.setSpacing(6)
            caption = QLabel(label)
            caption.setObjectName("Muted")
            caption_row.addWidget(caption)
            caption_row.addWidget(
                HelpIcon(label, f"{tip}\n{detail}", popover=popover)
            )
            caption_row.addStretch(1)
            grid.addLayout(caption_row, index, 0)
            field = QWidget()
            field_layout = QVBoxLayout(field)
            field_layout.setContentsMargins(0, 0, 0, 0)
            field_layout.setSpacing(3)
            field_layout.addWidget(widget)
            field_layout.addWidget(helper_label(example))
            grid.addWidget(field, index, 1)
        delta_field = QWidget()
        delta_layout = QVBoxLayout(delta_field)
        delta_layout.setContentsMargins(0, 0, 0, 0)
        delta_layout.setSpacing(3)
        delta_row = QHBoxLayout()
        delta_row.setSpacing(6)
        delta_row.addWidget(self.delta_check)
        delta_row.addWidget(
            HelpIcon(
                "差异存储",
                "同尺寸且高度相似的图片只保留一张完整底图，其余保存可精确还原的像素残差。"
                "仅当“残差容器 + 描述”小于目标 WebP 的节省门槛时启用；可随时在图片库或"
                "相似分组页展开为完整无损 WebP。",
                popover=True,
            )
        )
        delta_row.addStretch(1)
        delta_layout.addLayout(delta_row)
        delta_layout.addWidget(
            helper_label("默认开启；仅同尺寸、同透明通道且残差确有节省时才转换")
        )
        grid.addWidget(delta_field, len(rows), 0, 1, 2)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        return card

    def _thumbnails_card(self) -> QWidget:
        card = Card()
        title = QLabel("缩略图")
        title.setObjectName("SectionTitle")
        card.body.addWidget(title)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.thumb_check = QCheckBox("生成缩略图")
        row.addWidget(self.thumb_check)
        row.addWidget(
            HelpIcon(
                "生成缩略图",
                "开启后，新处理的图片会异步生成小尺寸预览，用于图片库与相似分组。"
                "关闭后不影响压缩、SHA/像素哈希、pHash/dHash、相似分组、差异存储、"
                "验证、导出或清理；已有缩略图不会被删除。重新开启后可手动补齐缺失缩略图。"
                "缩略图会继续写入 compressed/.imgvault/thumbs/。",
                popover=True,
            )
        )
        row.addStretch(1)
        card.body.addLayout(row)
        card.body.addWidget(
            helper_label(
                "例：开启（默认）；关闭可减少磁盘写入，预览使用占位或按需加载"
            )
        )

        backfill_row = QHBoxLayout()
        backfill_row.setSpacing(8)
        self.backfill_button = make_button("补齐缺失缩略图", "secondary")
        self.backfill_button.clicked.connect(self._backfill_thumbs)
        self.backfill_status = QLabel("")
        self.backfill_status.setObjectName("Faint")
        self.backfill_status.setWordWrap(True)
        backfill_row.addWidget(self.backfill_button)
        backfill_row.addWidget(self.backfill_status, 1)
        card.body.addLayout(backfill_row)
        card.body.addWidget(
            helper_label(
                "仅补齐当前根目录中缺失的缩略图；差异条目暂跳过，不影响资产与源文件"
            )
        )
        self.thumb_check.toggled.connect(self._sync_backfill_enabled)
        self._sync_backfill_enabled()
        return card

    def _sync_backfill_enabled(self, *_args) -> None:
        enabled = self.thumb_check.isChecked()
        self.backfill_button.setEnabled(enabled)
        if not enabled:
            self.backfill_status.setText("缩略图已关闭；已有缩略图不会被删除。")
            set_tone(self.backfill_status, "")
        elif self.backfill_status.text().startswith("缩略图已关闭"):
            self.backfill_status.setText("")

    def _backfill_thumbs(self) -> None:
        if not self.thumb_check.isChecked():
            self.backfill_status.setText("请先开启“生成缩略图”并保存设置。")
            set_tone(self.backfill_status, "warning")
            return
        if self.main is None:
            self.backfill_status.setText("当前环境不支持补齐操作。")
            set_tone(self.backfill_status, "warning")
            return
        root = getattr(self.main, "root", "")
        if not root:
            self.backfill_status.setText("请先选择一个处理目录。")
            set_tone(self.backfill_status, "warning")
            return
        if not (vault_dir(root) / "manifest.sqlite3").is_file():
            self.backfill_status.setText("当前目录还没有 ImgVault 图库记录。")
            set_tone(self.backfill_status, "warning")
            return
        controller = self.main.controller
        if controller.busy:
            self.backfill_status.setText("当前已有任务在运行，请稍后再试。")
            set_tone(self.backfill_status, "warning")
            return
        if not controller.start_thumbnail_backfill(root):
            self.backfill_status.setText("无法开始补齐任务。")
            set_tone(self.backfill_status, "danger")
            return
        self.backfill_button.setEnabled(False)
        self.backfill_status.setText("正在补齐缺失缩略图…")
        set_tone(self.backfill_status, "accent")

    def _on_task_finished(self, op: str, payload: object) -> None:
        if op == "thumb_backfill":
            self.backfill_button.setEnabled(self.thumb_check.isChecked())
            repaired = int(getattr(payload, "repaired", 0))
            skipped = int(getattr(payload, "skipped_delta", 0))
            missing = int(getattr(payload, "missing_file", 0))
            failed = int(getattr(payload, "failed", 0))
            cancelled = bool(getattr(payload, "cancelled", False))
            prefix = "已取消；" if cancelled else "补齐完成："
            self.backfill_status.setText(
                f"{prefix}修复 {repaired} 张 · 跳过差异 {skipped} 张"
                f" · 缺失文件 {missing} 张 · 失败 {failed} 张"
            )
            set_tone(self.backfill_status, "warning" if failed else "accent")
            if self.main is not None:
                self.main.refresh_views()
            return
        if op == "relocate":
            self.relocate_button.setEnabled(True)
            if getattr(payload, "ok", False):
                self.relocate_status.setText(
                    f"已重定位：源路径 {getattr(payload, 'sources_updated', 0)} 条、"
                    f"资产路径 {getattr(payload, 'asset_paths_updated', 0)} 条；"
                    f"备份 {getattr(payload, 'backup_path', '')}"
                )
                set_tone(self.relocate_status, "accent")
                new_root = str(getattr(payload, "new_root", ""))
                if self.main is not None and new_root:
                    self.main.set_root(new_root)
                QMessageBox.information(
                    self,
                    "重定位完成",
                    "库内绝对路径已更新，源文件与资产未移动。\n"
                    f"备份：{getattr(payload, 'backup_path', '')}",
                )
            else:
                self.relocate_status.setText(
                    f"重定位失败：{getattr(payload, 'error', '未知错误')}"
                )
                set_tone(self.relocate_status, "danger")
                QMessageBox.warning(
                    self,
                    "重定位失败",
                    f"{getattr(payload, 'error', '未知错误')}\n"
                    "清单可能未修改；如果存在备份，可用于恢复。",
                )
            return
        if op == "integrity":
            self.integrity_button.setEnabled(True)
            errors = int(getattr(payload, "error_count", 0))
            warnings = int(getattr(payload, "warning_count", 0))
            cancelled = bool(getattr(payload, "cancelled", False))
            self.integrity_status.setText(
                f"完整性：错误 {errors} · 警告 {warnings}"
                + (" · 已取消" if cancelled else "")
            )
            set_tone(self.integrity_status, "danger" if errors else "accent")
            IntegrityDialog(self, payload).exec()
            return
        if op == "backup":
            self.backup_button.setEnabled(True)
            self.restore_button.setEnabled(True)
            if getattr(payload, "ok", False):
                self.db_status.setText(
                    f"备份完成：{getattr(payload, 'path', '')}"
                    f"（{format_bytes(int(getattr(payload, 'size', 0)))}）"
                )
                set_tone(self.db_status, "accent")
                QMessageBox.information(
                    self,
                    "数据库备份完成",
                    f"备份：{getattr(payload, 'path', '')}\n"
                    f"SHA-256：{getattr(payload, 'sha256', '')}",
                )
            else:
                self.db_status.setText(
                    f"备份失败：{getattr(payload, 'error', '未知错误')}"
                )
                set_tone(self.db_status, "danger")
                QMessageBox.warning(
                    self,
                    "数据库备份失败",
                    getattr(payload, "error", "未知错误"),
                )
            return
        if op == "restore":
            self.backup_button.setEnabled(True)
            self.restore_button.setEnabled(True)
            if getattr(payload, "ok", False):
                self.db_status.setText(
                    f"恢复完成：运行 {getattr(payload, 'run_count', 0)} · "
                    f"源文件 {getattr(payload, 'source_count', 0)} · "
                    f"资产 {getattr(payload, 'asset_count', 0)}"
                )
                set_tone(self.db_status, "accent")
                QMessageBox.information(
                    self,
                    "数据库恢复完成",
                    "manifest 已替换。恢复前的清单备份：\n"
                    f"{getattr(payload, 'safety_backup', '') or '（无，原清单不存在）'}\n\n"
                    "建议随后运行一次完整性检查。",
                )
            else:
                self.db_status.setText(
                    f"恢复失败：{getattr(payload, 'error', '未知错误')}"
                )
                set_tone(self.db_status, "danger")
                QMessageBox.warning(
                    self,
                    "数据库恢复失败",
                    f"{getattr(payload, 'error', '未知错误')}\n"
                    f"安全备份：{getattr(payload, 'safety_backup', '') or '（无）'}",
                )

    def _on_task_failed(self, op: str, detail: str) -> None:
        if op == "thumb_backfill":
            self.backfill_button.setEnabled(self.thumb_check.isChecked())
            self.backfill_status.setText(f"补齐缩略图失败：{detail}")
            set_tone(self.backfill_status, "danger")
            return
        if op == "relocate":
            self.relocate_button.setEnabled(True)
            self.relocate_status.setText(f"重定位失败：{detail}")
            set_tone(self.relocate_status, "danger")
            return
        if op == "integrity":
            self.integrity_button.setEnabled(True)
            self.integrity_status.setText(f"完整性检查失败：{detail}")
            set_tone(self.integrity_status, "danger")
            return
        if op in ("backup", "restore"):
            self.backup_button.setEnabled(True)
            self.restore_button.setEnabled(True)
            self.db_status.setText(f"{op} 失败：{detail}")
            set_tone(self.db_status, "danger")

    def _maintenance_card(self) -> QWidget:
        card = Card()
        title = QLabel("维护")
        title.setObjectName("SectionTitle")
        card.body.addWidget(title)
        hint = QLabel(
            "如果整个图库根目录被移动到其他磁盘或路径，可在这里更新 manifest 中的绝对路径。"
            "本操作不会移动或删除任何文件。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        card.body.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.relocate_button = make_button("重定位图库…", "secondary")
        self.relocate_button.clicked.connect(self._relocate_library)
        self.relocate_status = QLabel("")
        self.relocate_status.setObjectName("Faint")
        self.relocate_status.setWordWrap(True)
        row.addWidget(self.relocate_button)
        row.addWidget(self.relocate_status, 1)
        card.body.addLayout(row)
        card.body.addWidget(
            helper_label(
                "例：D:\\Photos 移动到 E:\\Photos 后，选择 E:\\Photos 并确认；会自动备份 manifest"
            )
        )

        integrity_row = QHBoxLayout()
        integrity_row.setSpacing(8)
        self.integrity_button = make_button("完整性检查", "secondary")
        self.integrity_button.clicked.connect(self._run_integrity)
        self.integrity_status = QLabel("")
        self.integrity_status.setObjectName("Faint")
        self.integrity_status.setWordWrap(True)
        integrity_row.addWidget(self.integrity_button)
        integrity_row.addWidget(self.integrity_status, 1)
        card.body.addLayout(integrity_row)
        card.body.addWidget(
            helper_label(
                "只读检查数据库、资产、delta、缩略图、sidecar/blob 与孤立文件；不会修改或删除任何数据"
            )
        )

        db_row = QHBoxLayout()
        db_row.setSpacing(8)
        self.backup_button = make_button("备份数据库…", "secondary")
        self.restore_button = make_button("恢复数据库…", "secondary")
        self.backup_button.clicked.connect(self._backup_database)
        self.restore_button.clicked.connect(self._restore_database)
        self.db_status = QLabel("")
        self.db_status.setObjectName("Faint")
        self.db_status.setWordWrap(True)
        db_row.addWidget(self.backup_button)
        db_row.addWidget(self.restore_button)
        db_row.addWidget(self.db_status, 1)
        card.body.addLayout(db_row)
        card.body.addWidget(
            helper_label(
                "只备份/恢复 manifest.sqlite3，不包含 WebP、缩略图或源文件；"
                "恢复前会自动备份当前清单，且要求备份与当前根目录一致"
            )
        )
        return card

    def _run_integrity(self) -> None:
        if self.main is None:
            return
        root = getattr(self.main, "root", "")
        if not root:
            self.integrity_status.setText("请先选择一个处理目录。")
            set_tone(self.integrity_status, "warning")
            return
        if not (vault_dir(root) / "manifest.sqlite3").is_file():
            self.integrity_status.setText("当前目录还没有 ImgVault 图库记录。")
            set_tone(self.integrity_status, "warning")
            return
        controller = self.main.controller
        if controller.busy:
            self.integrity_status.setText("当前已有任务在运行，请稍后再试。")
            set_tone(self.integrity_status, "warning")
            return
        if not controller.start_integrity_check(root):
            self.integrity_status.setText("无法开始完整性检查。")
            set_tone(self.integrity_status, "danger")
            return
        self.integrity_button.setEnabled(False)
        self.integrity_status.setText("正在检查完整性…")
        set_tone(self.integrity_status, "accent")

    def _backup_database(self) -> None:
        if self.main is None:
            return
        root = getattr(self.main, "root", "")
        if not root or not (vault_dir(root) / "manifest.sqlite3").is_file():
            self.db_status.setText("请先选择一个已有图库的目录。")
            set_tone(self.db_status, "warning")
            return
        controller = self.main.controller
        if controller.busy:
            self.db_status.setText("当前已有任务在运行，请稍后再试。")
            set_tone(self.db_status, "warning")
            return
        backup_dir = ensure_dir(vault_dir(root) / "backups")
        default = backup_dir / time.strftime("manifest-%Y%m%d-%H%M%S.sqlite3")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "保存数据库备份",
            str(default),
            "SQLite 数据库 (*.sqlite3 *.bak);;所有文件 (*)",
        )
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ".sqlite3"
        if os.path.exists(path):
            self.db_status.setText("目标文件已存在，请换一个文件名。")
            set_tone(self.db_status, "warning")
            QMessageBox.warning(self, "目标已存在", "请选择一个尚不存在的备份文件名。")
            return
        if not controller.start_backup_manifest(root, path):
            self.db_status.setText("无法开始备份。")
            set_tone(self.db_status, "danger")
            return
        self.backup_button.setEnabled(False)
        self.restore_button.setEnabled(False)
        self.db_status.setText("正在备份 manifest…")
        set_tone(self.db_status, "accent")

    def _restore_database(self) -> None:
        if self.main is None:
            return
        root = getattr(self.main, "root", "")
        if not root:
            self.db_status.setText("请先选择一个处理目录。")
            set_tone(self.db_status, "warning")
            return
        start = str(vault_dir(root) / "backups")
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择数据库备份",
            start,
            "SQLite 数据库 (*.sqlite3 *.bak);;所有文件 (*)",
        )
        if not path:
            return
        info = inspect_backup(path)
        if not info.ok:
            self.db_status.setText(f"备份不可用：{info.error}")
            set_tone(self.db_status, "danger")
            QMessageBox.warning(self, "备份不可用", info.error)
            return
        if os.path.normcase(os.path.abspath(info.root)) != os.path.normcase(
            os.path.abspath(root)
        ):
            message = (
                f"备份来自其他根目录：\n{info.root}\n\n"
                f"当前根目录：\n{root}\n\n"
                "请先将图库重定位到备份对应的根目录，或选择正确的备份。"
            )
            self.db_status.setText("备份与当前根目录不一致。")
            set_tone(self.db_status, "danger")
            QMessageBox.warning(self, "根目录不一致", message)
            return

        body = (
            f"备份文件：{info.path}\n"
            f"来源根目录：{info.root}\n"
            f"schema v{info.schema_version} · 运行 {info.run_count} · "
            f"源文件 {info.source_count} · 资产 {info.asset_count}\n"
            f"大小 {format_bytes(info.size)} · SHA-256 {info.sha256[:16]}…\n\n"
            "恢复会先自动备份当前 manifest，然后用该备份替换它。"
            "只替换数据库，不移动或删除 WebP、缩略图或源文件。"
            "恢复后建议运行完整性检查。"
        )
        dialog = ConfirmDialog(
            self,
            "恢复数据库",
            "确认用该备份替换当前 manifest？",
            body,
            confirm_text="确认恢复",
            checkbox_text="我已了解会替换当前 manifest，并接受自动安全备份",
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        controller = self.main.controller
        if controller.busy:
            self.db_status.setText("当前已有任务在运行，请稍后再试。")
            set_tone(self.db_status, "warning")
            return
        if not self.main._acquire_lock():
            return
        if not controller.start_restore_manifest(root, path, info.sha256):
            self.main._release_lock()
            self.db_status.setText("无法开始恢复。")
            set_tone(self.db_status, "danger")
            return
        self.backup_button.setEnabled(False)
        self.restore_button.setEnabled(False)
        self.db_status.setText("正在恢复 manifest…")
        set_tone(self.db_status, "accent")

    def _relocate_library(self) -> None:
        if self.main is None:
            return
        start = getattr(self.main, "root", "") or os.path.expanduser("~")
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        path = QFileDialog.getExistingDirectory(
            self, "选择移动后的图库根目录", start
        )
        if not path:
            return
        plan = plan_relocation(path)
        if not plan.ok:
            QMessageBox.warning(
                self,
                "无法重定位",
                "\n".join(plan.problems) or "目标目录不是有效的 ImgVault 图库。",
            )
            return

        warnings = "\n".join(plan.warnings)
        body = (
            f"旧根目录：{plan.old_root}\n"
            f"新根目录：{plan.new_root}\n\n"
            f"运行 {plan.run_count} 条 · 源文件 {plan.source_count} 条 · "
            f"资产 {plan.asset_count} 条\n"
            f"将更新源路径 {plan.rebase_sources} 条、缩略图/ICC 路径 "
            f"{plan.rebase_asset_paths} 条。\n"
            + (f"\n{warnings}\n" if warnings else "")
            + "\n执行前会自动备份 manifest。只修改数据库中的绝对路径，"
            "不移动/删除任何文件。\n"
            "仅适用于整个根目录一起移动；如果只移动了 compressed，请不要继续。"
        )
        dialog = ConfirmDialog(
            self,
            "重定位图库",
            "确认更新图库中的绝对路径？",
            body,
            confirm_text="确认重定位",
            checkbox_text="我已确认整个根目录已移动，并接受自动备份",
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        controller = self.main.controller
        if controller.busy:
            QMessageBox.warning(self, "正在运行", "当前已有任务，请稍后再试。")
            return
        if not controller.start_relocate_library(plan):
            QMessageBox.warning(self, "无法开始", "当前已有任务在运行。")
            return
        self.relocate_button.setEnabled(False)
        self.relocate_status.setText("正在重定位图库…")
        set_tone(self.relocate_status, "accent")

    def _logging_card(self) -> QWidget:
        card = Card()
        title = QLabel("运行与日志")
        title.setObjectName("SectionTitle")
        card.body.addWidget(title)
        row = QHBoxLayout()
        row.setSpacing(6)
        label = QLabel("日志级别")
        row.addWidget(label)
        row.addWidget(
            HelpIcon(
                "日志级别",
                "INFO 记录关键阶段与清理动作；DEBUG 额外记录细节，适合排查问题时临时开启。"
                "日志写入 %LOCALAPPDATA%\\ImgVault\\logs，单文件轮转 2 MB、保留 3 份。",
                popover=True,
            )
        )
        self.log_combo = QComboBox()
        self.log_combo.addItem("常规（INFO）", "INFO")
        self.log_combo.addItem("详细（DEBUG）", "DEBUG")
        row.addStretch(1)
        row.addWidget(self.log_combo)
        card.body.addLayout(row)
        card.body.addWidget(helper_label("例：INFO（默认）；DEBUG（排查异常时临时使用）"))
        hint = QLabel("每次运行的审计日志还会写入所选目录下的 compressed/.imgvault/logs。")
        hint.setObjectName("Faint")
        hint.setWordWrap(True)
        card.body.addWidget(hint)
        open_logs = make_button("打开应用日志目录", "secondary")
        open_logs.clicked.connect(lambda: open_in_explorer(str(log_directory())))
        card.body.addWidget(open_logs, 0, Qt.AlignmentFlag.AlignLeft)
        return card

    def _safety_card(self) -> QWidget:
        card = Card()
        title = QLabel("安全边界")
        title.setObjectName("SectionTitle")
        card.body.addWidget(title)
        points = (
            "成功与完全重复的源文件只会进入系统回收站；回收站失败时保留源文件并报告。",
            "失败原件在最终确认后移入 failed 目录，移动前后均校验 SHA-256。",
            "跳过项与未确认项完全不动；软件内没有永久删除源文件的入口。",
            "压缩与差异构建期间只读取源文件，不修改、不移动、不删除。",
            "所有库内资产在清理前都会重新验证；差异条目会递归验证底图与残差。",
        )
        for point in points:
            row = QHBoxLayout()
            dot = QLabel("—")
            dot.setObjectName("Faint")
            dot.setFixedWidth(16)
            text = QLabel(point)
            text.setObjectName("Muted")
            text.setWordWrap(True)
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(text, 1)
            card.body.addLayout(row)
        return card

    def _about_card(self) -> QWidget:
        card = Card()
        title = QLabel("关于")
        title.setObjectName("SectionTitle")
        card.body.addWidget(title)
        info = QLabel(
            f"{APP_TITLE} · v{APP_VERSION}\n"
            f"Python {platform.python_version()} · Qt/PySide6 · Pillow 图像编解码\n"
            f"库状态自包含于 compressed/.imgvault；输出为标准 WebP。"
        )
        info.setObjectName("Muted")
        info.setWordWrap(True)
        card.body.addWidget(info)
        return card

    # --------------------------------------------------------------- data
    def load_values(self) -> None:
        cfg = PipelineConfig()
        self.quality_spin.setValue(int(self._value("quality", cfg.quality, int)))
        self.method_combo.setCurrentIndex(
            max(0, min(6, int(self._value("method", cfg.method, int))))
        )
        self.similarity_spin.setValue(
            int(self._value("similarity", cfg.similarity_threshold, int))
        )
        self.delta_check.setChecked(self._value("delta_enabled", True, bool) is True)
        self.thumb_check.setChecked(
            self._value("thumbnails_enabled", True, bool) is True
        )
        self._sync_backfill_enabled()
        self.ratio_spin.setValue(
            int(round(float(self._value("delta_ratio", cfg.delta_ratio, float)) * 100))
        )
        self.min_saving_spin.setValue(
            int(self._value("delta_min_saving", cfg.delta_min_saving, int)) // 1024
        )
        self.workers_spin.setValue(
            int(self._value("workers", cfg.workers, int))
        )
        theme = str(self._value("theme", "dark", str))
        index = self.theme_combo.findData(theme)
        self.theme_combo.blockSignals(True)
        self.theme_combo.setCurrentIndex(max(0, index))
        self.theme_combo.blockSignals(False)
        level = str(self._value("log_level", "INFO", str))
        level_index = self.log_combo.findData(level)
        self.log_combo.setCurrentIndex(max(0, level_index))

    def _value(self, key: str, default, kind):
        raw = self.settings.value(key, default)
        try:
            if kind is bool:
                if isinstance(raw, bool):
                    return raw
                return str(raw).lower() in ("1", "true", "yes", "on")
            return kind(raw)
        except (TypeError, ValueError):
            return default

    def save_values(self) -> None:
        self.settings.setValue("quality", int(self.quality_spin.value()))
        self.settings.setValue("method", int(self.method_combo.currentData() or 4))
        self.settings.setValue("similarity", int(self.similarity_spin.value()))
        self.settings.setValue("delta_enabled", bool(self.delta_check.isChecked()))
        self.settings.setValue(
            "thumbnails_enabled", bool(self.thumb_check.isChecked())
        )
        self.settings.setValue("delta_ratio", self.ratio_spin.value() / 100.0)
        self.settings.setValue("delta_min_saving", int(self.min_saving_spin.value()) * 1024)
        self.settings.setValue("workers", int(self.workers_spin.value()))
        self.settings.setValue("theme", str(self.theme_combo.currentData()))
        self.settings.setValue("log_level", str(self.log_combo.currentData()))
        self.settings.sync()
        try:
            logging.getLogger().setLevel(str(self.log_combo.currentData()))
        except (TypeError, ValueError):
            pass
        self.save_status.setText("设置已保存，处理页选项已同步。")
        set_tone(self.save_status, "accent")
        self.settings_saved.emit()

    def _theme_preview(self) -> None:
        self.theme_changed.emit(str(self.theme_combo.currentData()))

    def set_theme(self, key: str) -> None:
        index = self.theme_combo.findData(key)
        if index >= 0 and index != self.theme_combo.currentIndex():
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(index)
            self.theme_combo.blockSignals(False)

    def _reset(self) -> None:
        cfg = PipelineConfig()
        self.quality_spin.setValue(cfg.quality)
        self.method_combo.setCurrentIndex(cfg.method)
        self.similarity_spin.setValue(cfg.similarity_threshold)
        self.delta_check.setChecked(True)
        self.thumb_check.setChecked(True)
        self._sync_backfill_enabled()
        self.ratio_spin.setValue(90)
        self.min_saving_spin.setValue(cfg.delta_min_saving // 1024)
        self.workers_spin.setValue(cfg.workers)
        self.log_combo.setCurrentIndex(0)
        self.theme_combo.setCurrentIndex(0)
        self.save_status.setText("已恢复界面默认值，点击“保存设置”生效。")
