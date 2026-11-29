from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import QLockFile, QSettings, Qt, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from imgvault import APP_TITLE, APP_VERSION, ORG_NAME
from imgvault.core.cleanup import plan_cleanup
from imgvault.core.models import AssetRow, SourceRow
from imgvault.core.repository import Repository
from imgvault.core.resume import plan_resume
from imgvault.paths import (
    compressed_root,
    ensure_dir,
    format_bytes,
    is_drive_root,
    vault_dir,
)
from imgvault.ui.controller import JobController
from imgvault.ui.dialogs import CleanupDialog, DriveRootDialog, TypedConfirmDialog
from imgvault.ui.groups_page import GroupPage
from imgvault.ui.history_page import HistoryPage
from imgvault.ui.issues_page import IssuesPage
from imgvault.ui.library_page import LibraryPage
from imgvault.ui.process_page import ProcessPage
from imgvault.ui.settings_page import SettingsPage
from imgvault.ui.theme import apply_theme as apply_app_theme
from imgvault.ui.widgets import make_button, open_in_explorer, set_tone, short_path

PAGE_META = {
    "process": ("处理", "选择目录，压缩为 WebP，并在确认后安全清理源文件"),
    "library": ("图片库", "浏览本次运行的图片，验证还原、导出或展开差异存储"),
    "groups": ("相似分组", "审查 pHash / dHash 相似组与差异存储收益"),
    "issues": ("失败与跳过", "查看失败、跳过原因及最终清理状态"),
    "history": ("历史", "查看当前目录的运行记录、参数快照与节省统计"),
    "settings": ("设置", "外观、默认参数与安全边界"),
}


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self.settings = settings or QSettings(ORG_NAME, "ImgVault")
        self.controller = JobController(self)
        self.root = ""
        self.current_run_id: int | None = None
        self.theme_key = str(self.settings.value("theme", "dark"))
        self._lock: QLockFile | None = None
        self._cancelable = False
        self._nav_buttons: dict[int, str] = {}
        self._build_ui()
        self._connect()
        self._restore()
        self._refresh_theme_button()
        logging.getLogger("imgvault.ui").info("主窗口已创建")

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(1120, 720)
        central = QWidget()
        central.setObjectName("Root")
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(26, 22, 26, 22)
        content_layout.setSpacing(16)

        header = QHBoxLayout()
        header.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.header_title = QLabel(PAGE_META["process"][0])
        self.header_title.setObjectName("HeaderTitle")
        self.header_subtitle = QLabel(PAGE_META["process"][1])
        self.header_subtitle.setObjectName("HeaderSubtitle")
        titles.addWidget(self.header_title)
        titles.addWidget(self.header_subtitle)
        header.addLayout(titles, 1)
        self.status_chip = QLabel("未选择目录")
        self.status_chip.setObjectName("StatusChip")
        header.addWidget(self.status_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self.theme_button = make_button("浅色主题", "ghost")
        self.theme_button.setToolTip("切换深色 / 浅色主题")
        self.theme_button.clicked.connect(self._toggle_theme)
        header.addWidget(self.theme_button, 0, Qt.AlignmentFlag.AlignVCenter)
        content_layout.addLayout(header)

        self.stack = QStackedWidget()
        self.process_page = ProcessPage(self.settings)
        self.library_page = LibraryPage(self)
        self.groups_page = GroupPage(self)
        self.issues_page = IssuesPage(self)
        self.history_page = HistoryPage(self)
        self.settings_page = SettingsPage(self.settings, self)
        for page in (
            self.process_page,
            self.library_page,
            self.groups_page,
            self.issues_page,
            self.history_page,
            self.settings_page,
        ):
            self.stack.addWidget(page)
        content_layout.addWidget(self.stack, 1)
        root.addWidget(content, 1)

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(236)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 22, 16, 18)
        layout.setSpacing(10)

        logo_row = QHBoxLayout()
        logo_row.setSpacing(10)
        mark = QLabel("IV")
        mark.setObjectName("LogoMark")
        mark.setFixedSize(42, 42)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        names = QVBoxLayout()
        names.setSpacing(0)
        title = QLabel("ImgVault")
        title.setObjectName("LogoTitle")
        sub = QLabel("图片压缩 · 差异存储")
        sub.setObjectName("LogoSub")
        names.addWidget(title)
        names.addWidget(sub)
        logo_row.addWidget(mark)
        logo_row.addLayout(names, 1)
        layout.addLayout(logo_row)
        layout.addSpacing(16)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        pages = (
            ("process", "处理"),
            ("library", "图片库"),
            ("groups", "相似分组"),
            ("issues", "失败与跳过"),
            ("history", "历史"),
            ("settings", "设置"),
        )
        for index, (key, label) in enumerate(pages):
            button = QPushButton(label)
            button.setObjectName("NavButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(38)
            self.nav_group.addButton(button, index)
            self._nav_buttons[index] = key
            layout.addWidget(button)
        layout.addStretch(1)

        vault = QFrame()
        vault.setObjectName("VaultCard")
        vault_layout = QVBoxLayout(vault)
        vault_layout.setContentsMargins(12, 11, 12, 11)
        vault_layout.setSpacing(3)
        caption = QLabel("当前目录")
        caption.setObjectName("VaultLabel")
        self.vault_name = QLabel("尚未选择")
        self.vault_name.setObjectName("VaultRoot")
        self.vault_name.setWordWrap(True)
        self.vault_path = QLabel("拖入或选择一个目录开始")
        self.vault_path.setObjectName("VaultHint")
        self.vault_path.setWordWrap(True)
        self.vault_hint = QLabel("压缩输出位于 compressed/")
        self.vault_hint.setObjectName("VaultHint")
        self.vault_hint.setWordWrap(True)
        vault_layout.addWidget(caption)
        vault_layout.addWidget(self.vault_name)
        vault_layout.addWidget(self.vault_path)
        vault_layout.addSpacing(4)
        vault_layout.addWidget(self.vault_hint)
        layout.addWidget(vault)

        safety = QLabel("仅回收站 · 无永久删除")
        safety.setObjectName("VaultHint")
        safety.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version = QLabel(f"v{APP_VERSION}")
        version.setObjectName("VaultHint")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(safety)
        layout.addWidget(version)
        return sidebar

    def _connect(self) -> None:
        self.nav_group.idClicked.connect(self._nav_clicked)
        self.process_page.root_changed.connect(self._root_changed)
        self.process_page.scan_requested.connect(self._start_scan)
        self.process_page.start_requested.connect(self._start_pipeline)
        self.process_page.resume_requested.connect(self._resume_pipeline)
        self.process_page.cancel_requested.connect(self._cancel_job)
        self.process_page.cleanup_requested.connect(self._start_cleanup)
        self.process_page.open_output_requested.connect(self._open_output)
        self.settings_page.theme_changed.connect(self._set_theme)
        self.settings_page.settings_saved.connect(self.process_page.reload_settings)

        self.controller.scan_finished.connect(self._on_scan_finished)
        self.controller.pipeline_finished.connect(self._on_pipeline_finished)
        self.controller.pipeline_failed.connect(self._on_pipeline_failed)
        self.controller.cleanup_finished.connect(self._on_cleanup_finished)
        self.controller.cleanup_failed.connect(self._on_cleanup_failed)
        self.controller.progress.connect(self._on_progress)
        self.controller.log.connect(self.process_page.append_log)
        self.controller.task_failed.connect(self._on_task_failed)
        self.controller.busy_changed.connect(self._on_busy_changed)

        refresh_action = QAction("刷新", self)
        refresh_action.setShortcut(QKeySequence("F5"))
        refresh_action.triggered.connect(self.refresh_views)
        self.addAction(refresh_action)

        open_action = QAction("选择目录", self)
        open_action.setShortcut(QKeySequence("Ctrl+O"))
        open_action.triggered.connect(self._choose_root)
        self.addAction(open_action)

        self.setAcceptDrops(True)

    def _restore(self) -> None:
        geometry = self.settings.value("window_geometry")
        if geometry is not None:
            try:
                self.restoreGeometry(geometry)
            except (TypeError, ValueError):
                pass
        self.nav_group.button(0).setChecked(True)
        last_root = str(self.settings.value("last_root", "") or "")
        if last_root and os.path.isdir(last_root):
            self.set_root(last_root, persist=False)
        else:
            self._show_empty_state()
        self._set_theme(self.theme_key, persist=False)

    # ----------------------------------------------------------- navigation
    def _nav_clicked(self, index: int) -> None:
        key = self._nav_buttons.get(index, "process")
        self.stack.setCurrentIndex(index)
        title, subtitle = PAGE_META.get(key, ("", ""))
        self.header_title.setText(title)
        self.header_subtitle.setText(subtitle)
        if key in ("library", "groups", "issues", "history"):
            self.refresh_views()

    def _show_page(self, key: str) -> None:
        for index, page_key in self._nav_buttons.items():
            if page_key == key:
                self.nav_group.button(index).setChecked(True)
                self._nav_clicked(index)
                return

    # ---------------------------------------------------------------- root
    def _choose_root(self) -> None:
        path = self.process_page.choose_root()
        if path:
            self._show_page("process")
            self.set_root(path)

    def _root_changed(self, path: str) -> None:
        self.set_root(path)

    def set_root(self, path: str, *, persist: bool = True) -> None:
        raw = os.path.abspath(os.fspath(path))
        if not os.path.isdir(raw):
            QMessageBox.warning(self, "目录不可用", f"目录不存在或不可访问：\n{raw}")
            return
        self.root = raw
        self.process_page.set_root(raw)
        if persist:
            self.settings.setValue("last_root", raw)
            self.settings.sync()
        self._set_vault_card()
        self.refresh_views()

    def _set_vault_card(self) -> None:
        if not self.root:
            self.vault_name.setText("尚未选择")
            self.vault_path.setText("拖入或选择一个目录开始")
            self.vault_hint.setText("压缩输出位于 compressed/")
            return
        root_path = Path(self.root)
        name = root_path.name or root_path.drive or self.root
        self.vault_name.setText(name)
        self.vault_path.setText(short_path(self.root, 34))
        self.vault_path.setToolTip(self.root)
        self.setWindowTitle(f"{APP_TITLE} — {name}")

    # --------------------------------------------------------------- theme
    def _refresh_theme_button(self) -> None:
        self.theme_button.setText("浅色主题" if self.theme_key == "dark" else "深色主题")

    def _toggle_theme(self) -> None:
        self._set_theme("light" if self.theme_key == "dark" else "dark")

    def _set_theme(self, key: str, *, persist: bool = True) -> None:
        if key not in ("dark", "light"):
            key = "dark"
        app = QApplication.instance()
        if app is not None:
            apply_app_theme(app, key)
        self.theme_key = key
        if persist:
            self.settings.setValue("theme", key)
            self.settings.sync()
        self._refresh_theme_button()
        self.settings_page.set_theme(key)

    # --------------------------------------------------------------- state
    def _set_status(self, text: str, tone: str = "") -> None:
        self.status_chip.setText(text)
        set_tone(self.status_chip, tone)

    def _show_empty_state(self) -> None:
        self.process_page.reset_run_view()
        self.library_page.set_data([], {})
        self.groups_page.set_data([], {})
        self.issues_page.set_data([], {})
        self.history_page.set_data([], self.root)
        self.process_page.set_resume_available(None)
        self.current_run_id = None
        if not self.root:
            self._set_status("未选择目录")
            self.setWindowTitle(APP_TITLE)
        else:
            self._set_status("库为空")
            self._set_vault_card()
            self.vault_hint.setText("尚未运行处理")

    def _db_path(self) -> Path:
        return vault_dir(self.root) / "manifest.sqlite3"

    def _snapshot(self) -> dict | None:
        if not self.root:
            return None
        db_path = self._db_path()
        if not db_path.is_file():
            return None
        with Repository(str(db_path), readonly=True) as repo:
            run_id = repo.latest_run(self.root)
            if run_id is None:
                return None
            run = repo.get_run(run_id)
            stats = repo.stats_for_run(run_id)
            sources = repo.get_sources_for_run(run_id)
            assets = repo.get_assets_for_run(run_id)
            groups = [group for group in repo.get_groups(self.root) if group.run_id == run_id]
            pending = repo.pending_cleanup_count(run_id)
            runs = repo.run_summaries(self.root)
        return {
            "run_id": run_id,
            "run": run,
            "stats": stats,
            "sources": sources,
            "assets": assets,
            "groups": groups,
            "pending": pending,
            "runs": runs,
        }

    def refresh_views(self) -> None:
        if not self.root:
            self._show_empty_state()
            return
        if self.controller.busy and self.controller.current_kind in (
            "pipeline",
            "cleanup",
            "relocate",
            "restore",
        ):
            return
        try:
            snapshot = self._snapshot()
        except Exception as exc:
            logging.getLogger("imgvault.ui").exception("读取库状态失败")
            self._set_status("读取失败", "danger")
            self.status_chip.setToolTip(repr(exc))
            return
        if snapshot is None:
            self._show_empty_state()
            return
        self.current_run_id = int(snapshot["run_id"])
        stats = snapshot["stats"]
        run = snapshot["run"] or {}
        pending = int(snapshot["pending"])
        sources: list[SourceRow] = snapshot["sources"]
        assets: list[AssetRow] = snapshot["assets"]
        groups = snapshot["groups"]
        assets_by_id = {asset.id: asset for asset in assets}

        try:
            resume = plan_resume(self.root, self.current_run_id)
        except Exception:
            resume = None
        self.process_page.set_resume_available(resume)

        self.process_page.apply_stats(stats, pending)
        self.library_page.set_data(sources, stats)
        self.issues_page.set_data(sources, stats)
        self.groups_page.set_data(groups, assets_by_id)
        self.history_page.set_data(snapshot["runs"], self.root)
        self._set_vault_card()

        status = str(run.get("status") or "")
        if pending:
            self._set_status(f"待清理 {pending:,}", "warning")
        elif status in ("error", "interrupted"):
            self._set_status("上次运行中断", "danger")
        elif status == "running":
            self._set_status("上次运行未完成", "warning")
        elif status == "cancelled":
            self._set_status("已取消", "warning")
        else:
            self._set_status("已就绪", "active")
        self.status_chip.setToolTip(
            f"运行 #{self.current_run_id} · {status or '—'}\n{self.root}"
        )
        total = int(stats.get("total") or 0)
        saved = int(stats.get("saved_bytes") or 0)
        self.vault_hint.setText(
            f"{total:,} 张 · 节省 {format_bytes(saved)}"
            if total
            else "本次运行没有图片"
        )

    def read_asset(self, asset_id: int) -> AssetRow | None:
        if not self.root:
            return None
        db_path = self._db_path()
        if not db_path.is_file():
            return None
        try:
            with Repository(str(db_path), readonly=True) as repo:
                return repo.get_asset(asset_id)
        except Exception:
            logging.getLogger("imgvault.ui").exception("读取资产失败")
            return None

    # ------------------------------------------------------------ operations
    def _start_scan(self, root: str) -> None:
        if self.controller.busy:
            QMessageBox.information(self, "正在运行", "当前已有任务，请等待完成或取消。")
            return
        if not root or not os.path.isdir(root):
            QMessageBox.warning(self, "目录不可用", "请选择存在的目录。")
            return
        self._cancelable = False
        self.process_page.scan_info.setText("正在只读扫描，请稍候…")
        self._set_status("正在扫描", "active")
        if not self.controller.start_scan(root, self.process_page.config()):
            QMessageBox.warning(self, "无法开始", "当前已有任务在运行。")

    def _start_pipeline(self) -> None:
        if self.controller.busy:
            return
        root = self.root
        if not root or not os.path.isdir(root):
            QMessageBox.warning(self, "目录不可用", "请选择存在的目录。")
            return
        from imgvault import VAULT_DIRNAME

        if VAULT_DIRNAME in [part.lower() for part in Path(root).parts]:
            QMessageBox.warning(self, "目录不可用", "不能把 .imgvault 内部目录作为处理根目录。")
            return
        allow_drive_root = False
        if is_drive_root(root):
            if not self.process_page.has_scan_for(root):
                QMessageBox.information(
                    self,
                    "请先预扫描",
                    "处理盘符根目录前必须先预扫描，确认可处理图片数量、大小与排除项。",
                )
                return
            dialog = DriveRootDialog(self, root, self.process_page.last_scan())
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            allow_drive_root = True
        if not self._acquire_lock():
            return
        self._cancelable = True
        ok = self.controller.start_pipeline(
            root, self.process_page.config(), allow_drive_root
        )
        if not ok:
            self._release_lock()
            self._cancelable = False
            QMessageBox.warning(self, "无法开始", "当前已有任务在运行。")
            return
        self.process_page.start_run_ui()
        self.process_page.append_separator("开始处理")
        self.process_page.append_log(f"根目录：{root}")
        cfg = self.process_page.config()
        self.process_page.append_log(
            f"质量 q{cfg.quality} · method {cfg.method} · 相似阈值 {cfg.similarity_threshold}"
            f" · 并发 {cfg.workers} · 差异存储 {'开启' if cfg.delta_enabled else '关闭'}"
        )
        if allow_drive_root:
            self.process_page.append_log("已确认盘符根目录保护与排除规则。")
        self._set_status("正在处理", "active")

    def _resume_pipeline(self) -> None:
        if self.controller.busy:
            return
        root = self.root
        if not root or not os.path.isdir(root):
            QMessageBox.warning(self, "目录不可用", "请选择存在的目录。")
            return
        plan = plan_resume(root)
        if not plan.ok:
            QMessageBox.information(
                self,
                "无法继续处理",
                "\n".join(plan.problems) or "当前运行没有可续跑的未完成项。",
            )
            self.refresh_views()
            return
        warnings = "\n".join(plan.warnings)
        body = (
            f"运行 #{plan.run_id} · 未完成 {plan.pending_count} 张\n"
            f"已完成 {plan.completed_count} 张 · 失败 {plan.failed_count} 张"
            f" · 跳过 {plan.skipped_count} 张\n\n"
            "续跑前会重新验证已完成资产；验证失败的项目会重新处理。"
            "不会重新压缩已验证通过的图片，也不会新建运行记录。"
            "处理参数沿用原运行快照。\n"
            + (f"\n{warnings}\n" if warnings else "")
        )
        drive_root = is_drive_root(root)
        dialog = ConfirmDialog(
            self,
            "继续上次处理",
            "确认从未完成的图片继续？",
            body,
            confirm_text="继续处理",
            checkbox_text="我已了解将先验证已完成资产，并只处理未完成项",
            phrase=root if drive_root else None,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        if not self._acquire_lock():
            return
        if not self.controller.start_resume_pipeline(
            root,
            int(plan.run_id),
            self.process_page.config(),
            allow_drive_root=drive_root,
        ):
            self._release_lock()
            QMessageBox.warning(self, "无法开始", "当前已有任务在运行。")
            return
        self._cancelable = True
        self.process_page.start_run_ui()
        self.process_page.append_separator("继续上次处理")
        self.process_page.append_log(
            f"运行 #{plan.run_id}：未完成 {plan.pending_count} 张，"
            f"已完成 {plan.completed_count} 张。"
        )
        self.process_page.append_log("续跑前会验证已完成资产；参数沿用原运行快照。")
        self._set_status("正在续跑", "active")

    def _cancel_job(self) -> None:
        if not self.controller.busy:
            return
        self.controller.cancel()
        self.process_page.set_cancelling()
        self.process_page.append_log("已请求取消：当前图片处理完后停止。")
        self._set_status("正在取消", "warning")

    def _start_cleanup(self) -> None:
        if self.controller.busy or not self.root:
            return
        if self.current_run_id is None:
            snapshot = None
            try:
                snapshot = self._snapshot()
            except Exception:
                snapshot = None
            if snapshot is None:
                QMessageBox.information(self, "没有运行", "当前目录还没有可清理的运行记录。")
                return
            self.current_run_id = int(snapshot["run_id"])
        plan = None
        candidates: list[SourceRow] = []
        try:
            with Repository(str(self._db_path()), readonly=True) as repo:
                plan = plan_cleanup(
                    repo, self.current_run_id, compressed_root(self.root)
                )
                candidates = repo.cleanup_candidates(self.current_run_id)
        except Exception as exc:
            QMessageBox.critical(self, "无法读取清理计划", repr(exc))
            return
        if plan is None or (plan.trash_count + plan.move_count + plan.keep_count) == 0:
            QMessageBox.information(self, "没有待清理项", "本次运行没有需要处理的源文件。")
            return
        trash_samples = [s for s in candidates if s.status in ("success", "alias")]
        move_samples = [s for s in candidates if s.status == "failed"]
        dialog = CleanupDialog(
            self,
            plan,
            trash_samples,
            move_samples,
            drive_root=is_drive_root(self.root),
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        if is_drive_root(self.root):
            second = TypedConfirmDialog(
                self,
                "再次确认根目录清理",
                "这是盘符根目录，请再次确认",
                "即将把成功源文件送入回收站，并把失败原件移动到 failed 目录。"
                "任何一项验证失败都会保留源文件。",
                self.root,
                "确认清理根目录",
            )
            if second.exec() != second.DialogCode.Accepted:
                return
        if not self._acquire_lock():
            return
        self._cancelable = True
        if not self.controller.start_cleanup(self.root, self.current_run_id):
            self._release_lock()
            self._cancelable = False
            QMessageBox.warning(self, "无法开始清理", "当前已有任务在运行。")
            return
        self.process_page.set_cleanup_running(True)
        self.process_page.append_separator("开始清理源文件")
        self.process_page.update_progress(
            "cleanup",
            0,
            plan.trash_count + plan.move_count + plan.keep_count,
            "正在逐项复核源文件与库内资产…",
        )
        self._set_status("正在清理", "warning")

    def _open_output(self) -> None:
        if not self.root:
            return
        target = compressed_root(self.root)
        if not target.is_dir():
            QMessageBox.information(self, "输出目录不存在", "尚未生成 compressed 目录。")
            return
        if not open_in_explorer(str(target)):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    # ---------------------------------------------------------------- lock
    def _acquire_lock(self) -> bool:
        if not self.root:
            return False
        try:
            ensure_dir(vault_dir(self.root))
        except OSError as exc:
            QMessageBox.critical(self, "无法创建状态目录", str(exc))
            return False
        lock = QLockFile(str(vault_dir(self.root) / "app.lock"))
        lock.setStaleLockTime(60_000)
        if lock.tryLock(0):
            self._lock = lock
            return True
        if not lock.isLockedByAnotherProcess():
            lock.removeStaleLockFile()
            if lock.tryLock(0):
                self._lock = lock
                return True
        self._lock = None
        QMessageBox.warning(
            self,
            "目录正在被占用",
            "另一个 ImgVault 实例正在处理这个目录。\n"
            "请等待它完成，或关闭该实例后再试。",
        )
        return False

    def _release_lock(self) -> None:
        if self._lock is not None:
            try:
                self._lock.unlock()
            except Exception:
                pass
            self._lock = None

    # ------------------------------------------------------------- signals
    def _on_busy_changed(self, busy: bool) -> None:
        self.process_page.set_busy(
            busy,
            cancellable=busy and self._cancelable,
        )
        if busy:
            return
        self._cancelable = False
        self.process_page.reset_cancel_text()
        self.process_page.set_cleanup_running(False)
        self._release_lock()
        self.refresh_views()

    def _on_progress(self, phase: str, done: int, total: int, message: str) -> None:
        self.process_page.update_progress(phase, done, total, message)

    def _on_scan_finished(self, payload: object) -> None:
        data = payload if isinstance(payload, dict) else {}
        summary = data.get("summary")
        if summary is None:
            return
        if data.get("cancelled"):
            self.process_page.scan_info.setText("扫描已取消。")
            return
        self.process_page.set_scan_summary(summary)
        self.process_page.append_log(
            f"预扫描完成：{len(summary.items):,} 张图片"
            f" · {format_bytes(summary.total_bytes)}"
        )
        self._set_status("扫描完成", "active")

    def _on_pipeline_finished(self, result: object) -> None:
        from imgvault.core.models import PipelineResult

        if not isinstance(result, PipelineResult):
            return
        self.process_page.apply_result(result)
        if result.errors:
            detail = "\n".join(result.errors[:6])
            QMessageBox.warning(
                self,
                "处理完成，但有错误",
                f"共记录 {len(result.errors)} 个问题：\n{detail}",
            )

    def _on_pipeline_failed(self, code: str, detail: str) -> None:
        self.process_page.append_log(f"处理失败：{code} {detail}")
        if code == "drive_root_requires_confirmation":
            QMessageBox.warning(self, "需要确认", "盘符根目录需要显式确认后才能处理。")
        else:
            QMessageBox.critical(self, "处理失败", f"{code}\n{detail}")
        self._set_status("处理失败", "danger")

    def _on_cleanup_finished(self, summary: object) -> None:
        trashed = getattr(summary, "trashed", 0)
        moved = getattr(summary, "moved_failed", 0)
        errors = list(getattr(summary, "errors", []) or [])
        self.process_page.append_separator("清理结束")
        self.process_page.append_log(
            f"回收站 {trashed} 个 · 移入 failed {moved} 个"
            + (f" · 错误 {len(errors)} 个" if errors else "")
        )
        for error in errors[:20]:
            self.process_page.append_log(f"清理错误：{error}")
        if errors:
            QMessageBox.warning(
                self,
                "清理完成，但有项被保留",
                f"已回收 {trashed} 个源文件，移动 {moved} 个失败原件。\n"
                f"{len(errors)} 项因校验或回收站问题被保留：\n"
                + "\n".join(errors[:8]),
            )
        else:
            QMessageBox.information(
                self,
                "清理完成",
                f"已回收 {trashed} 个源文件，移动 {moved} 个失败原件。\n"
                "跳过项与无法验证的项目均未改动。",
            )

    def _on_cleanup_failed(self, code: str, detail: str) -> None:
        self.process_page.append_log(f"清理失败：{code} {detail}")
        QMessageBox.critical(self, "清理失败", f"{code}\n{detail}")

    def _on_task_failed(self, op: str, detail: str) -> None:
        if op in ("verify", "export", "materialize", "remove", "group_materialize", "group_ignore", "thumb_backfill", "relocate", "integrity", "backup", "restore"):
            return
        self.process_page.append_log(f"任务失败：{op} {detail}")
        self._set_status("任务失败", "danger")

    # ------------------------------------------------------------- drag/drop
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self.controller.busy:
            event.ignore()
            return
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and os.path.isdir(url.toLocalFile()):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            if url.isLocalFile() and os.path.isdir(url.toLocalFile()):
                self._show_page("process")
                self.set_root(url.toLocalFile())
                event.acceptProposedAction()
                return
        event.ignore()

    # --------------------------------------------------------------- close
    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self.controller.busy:
            answer = QMessageBox.question(
                self,
                "任务仍在运行",
                "当前任务仍在运行。取消并退出吗？\n"
                "取消会在当前图片处理完后停止，已完成的输出会保留。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.controller.cancel()
            if not self.controller.shutdown(5000):
                QMessageBox.warning(
                    self,
                    "仍在结束",
                    "当前图片仍在处理，暂时无法安全退出。请稍后再试。",
                )
                event.ignore()
                return
        self._release_lock()
        self.settings.setValue("window_geometry", self.saveGeometry())
        self.settings.setValue("last_root", self.root)
        self.settings.sync()
        event.accept()
