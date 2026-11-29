from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_activity_drawer_uses_clear_hide_label_instead_of_ambiguous_x():
    source = (ROOT / "activity_drawer.py").read_text(encoding="utf-8")
    assert 'QPushButton("Скрыть панель")' in source
    assert 'close.setText("×")' not in source


def test_update_splash_does_not_enable_translucent_window_background():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "self.setAttribute(Qt.WA_TranslucentBackground, True)" not in source
    assert "self.setAttribute(Qt.WA_StyledBackground, True)" in source


def test_fiercycity_page_opens_the_local_build_folder():
    source = (ROOT / "launcher_window.py").read_text(encoding="utf-8")
    assert "Открыть папку сборки" in source
    assert "def open_fiercyzombi_folder(self)" in source
    assert 'self.profile_manager.instance_dir(str(profile["id"]))' in source


def test_neoforge_cli_targets_the_selected_game_folder_without_gui():
    source = (ROOT / "minecraft_service.py").read_text(encoding="utf-8")
    assert '"-Djava.awt.headless=true"' in source
    assert '"--installClient", str(game_root.resolve())' in source


def test_fiercycity_page_has_separate_full_reset_with_confirmation():
    source = (ROOT / "launcher_window.py").read_text(encoding="utf-8")
    assert '"⟲  Полный сброс сборки"' in source
    assert "def full_reset_fiercyzombi(self)" in source
    assert "QMessageBox.Yes | QMessageBox.No" in source
    assert "full_reset=True" in source


def test_pyinstaller_bundles_full_reset_filesystem_helper():
    source = (ROOT / "launcher.spec").read_text(encoding="utf-8")
    assert '"pack_full_reset"' in source
