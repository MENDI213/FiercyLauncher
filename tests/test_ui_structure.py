"""Структурные проверки: что нужное поведение осталось в новой раскладке проекта."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def src(*parts: str) -> str:
    return "\n".join((ROOT / p).read_text(encoding="utf-8") for p in parts)


CONTROLLERS = tuple(f"ui/controllers/{n}.py" for n in
                    ("game", "profiles", "mods", "imports", "settings", "city", "updates", "activity", "shell",
                     "presence"))


def test_qss_does_not_use_unsupported_text_overflow():
    assert "text-overflow" not in src("styles/qss.py", "config/appearance.py")


def test_qss_has_no_tab_base_line_that_causes_white_line_artifact():
    qss = src("styles/qss.py")
    assert "qproperty-drawBase: 0" in qss
    assert "QTabWidget::pane {{ border: 0" in qss


def test_theme_updates_existing_card_shadows():
    source = src("ui/main_window.py")
    assert '("Card", "HeroCard")' in source and "QGraphicsDropShadowEffect" in source


def test_activity_drawer_uses_clear_hide_label_instead_of_ambiguous_x():
    source = src("ui/activity_drawer.py")
    assert 'IconButton("x", 32, "Закрыть")' in source
    assert 'close.setText("×")' not in source


def test_update_splash_does_not_enable_translucent_window_background():
    source = src("main.py")
    assert "self.setAttribute(Qt.WA_TranslucentBackground, True)" not in source
    assert "self.setAttribute(Qt.WA_StyledBackground, True)" in source


def test_fiercycity_page_opens_the_local_build_folder():
    assert "Открыть папку" in src("ui/pages/city.py")
    source = src(*CONTROLLERS)
    assert "def open_fiercyzombi_folder(self)" in source
    assert 'self.profile_manager.instance_dir(str(profile["id"]))' in source


def test_neoforge_cli_targets_the_selected_game_folder_without_gui():
    source = src("core/minecraft_service.py")
    assert '"-Djava.awt.headless=true"' in source
    assert '"--installClient", str(game_root.resolve())' in source


def test_fiercycity_page_has_separate_full_reset_with_confirmation():
    assert "Полный сброс" in src("ui/pages/city.py")
    source = src(*CONTROLLERS)
    assert "def full_reset_fiercyzombi(self)" in source
    assert "QMessageBox.Yes | QMessageBox.No" in source
    assert "full_reset=True" in source


def test_pyinstaller_bundles_all_new_packages():
    spec = src("launcher.spec")
    for package in ("core", "services", "utils", "config", "ui", "widgets", "animations", "styles"):
        assert f'"{package}"' in spec
    assert "pypresence" in spec and "PyQt5.QtSvg" in spec


def test_notification_history_can_be_cleared_completely():
    assert 'FancyButton("Очистить все уведомления")' in src("ui/activity_drawer.py")
    assert "clearAllRequested.connect(self._clear_all_notifications)" in src("ui/main_window.py")
    source = src(*CONTROLLERS)
    assert "def _clear_all_notifications(self)" in source
    assert "self._notifications.clear()" in source


def test_fiercycity_has_manifest_file_verification_action():
    assert "Проверить файлы" in src("ui/pages/city.py")
    source = src(*CONTROLLERS)
    assert "def verify_fiercyzombi_files(self)" in source
    assert "verify_files=True" in source


def test_launcher_polls_and_blocks_duplicate_minecraft_clients():
    source = src(*CONTROLLERS)
    assert "game_process_started.connect(self._minecraft_game_process_started)" in source
    assert "def _refresh_minecraft_process_state(self)" in source
    assert "def _ensure_no_minecraft_running(self)" in source
    assert "ЗАПУЩЕНО" in source


def test_game_tab_has_no_news_and_updates_has_integrity_check():
    source = src("ui/pages/game.py", "ui/pages/updates.py", *CONTROLLERS)
    assert "Новости и объявления" not in source
    assert "def check_launcher_integrity(self):" in source
    assert "verify_installation_integrity(app_root())" in source
    assert "_create_integrity_baseline" not in source


def test_launcher_user_data_follows_selected_game_directory():
    source = src("utils/logging_setup.py")
    assert 'QSettings("Fiercy", "FiercyLauncher").value("game/directory"' in source
    assert 'selected_root / "FiercyLauncherData"' in source
    assert 'Path.home() / ".fiercylauncher"' not in source


def test_close_event_handles_optional_workers_safely():
    source = src("ui/controllers/shell.py")
    assert "getattr(self, name, None) for name in worker_names" in source


def test_fiercycity_catalog_is_data_driven_and_restores_selected_build():
    source = src("ui/pages/city.py")
    assert 'win.city_builds_by_id = {str(item["id"]): item for item in builds}' in source
    assert "win._show_fiercycity_build(selected)" in source


def test_game_tab_does_not_fetch_news():
    assert '("news", NEWS_URL)' not in src("services/github_service.py")
    assert "NEWS_URL" not in src("config/version.py")


def test_project_layout_follows_requested_packages():
    for package in ("ui", "core", "widgets", "animations", "styles", "config", "utils", "services"):
        assert (ROOT / package / "__init__.py").is_file(), package
    assert (ROOT / "services" / "discord_rpc.py").is_file()
    assert not (ROOT / "launcher_window.py").exists()
