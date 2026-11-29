from __future__ import annotations

import numpy as np
from PIL import Image
from PySide6.QtCore import QSettings, QSize, Qt
from PySide6.QtWidgets import QHeaderView, QLabel, QPushButton

from imgvault.config import PipelineConfig
from imgvault.core.models import AssetRow, GroupRow
from imgvault.core.pipeline import Pipeline
from imgvault.core.repository import Repository
from imgvault.paths import vault_dir
from imgvault.ui.controller import JobController
from imgvault.ui.main_window import MainWindow
from imgvault.ui.widgets import HelpIcon


def _config() -> PipelineConfig:
    return PipelineConfig(
        quality=95,
        method=2,
        similarity_threshold=8,
        delta_enabled=True,
        workers=1,
        delta_workers=1,
    ).clipped()


def _asset(
    asset_id: int,
    *,
    group_id: int | None = None,
    kind: str = "full",
    base_asset_id: int | None = None,
) -> AssetRow:
    return AssetRow(
        id=asset_id,
        run_id=1,
        kind=kind,
        rel_path=f"img/{asset_id}.webp",
        sidecar_rel_path=None,
        group_id=group_id,
        base_asset_id=base_asset_id,
        width=320,
        height=240,
        has_alpha=False,
        phash_hex="0" * 16,
        dhash_hex="0" * 16,
        pixel_hash=f"pixel-{asset_id}",
        base_pixel_hash="",
        file_sha256="",
        target_webp_size=1000,
        delta_blob=None,
        delta_sha256="",
        delta_size=100,
        icc_path=None,
        source_mtime_ns=0,
    )


def _main_window(tmp_path, qtbot) -> MainWindow:
    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    settings.setValue("theme", "dark")
    window = MainWindow(settings)
    qtbot.addWidget(window)
    return window


def test_controller_verify_emits_structured_payload(tmp_path, qtbot) -> None:
    root = tmp_path / "库"
    root.mkdir()
    Image.new("RGB", (320, 240), (180, 40, 60)).save(root / "photo.png", format="PNG")
    result = Pipeline(str(root), _config()).run()
    with Repository(str(vault_dir(root) / "manifest.sqlite3"), readonly=True) as repo:
        assets = repo.get_assets_for_run(result.run_id)

    controller = JobController()
    received: list[tuple[str, object]] = []
    controller.task_finished.connect(
        lambda op, payload: received.append((str(op), payload))
    )
    assert controller.start_verify(str(root), assets[0].id)
    qtbot.waitUntil(lambda: bool(received), timeout=15000)

    op, payload = received[0]
    assert op == "verify"
    assert isinstance(payload, dict)
    assert payload == {"ok": True, "code": ""}
    qtbot.waitUntil(lambda: not controller.busy, timeout=10000)
    controller.shutdown()


def test_library_table_columns_are_resizable(tmp_path, qtbot) -> None:
    window = _main_window(tmp_path, qtbot)
    header = window.library_page.table.horizontalHeader()
    for column in range(header.count()):
        assert header.sectionResizeMode(column) == QHeaderView.ResizeMode.Interactive
    window.close()


def test_group_page_preview_strip_selection_and_lightbox(tmp_path, qtbot, monkeypatch) -> None:
    import imgvault.ui.groups_page as groups_module
    from imgvault.ui.groups_page import _GroupCard
    from imgvault.ui.lightbox import LightboxDialog

    window = _main_window(tmp_path, qtbot)
    assets = {1: _asset(1, group_id=7)}
    for asset_id in range(2, 7):
        kind = "delta" if asset_id in (2, 3) else "full"
        assets[asset_id] = _asset(
            asset_id,
            group_id=7,
            kind=kind,
            base_asset_id=1 if kind == "delta" else None,
        )
    group = GroupRow(
        id=7,
        run_id=1,
        base_asset_id=1,
        member_count=6,
        hamming_max=4,
        estimated_savings=4096,
        ignored=False,
    )

    page = window.groups_page
    page.set_data([group], assets)
    card = page.list_layout.itemAt(0).widget()
    assert isinstance(card, _GroupCard)
    assert len(card.thumbs) == 6
    assert card.selected_id == 1
    assert card.thumbs[1].property("selected") == "true"
    assert card.thumbs[2].property("selected") == "false"

    def button(label_start: str) -> QPushButton | None:
        for candidate in page.content.findChildren(QPushButton):
            if candidate.text().startswith(label_start):
                return candidate
        return None

    expand = button("展开差异")
    assert expand is not None
    assert "（2）" in expand.text()

    detail_before = card.detail_fields["像素哈希"].text()
    card.select(3)
    assert card.selected_id == 3
    assert card.thumbs[3].property("selected") == "true"
    assert card.thumbs[1].property("selected") == "false"
    assert "3 / 6" in card.caption.text()
    assert card.detail_fields["残差"].text() != "—"
    assert card.detail_fields["差异底图"].text() == "#1"
    assert card.detail_fields["像素哈希"].text() != detail_before
    assert page._selection[7] == 3

    captured: dict = {}

    class FakeLightbox:
        def __init__(self, parent, items, index=0) -> None:
            captured["items"] = list(items)
            captured["index"] = index
            self.index = len(items) - 1

        def exec(self) -> int:
            return 0

    monkeypatch.setattr(groups_module, "LightboxDialog", FakeLightbox)
    card._open_lightbox()
    assert len(captured["items"]) == 6
    assert captured["index"] == 2
    assert captured["items"][0].title == "img/1.webp"
    assert "底图" in captured["items"][0].subtitle
    assert card.selected_id == 6

    window.close()


