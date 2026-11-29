from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings, QThreadPool

from imgvault.config import PipelineConfig
from imgvault.core.pipeline import Pipeline
from imgvault.ui.main_window import MainWindow


def _config() -> PipelineConfig:
    return PipelineConfig(
        quality=95,
        method=2,
        similarity_threshold=8,
        delta_enabled=True,
        workers=1,
        delta_workers=1,
    ).clipped()


def test_main_window_smoke(tmp_path, qtbot, noisy_rgb, noisy_variant) -> None:
    from tests.conftest import make_pipeline_root

    root = tmp_path / "素材 库"
    root.mkdir()
    make_pipeline_root(root, noisy_rgb, noisy_variant)
    result = Pipeline(str(root), _config()).run()
    assert result.success == 3
    assert result.aliases == 1

    settings = QSettings(str(tmp_path / "gui.ini"), QSettings.Format.IniFormat)
    settings.setValue("theme", "dark")
    window = MainWindow(settings)
    qtbot.addWidget(window)
    window.set_root(str(root), persist=False)

    assert window.current_run_id == result.run_id
    assert window.library_page.proxy.rowCount() == 6
    assert window.issues_page.proxy.rowCount() == 3
    assert len(window.groups_page.groups) == 1
    assert window.history_page.table.rowCount() == 1
    assert "待清理" in window.status_chip.text()

    window._show_page("library")
    assert window.stack.currentIndex() == 1
    assert window.header_title.text() == "图片库"

    library = window.library_page
    target_row = None
    for row in range(library.proxy.rowCount()):
        source = library.model.source_at(
            library.proxy.mapToSource(library.proxy.index(row, 0)).row()
        )
        if source is not None and source.rel_path == "broken.png":
            target_row = row
            break
    assert target_row is not None
    library.table.selectRow(target_row)
    assert library.current_source is not None
    assert library.current_source.rel_path == "broken.png"
    assert library.detail_badge.text() == "失败"

    failed_index = library.mode_combo.findData("failed")
    library.mode_combo.setCurrentIndex(failed_index)
    assert library.proxy.rowCount() == 2
    library.mode_combo.setCurrentIndex(library.mode_combo.findData("all"))
    assert library.proxy.rowCount() == 6

    window._show_page("groups")
    assert window.stack.currentIndex() == 2
    assert window.header_title.text() == "相似分组"
    window._show_page("issues")
    assert window.stack.currentIndex() == 3
    window._show_page("history")
    assert window.stack.currentIndex() == 4
    assert window.header_title.text() == "历史"
    assert window.history_page.detail_title.text() == "运行 #1"
    assert "WebP 质量 95" in window.history_page.config_label.text()
    assert "成功" in window.history_page.stats_label.text()
    window._show_page("settings")
    assert window.stack.currentIndex() == 5

    assert window.theme_key == "dark"
    window._toggle_theme()
    assert window.theme_key == "light"
    assert settings.value("theme") == "light"
    window._toggle_theme()
    assert window.theme_key == "dark"

    window.close()
    assert settings.value("last_root") == str(root)
    QThreadPool.globalInstance().waitForDone(5000)
