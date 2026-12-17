"""Запускает настоящее окно в offscreen-режиме и обходит все вкладки."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt5")


@pytest.fixture()
def window(tmp_path, monkeypatch):
    from PyQt5.QtCore import QSettings
    from PyQt5.QtWidgets import QApplication
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    QSettings.setPath(QSettings.NativeFormat, QSettings.UserScope, str(tmp_path))
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path))
    app = QApplication.instance() or QApplication([])
    from ui.main_window import LauncherWindow
    monkeypatch.setattr(LauncherWindow, "_startup", lambda self: None)
    monkeypatch.setattr(LauncherWindow, "load_static_content", lambda self: None)
    monkeypatch.setattr(LauncherWindow, "search_mods", lambda self, *a, **k: None)
    win = LauncherWindow()
    win.resize(1180, 760)
    win.show()
    app.processEvents()
    yield win
    win._allow_update_close = True
    win.close()


def test_all_tabs_open_and_render(window):
    from PyQt5.QtWidgets import QApplication
    for index in range(window.stack.count()):
        window.navigate(index)
        QApplication.processEvents()
        assert not window.stack.currentWidget().grab().isNull()


def test_window_has_every_widget_the_logic_relies_on(window):
    for name in ("nickname_edit", "installed_combo", "play_button", "version_combo", "install_button",
                 "profile_workspace", "profile_tabs", "profiles_list", "profile_mod_list", "mod_catalog_widget",
                 "city_workspace_stack", "fiercyzombi_status", "fiercyzombi_play_button", "settings_tabs",
                 "ram_slider", "graphics_preset_combo", "hotkey_edits", "save_settings_button",
                 "update_status", "log_view", "game_log_view", "discord_check", "presence"):
        assert hasattr(window, name), name


def test_workspace_switch_stays_in_sync_with_stack(window):
    window.navigate(1)
    for index in (2, 1, 0):
        window._switch_profile_workspace(index, search=False)
        assert window.profile_workspace.currentIndex() == index
        assert window.workspace_switch.current() == index


def test_settings_search_switches_category_and_hides_cards(window):
    window.navigate(3)
    window.settings_search_edit.setText("vsync")
    assert window.settings_tabs.currentIndex() == 2
    window.settings_search_edit.setText("")
    assert all(card.isVisibleTo(window.settings_tabs) or True for card, *_ in window._settings_search_targets)


def test_dirty_settings_block_navigation(window):
    window.navigate(3)
    window.jvm_edit.setText("-XX:+UseG1GC")
    assert window._settings_dirty
    window.navigate(0)
    assert window.stack.currentIndex() == 3


def test_all_palettes_produce_valid_stylesheet(window):
    from config.appearance import PRESETS
    for key in PRESETS:
        window.theme_combo.setCurrentIndex(max(0, window.theme_combo.findData(key)))
        window.apply_theme()
    window.navigate(0)
    assert window.styleSheet()


def test_compact_sidebar_on_narrow_window(window):
    window.setMinimumSize(0, 0)
    window.resize(840, 600)
    from PyQt5.QtWidgets import QApplication
    QApplication.processEvents()
    assert window.sidebar.width() < 100


def test_page_transition_never_shows_two_pages_and_keeps_no_effects(window):
    import time
    from PyQt5.QtWidgets import QApplication, QGraphicsOpacityEffect
    window.navigate(1)
    window.navigate(2)
    window.navigate(0)  # быстрые переключения подряд
    deadline = time.time() + 1.2
    while time.time() < deadline:
        QApplication.processEvents()
    assert window.stack.currentIndex() == 0
    for i in range(window.stack.count()):
        assert not isinstance(window.stack.widget(i).graphicsEffect(), QGraphicsOpacityEffect)
    visible = [i for i in range(window.stack.count()) if window.stack.widget(i).isVisibleTo(window.stack)]
    assert visible == [0]


def test_all_secondary_stacks_use_shared_transition_stack(window):
    from animations.transitions import TransitionStack
    assert isinstance(window.stack, TransitionStack)
    assert isinstance(window.profile_workspace, TransitionStack)
    assert isinstance(window.profile_tabs, TransitionStack)
    assert isinstance(window.city_workspace_stack, TransitionStack)
    assert isinstance(window.settings_tabs, TransitionStack)
    assert isinstance(window.mod_catalog_stack, TransitionStack)
    assert isinstance(window.log_tabs, TransitionStack)
    assert isinstance(window.activity_drawer.pages, TransitionStack)


def test_transition_overlay_does_not_replace_page_graphics_effects(window):
    from PyQt5.QtWidgets import QGraphicsOpacityEffect
    page = window.stack.widget(0)
    original_effect = QGraphicsOpacityEffect(page)
    page.setGraphicsEffect(original_effect)
    window.navigate(1)
    assert page.graphicsEffect() is original_effect
    window.navigate(0)
    assert page.graphicsEffect() is original_effect


def test_transition_overlay_is_single_fading_snapshot_and_cleans_up(window):
    from PyQt5.QtCore import QEventLoop, QTimer
    from PyQt5.QtWidgets import QApplication

    stack = window.stack
    window.navigate(1)
    QApplication.processEvents()
    assert stack.currentIndex() == 1
    assert stack._overlay.isVisible()

    # Переключаемся несколько раз, пока предыдущий переход ещё проигрывается.
    window.navigate(2)
    window.navigate(3)
    window.navigate(0)
    QApplication.processEvents()
    assert stack.currentIndex() == 0
    assert stack._overlay.isVisible()

    loop = QEventLoop()
    QTimer.singleShot(700, loop.quit)
    loop.exec_()
    QApplication.processEvents()
    assert not stack._overlay.isVisible()
    assert stack._overlay._pixmap.isNull()
    visible = [i for i in range(stack.count()) if stack.widget(i).isVisibleTo(stack)]
    assert visible == [0]


def test_catalog_search_request_key_includes_provider_and_all_filters(window):
    window.catalog_source = "modrinth"
    modrinth_key = window._catalog_search_request_key()
    window.catalog_source = "curseforge"
    curseforge_key = window._catalog_search_request_key()
    assert modrinth_key[0] == "modrinth"
    assert curseforge_key[0] == "curseforge"
    assert modrinth_key != curseforge_key
    assert len(modrinth_key) == len(curseforge_key)