def test_lightbox_navigation_and_aspect(tmp_path, qtbot) -> None:
    from PySide6.QtGui import QPixmap
    from PySide6.QtTest import QTest

    from imgvault.ui.lightbox import LightboxDialog, LightboxItem

    wide = tmp_path / "wide.png"
    tall = tmp_path / "tall.png"
    Image.new("RGB", (400, 100), (30, 120, 160)).save(wide, format="PNG")
    Image.new("RGB", (100, 400), (160, 90, 40)).save(tall, format="PNG")

    items = [
        LightboxItem("第一张", "底图", str(wide), "备注一"),
        LightboxItem("第二张", "差异", str(tall), "备注二"),
    ]
    dialog = LightboxDialog(None, items, 0)
    qtbot.addWidget(dialog)
    dialog.resize(900, 700)
    dialog.show()
    qtbot.waitExposed(dialog, timeout=5000)

    assert dialog.counter_label.text() == "1 / 2"
    assert dialog.title_label.text() == "第一张"
    assert not dialog.image_label.pixmap().isNull()
    ratio = dialog.image_label.pixmap().width() / dialog.image_label.pixmap().height()
    assert abs(ratio - 4.0) / 4.0 < 0.1

    dialog.next()
    assert dialog.counter_label.text() == "2 / 2"
    assert dialog.title_label.text() == "第二张"
    ratio = dialog.image_label.pixmap().width() / dialog.image_label.pixmap().height()
    assert abs(ratio - 0.25) / 0.25 < 0.1

    dialog.previous()
    assert dialog.counter_label.text() == "1 / 2"

    QTest.keyClick(dialog, Qt.Key.Key_Right)
    assert dialog.counter_label.text() == "2 / 2"
    QTest.keyClick(dialog, Qt.Key.Key_Left)
    assert dialog.counter_label.text() == "1 / 2"
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.result() == 0
    dialog.close()


def test_library_thumbnail_keeps_aspect_ratio(tmp_path, qtbot) -> None:
    from PySide6.QtGui import QColor, QPixmap, QPixmapCache

    from imgvault.ui.models import SourceTableModel
    from imgvault.ui.widgets import ThumbnailCache, fit_pixmap

    window = _main_window(tmp_path, qtbot)
    page = window.library_page
    model = page.model
    box = SourceTableModel.THUMB_BOX
    size = page.thumbs.size

    wide = tmp_path / "wide.png"
    tall = tmp_path / "tall.png"
    Image.new("RGB", (400, 100), (30, 120, 160)).save(wide, format="PNG")
    Image.new("RGB", (100, 400), (160, 90, 40)).save(tall, format="PNG")

    def cache(path, width, height):
        pix = QPixmap(width, height)
        pix.fill(QColor("#38d6a4"))
        thumb = pix.scaled(
            QSize(size, size),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        QPixmapCache.insert(ThumbnailCache._key(str(path), size), thumb)
        return thumb

    accounts = (cache(wide, 400, 100), cache(tall, 100, 400))
    for pix, source_ratio in ((accounts[0], 4.0), (accounts[1], 0.25)):
        fitted = fit_pixmap(pix, box)
        ratio = fitted.width() / fitted.height()
        assert abs(ratio - source_ratio) / source_ratio < 0.1
        assert fitted.width() <= box.width() and fitted.height() <= box.height()

    from imgvault.core.models import SourceRow

    def row(asset_id: int, path, rel: str) -> SourceRow:
        return SourceRow(
            id=asset_id,
            run_id=1,
            abs_path=str(path),
            rel_path=rel,
            ext=".png",
            size=10,
            mtime_ns=0,
            sha256="",
            status="success",
            reason_code="",
            reason_detail="",
            asset_id=asset_id,
            cleanup_state="pending",
            cleanup_detail="",
            thumb_path=str(path),
        )

    model.set_rows([row(1, wide, "wide.png"), row(2, tall, "tall.png")])
    for index, source_ratio in ((0, 4.0), (1, 0.25)):
        icon = model.data(model.index(index, 0), Qt.ItemDataRole.DecorationRole)
        assert icon is not None
        pix = icon.pixmap(box)
        ratio = pix.width() / pix.height() if pix.height() else 0
        assert abs(ratio - source_ratio) / source_ratio < 0.1
        assert pix.width() <= box.width() and pix.height() <= box.height()
    window.close()


def test_helper_text_and_popovers_present(tmp_path, qtbot) -> None:
    window = _main_window(tmp_path, qtbot)
    settings = window.settings_page
    helpers = [
        label.text()
        for label in settings.findChildren(QLabel)
        if label.objectName() == "HelperText"
    ]
    assert any("95" in text for text in helpers)
    assert any("90%" in text for text in helpers)
    icons = settings.findChildren(HelpIcon)
    assert len(icons) >= 8
    popovers = [icon for icon in icons if icon.toolTip().startswith("点击查看")]
    assert len(popovers) >= 3

    from PySide6.QtTest import QTest

    target = popovers[0]
    QTest.mouseClick(target, Qt.MouseButton.LeftButton)
    qtbot.wait(20)
    assert target._popover is not None
    assert target._popover.isVisible()
    target._popover.hide()
    assert settings.relocate_button.text().startswith("重定位")
    assert settings.integrity_button.text().startswith("完整性检查")
    assert settings.backup_button.text().startswith("备份数据库")
    assert settings.restore_button.text().startswith("恢复数据库")
    assert window.process_page.resume_button.text().startswith("继续上次处理")
    window.close()