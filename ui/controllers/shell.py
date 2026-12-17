from __future__ import annotations


import logging
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QEvent
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QWidget, QApplication, QShortcut, QKeySequenceEdit,
)


log = logging.getLogger("fiercy.ui")



class ShellMixin:
    """Логика раздела «shell» (вынесена из прежнего монолитного LauncherWindow)."""

    # -------------------------- Keyboard and mouse navigation --------------------------
    def _hotkeys_master_changed(self, enabled: bool) -> None:
        self.advanced_hotkeys_check.setEnabled(bool(enabled))
        for editor in self.hotkey_edits.values():
            editor.setEnabled(bool(enabled and self.advanced_hotkeys_check.isChecked()))
        self._configure_hotkeys()
        self._settings_changed()

    def _hotkeys_advanced_changed(self, enabled: bool) -> None:
        master = self.hotkeys_enabled_check.isChecked()
        for editor in self.hotkey_edits.values():
            editor.setEnabled(bool(master and enabled))
        self._configure_hotkeys()
        self._settings_changed()

    def _hotkey_key_changed(self, *_args) -> None:
        self._configure_hotkeys()
        self._settings_changed()

    def _configure_hotkeys(self) -> None:
        enabled = bool(getattr(self, "hotkeys_enabled_check", None) and self.hotkeys_enabled_check.isChecked())
        app = QApplication.instance()
        if app is not None:
            if enabled and not self._hotkey_filter_installed:
                app.installEventFilter(self)
                self._hotkey_filter_installed = True
            elif not enabled and self._hotkey_filter_installed:
                app.removeEventFilter(self)
                self._hotkey_filter_installed = False
        for shortcut in self._hotkey_shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._hotkey_shortcuts.clear()
        if not enabled or not self.advanced_hotkeys_check.isChecked():
            return
        focused = QApplication.focusWidget()
        if focused is not None and any(
                focused is editor or editor.isAncestorOf(focused)
                for editor in self.hotkey_edits.values()):
            return
        actions = {
            "page_game": lambda: self.navigate(0),
            "page_mods": lambda: self.navigate(1),
            "page_city": lambda: self.navigate(2),
            "page_settings": lambda: self.navigate(3),
            "page_updates": lambda: self.navigate(4),
            "launch": self.launch_selected,
            "downloads": self.toggle_downloads,
            "notifications": self.toggle_notifications,
            "search": self._focus_mod_search,
            "back": self._hotkey_go_back,
            "forward": self._hotkey_go_forward,
        }
        for key, callback in actions.items():
            editor = self.hotkey_edits.get(key)
            sequence = editor.keySequence() if editor is not None else QKeySequence()
            if sequence.isEmpty():
                continue
            shortcut = QShortcut(sequence, self)
            shortcut.setContext(Qt.ApplicationShortcut)
            shortcut.activated.connect(callback)
            self._hotkey_shortcuts.append(shortcut)

    def _focus_mod_search(self) -> None:
        self.navigate(1)
        if hasattr(self, "profile_workspace"):
            self._switch_profile_workspace(0, search=False)
        if hasattr(self, "mod_search_edit"):
            self.mod_search_edit.setFocus(Qt.ShortcutFocusReason)
            self.mod_search_edit.selectAll()

    def _hotkey_go_back(self) -> None:
        if hasattr(self, "activity_drawer") and self.activity_drawer.isVisible():
            self.activity_drawer.hide()
            return
        page = getattr(self, "modrinth_details_page", None)
        if page is not None and page.close_preview():
            return
        if page is not None and page.isVisible():
            self._close_modrinth_details()
            return
        if self._navigation_history:
            previous = self._navigation_history[-1]
            current = self.stack.currentIndex()
            # Do not discard a history entry when the settings dirty guard blocks navigation.
            self.navigate(previous, remember=False)
            if self.stack.currentIndex() == previous and previous != current:
                self._navigation_history.pop()
                self._forward_history.append(current)

    def _hotkey_go_forward(self) -> None:
        if hasattr(self, "activity_drawer") and self.activity_drawer.isVisible():
            self.activity_drawer.hide()
        if self._forward_history:
            target = self._forward_history[-1]
            current = self.stack.currentIndex()
            if target != current:
                self.navigate(target, remember=False)
                if self.stack.currentIndex() == target:
                    self._forward_history.pop()
                    self._navigation_history.append(current)

    def eventFilter(self, watched, event):
        if isinstance(watched, QKeySequenceEdit) and event.type() == QEvent.FocusOut:
            QTimer.singleShot(0, self._configure_hotkeys)
        active_window = QApplication.activeWindow()
        belongs_to_launcher = active_window is self
        if isinstance(active_window, QWidget) and active_window is not self:
            try:
                belongs_to_launcher = self.isAncestorOf(active_window)
            except RuntimeError:
                belongs_to_launcher = False
        if self.isVisible() and belongs_to_launcher and self.hotkeys_enabled_check.isChecked():
            if event.type() == QEvent.MouseButtonPress:
                button = event.button()
                if button in (Qt.XButton1, Qt.XButton2) and active_window is not self:
                    if button == Qt.XButton1 and callable(getattr(active_window, "reject", None)):
                        active_window.reject()
                    elif callable(getattr(active_window, "close", None)):
                        active_window.close()
                    return True
                if button == Qt.XButton1:
                    self._hotkey_go_back()
                    return True
                if button == Qt.XButton2:
                    self._hotkey_go_forward()
                    return True
            elif event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                if event.modifiers() == Qt.NoModifier:
                    if active_window is not self:
                        reject = getattr(active_window, "reject", None)
                        if callable(reject):
                            reject()
                            return True
                    page = getattr(self, "modrinth_details_page", None)
                    if hasattr(self, "activity_drawer") and self.activity_drawer.isVisible():
                        self.activity_drawer.hide()
                        return True
                    if page is not None and page.close_preview():
                        return True
                    if page is not None and page.isVisible():
                        self._close_modrinth_details()
                        return True
        return super().eventFilter(watched, event)

    def toggle_maximized(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    # -------------------------- Startup --------------------------
    def _startup(self):
        self.load_versions()

    def _retain_worker(self, worker):
        if worker not in self.workers:
            self.workers.append(worker)
        worker.finished.connect(lambda current=worker: self.workers.remove(current)
        if current in self.workers else None)

    def closeEvent(self, event):
        if self._hotkey_filter_installed and QApplication.instance() is not None:
            QApplication.instance().removeEventFilter(self)
            self._hotkey_filter_installed = False
        if self._allow_update_close:
            event.accept()
            return
        if self.stack.currentIndex() == getattr(self, "settings_page_index", 3) and self._settings_dirty:
            self._notify("Настройки не сохранены",
                         "Сначала нажми «Сохранить все настройки». Закрыть лаунчер с несохранёнными изменениями нельзя.",
                         "warning", 7000)
            event.ignore()
            return
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.cancel()
            self._notify("Отмена загрузки", "Загрузка отменяется. Закрой лаунчер после завершения операции.", "info",
                         6000)
            event.ignore()
            return
        # Some optional workers are created lazily (banner_worker was removed
        # from the UI in an earlier revision). Never dereference an optional
        # worker directly during shutdown: closeEvent must remain safe even when
        # startup or a page build did not create it.
        worker_names = (
            "version_worker", "install_worker", "launch_worker", "release_worker",
            "content_worker", "banner_worker", "mod_search_worker",
            "mod_details_worker", "mod_install_worker", "modpack_worker",
            "local_import_worker", "storage_worker",
        )
        worker_candidates = list(getattr(self, "workers", []))
        worker_candidates.extend(getattr(self, name, None) for name in worker_names)
        worker_candidates.extend(getattr(self, "_mod_install_active", {}).values())
        worker_candidates.extend(getattr(self, "mod_image_workers", []))
        active = []
        seen_workers = set()
        for worker in worker_candidates:
            if worker is None or id(worker) in seen_workers:
                continue
            seen_workers.add(id(worker))
            try:
                if worker.isRunning():
                    active.append(worker)
            except RuntimeError:
                # A Qt worker may already have been deleted by its owner.
                continue
        if active:
            names = []
            for worker in active:
                if worker is self.install_worker:
                    names.append("установка Minecraft")
                elif worker is self.launch_worker:
                    names.append("проверка/запуск Minecraft")
                else:
                    names.append("сетевой запрос")
            self._notify(
                "Операция ещё выполняется",
                "Сначала дождись завершения: " + ", ".join(sorted(set(names))) +
                ". Это нужно, чтобы не повредить файлы игры.", "warning", 6500
            )
            event.ignore()
            return
        event.accept()
