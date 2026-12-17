from __future__ import annotations

from utils.resources import app_root


import logging
import os
import subprocess
import sys
import uuid
from pathlib import Path

from packaging.version import InvalidVersion, Version
from PyQt5.QtCore import QTimer

from services.github_service import ReleaseCheckWorker, AssetDownloadWorker, StaticContentWorker
from utils.logging_setup import log_file, user_data_dir
from config.version import LAUNCHER_VERSION, GITHUB_API_LATEST
from core.download_control import DownloadTaskControl

log = logging.getLogger("fiercy.ui")



class UpdatesMixin:
    """Логика раздела «updates» (вынесена из прежнего монолитного LauncherWindow)."""

    def check_launcher_integrity(self):
        """Verify installed files against the SHA-256 manifest shipped with the release."""
        from core.integrity_check import verify_installation_integrity
        result = verify_installation_integrity(app_root())
        if result["ok"]:
            message = f"✓ Проверено файлов: {result['checked']}. Контрольные суммы совпадают с манифестом релиза."
            self.update_status.setStyleSheet("color:#34D399;")
            log.info("Проверка целостности лаунчера успешна: %s файлов", result["checked"])
        else:
            details = "\n".join(result.get("problems", [])[:25])
            if result.get("status") == "missing_manifest":
                message = "⚠ Проверка недоступна: в сборке нет контрольного манифеста.\n" + details
            else:
                message = "⚠ Обнаружены повреждённые или изменённые файлы:\n" + details
            self.update_status.setStyleSheet("color:#F59E0B;")
            log.warning("Проверка целостности лаунчера: %s", details.replace("\n", "; "))
        self.update_status.setText(message)

    # -------------------------- GitHub updates and content --------------------------
    def check_updates(self, silent: bool = False):
        if self.release_worker and self.release_worker.isRunning():
            return
        self.check_updates_button.setEnabled(False)
        self.update_status.setText("Проверяем последний GitHub Release…")
        self._set_status("проверка обновлений")
        self.release_worker = ReleaseCheckWorker(GITHUB_API_LATEST, self)
        self.release_worker.checked.connect(lambda data, quiet=silent: self._release_checked(data, quiet))
        self.release_worker.failed.connect(self._release_failed)
        self.release_worker.start()

    def _release_checked(self, data: dict, silent: bool):
        self.check_updates_button.setEnabled(True)
        self._latest_release_version = str(data.get("latest_version", "") or "")
        if data.get("metadata_stale"):
            self._notify(
                "Проверка обновлений по кешу",
                str(data.get("metadata_warning") or "GitHub временно недоступен; показан ранее проверенный релиз."),
                "warning", 7500,
            )
        self._refresh_minimum_version_gate(self._latest_release_version)
        if not data.get("has_release"):
            self.update_status.setText("Релизов пока нет.")
            self._set_status("релизов пока нет")
            return
        if not data.get("update_available"):
            self.update_status.setText(
                f"Установлена актуальная версия {LAUNCHER_VERSION}. Последняя: {data.get('latest_version', LAUNCHER_VERSION)}.")
            self._set_status("лаунчер обновлён")
            if not silent:
                self._notify("Обновления", "Установлена последняя версия FiercyLauncher.", "success")
            return
        latest = data.get("latest_version", "")
        if data.get("signature") == "missing":
            # Релиз без подписи издателя автоматически не ставим.
            self.update_status.setText(f"Версия {latest} не подписана — автоустановка отключена.")
            self._set_status("обновление без подписи")
            self._notify("Обновление не подписано",
                         f"Версия {latest} опубликована без подписи Fiercy. Скачай её вручную со страницы релиза.",
                         "warning", 9000)
            if data.get("release_url"):
                self.update_status.setToolTip(str(data["release_url"]))
            return
        self.update_status.setText(f"Доступна версия {latest}. Текущая: {LAUNCHER_VERSION}.")
        self._set_status(f"доступно обновление {latest}")
        if silent:
            auto_install = self.settings.value("updates/auto_install", True, type=bool)
            if auto_install:
                self._notify(
                    "Обновление FiercyLauncher найдено",
                    f"Версия {latest} установится автоматически.",
                    "info", 8000,
                )
                self._start_update_download(data)
            else:
                self._notify("Доступно обновление FiercyLauncher",
                             f"Версия {latest} доступна в GitHub Releases. Открой раздел «Обновления и логи» и нажми «Проверить GitHub Releases», чтобы скачать её.",
                             "info", 8000)
            return
        self._notify("Начинается обновление",
                     f"Скачиваем FiercyLauncher {latest}. После проверки SHA-256 приложение перезапустится.", "info",
                     6000)
        self._start_update_download(data)

    def _release_failed(self, message: str):
        self.check_updates_button.setEnabled(True)
        self.update_status.setText("Не удалось проверить GitHub Releases. Лаунчер продолжит работать без обновления.")
        self._set_status("ошибка проверки GitHub")
        log.warning("GitHub update check: %s", message)

    def _start_update_download(self, data: dict):
        self._update_sha256 = str(data.get("sha256", "")).lower().strip()
        update_control = DownloadTaskControl()
        self._update_task_id = "launcher-update-" + uuid.uuid4().hex
        self.download_worker = AssetDownloadWorker(
            data["download_url"], data["sha256"], data["asset_name"], self,
            download_control=update_control, rate_limiter=self.download_rate_limiter,
        )
        self._register_download_task(
            self._update_task_id, f"Обновление FiercyLauncher {data.get('latest_version', '')}",
            str(data.get("asset_name", "Архив обновления")), control=update_control,
            worker=self.download_worker, state="downloading",
        )
        self.download_worker.progress.connect(self._update_download_progress)
        self.download_worker.completed.connect(self._update_downloaded)
        self.download_worker.failed.connect(self._update_download_failed)
        self.download_worker.cancelled.connect(self._update_cancelled)
        self.update_progress.show()
        self.update_progress.setValue(0)
        self.cancel_download_button.show()
        self.check_updates_button.setEnabled(False)
        self.update_status.setText(f"Загрузка FiercyLauncher {data.get('latest_version')}…")
        self.download_worker.start()

    def _update_download_progress(self, percent: int, total: int, speed: float, status: str):
        if percent >= 0:
            self.update_progress.setValue(percent)
        speed_mbps = speed / 1048576
        if percent >= 0 and total > 0:
            downloaded = total * percent / 100
            details = f"{percent}% · {downloaded / 1048576:.1f}/{total / 1048576:.1f} МБ"
        else:
            details = "Размер пока неизвестен"
        self.update_status.setText(f"{status} · {details} · {speed_mbps:.2f} МБ/с")
        if getattr(self, "_update_task_id", ""):
            current_state = self._download_tasks.get(self._update_task_id, {}).get("state", "downloading")
            next_state = current_state if current_state in {"paused", "cancelling"} else "downloading"
            self._update_download_task(self._update_task_id, state=next_state,
                                       progress=percent, details=f"{details} · {speed_mbps:.2f} МБ/с",
                                       speed_label=f"{speed_mbps:.2f} МБ/с")
        self._set_status("загрузка обновления")

    def cancel_update_download(self):
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.cancel()
            if getattr(self, "_update_task_id", ""):
                self._update_download_task(self._update_task_id, state="cancelling", details="Останавливаем загрузку…")
            self.cancel_download_button.setEnabled(False)
            self.update_status.setText("Отменяем загрузку…")

    def _update_cancelled(self):
        if getattr(self, "_update_task_id", ""):
            self._update_download_task(self._update_task_id, state="cancelled", details="Загрузка обновления отменена.", speed_label="")
        self.cancel_download_button.hide()
        self.cancel_download_button.setEnabled(True)
        self.check_updates_button.setEnabled(True)
        self.update_status.setText("Загрузка обновления отменена.")
        self._set_status("обновление отменено")

    def _update_downloaded(self, archive_path: str):
        if getattr(self, "_update_task_id", ""):
            self._update_download_task(self._update_task_id, state="completed", progress=100,
                                       details="Архив загружен и SHA-256 проверен.", speed_label="")
        self._update_archive = archive_path
        self.cancel_download_button.hide()
        self.update_progress.setValue(100)
        self.update_status.setText("Архив загружен и SHA-256 проверен. Готовим безопасную замену файлов…")
        QTimer.singleShot(800, self._apply_update)

    def _update_download_failed(self, message: str):
        if getattr(self, "_update_task_id", ""):
            self._update_download_task(self._update_task_id, state="failed", details=str(message)[:260], speed_label="")
        self.cancel_download_button.hide()
        self.cancel_download_button.setEnabled(True)
        self.check_updates_button.setEnabled(True)
        self.update_status.setText("Не удалось скачать обновление. Текущая версия не изменена.")
        self._set_status("ошибка загрузки обновления")
        self._notify("Ошибка обновления", message, "error", 7500)

    def _apply_update(self):
        if not self._update_archive:
            return
        workers = list(self.workers) + [self.version_worker, self.install_worker, self.launch_worker,
                                        self.release_worker, self.download_worker, self.content_worker,
                                        self.banner_worker]
        if any(worker is not None and worker.isRunning() for worker in workers):
            QTimer.singleShot(500, self._apply_update)
            return
        frozen = bool(getattr(sys, "frozen", False))
        if frozen:
            target = Path(sys.executable).resolve().parent
            helper = target / "FiercyUpdater.exe"
            command = [str(helper)]
            mode, entry = "frozen", "FiercyLauncher.exe"
        else:
            target = app_root()
            helper = target / "update_helper.py"
            command = [sys.executable, str(helper)]
            mode, entry = "source", "main.py"
        if not helper.is_file():
            self._update_download_failed(
                "Не найден помощник обновления. Для EXE положи FiercyUpdater.exe рядом с FiercyLauncher.exe; для исходников нужен update_helper.py.")
            return
        command += ["--archive", self._update_archive, "--target", str(target),
                    "--parent-pid", str(os.getpid()), "--mode", mode, "--entry", entry]
        try:
            subprocess.Popen(command, cwd=str(target), close_fds=(os.name != "nt"))
            self._allow_update_close = True
            log.info("Запущен помощник применения обновления: %s", self._update_archive)
            QTimer.singleShot(250, self.close)
        except Exception as exc:
            self._update_download_failed(str(exc))

    def load_static_content(self):
        """Fetch remote launcher policy only; user-facing news are intentionally disabled."""
        if self.content_worker and self.content_worker.isRunning():
            return
        self.content_worker = StaticContentWorker(self)
        self.content_worker.loaded.connect(self._content_loaded)
        self.content_worker.failed.connect(self._content_failed)
        self.content_worker.start()

    def _refresh_minimum_version_gate(self, actual_release_version: str = ""):
        minimum = str(self.remote_launcher_config.get("minimum_version", "")).strip()
        self.minimum_version_block = False
        if not minimum or not actual_release_version:
            return
        try:
            required = Version(minimum)
            published = Version(str(actual_release_version).lstrip("vV"))
            if required > published:
                log.error("Отклонена некорректная minimum_version=%s: последняя опубликованная версия — %s.",
                          minimum, actual_release_version)
                return
            self.minimum_version_block = Version(LAUNCHER_VERSION) < required
        except InvalidVersion:
            log.warning("Некорректная версия в удалённой политике обновления: %s", minimum)

    def _content_loaded(self, data: dict):
        launcher_data = data.get("launcher", {})
        self.remote_launcher_config = launcher_data.get("launcher", {}) if isinstance(launcher_data, dict) else {}
        self.remote_versions_config = data.get("versions", {}) if isinstance(data.get("versions", {}), dict) else {}
        self.maintenance_mode = bool(self.remote_launcher_config.get("maintenance_mode", False))
        self.minimum_version_block = False
        known_release = str(getattr(self, "_latest_release_version", "") or "")
        self._refresh_minimum_version_gate(known_release)
        blocked = self.maintenance_mode or self.minimum_version_block
        self.install_button.setEnabled(not blocked and not (self.install_worker and self.install_worker.isRunning()))
        self._refresh_play_buttons()
        if hasattr(self, "install_profile_button"):
            self.install_profile_button.setEnabled(
                not blocked and self._has_active_profile()
                and not (self.install_worker and self.install_worker.isRunning())
            )
        if self.versions:
            self._populate_version_combo()
        if self.maintenance_mode:
            announcement = str(self.remote_launcher_config.get("announcement", "Техническое обслуживание"))
            self.update_status.setText("⚠ Техническое обслуживание. " + announcement)
            self._set_status("объявлено обслуживание")
        elif self.minimum_version_block:
            minimum = str(self.remote_launcher_config.get("minimum_version", "последняя версия"))
            self.update_status.setText(f"Требуется версия лаунчера {minimum}. Открой «Обновления и логи».")
            self._set_status("требуется обновление")
        else:
            log.info("Политика лаунчера и список версий обновлены.")
        self._refresh_play_buttons()

    def _policy_message(self) -> str:
        if self.maintenance_mode:
            announcement = str(self.remote_launcher_config.get("announcement", "Технические работы."))
            return "Игровые операции временно отключены публикацией launcher.json.\n\n" + announcement
        minimum = str(self.remote_launcher_config.get("minimum_version", "последняя версия"))
        return f"Для продолжения требуется FiercyLauncher {minimum}. Открой «Обновления и логи» и установи обновление."

    def _content_failed(self, message: str):
        log.warning("Не удалось обновить политику лаунчера: %s", message)

    # -------------------------- Logs / close --------------------------
    def _game_logs_directory(self) -> Path:
        # Обычная игра пишет логи в корень .minecraft, сборка — в свою папку.
        return self._instance_dir() if self._has_active_profile() else self.game_root

    def open_game_logs_folder(self):
        self._open_folder(self._game_logs_directory() / "logs")

    def _refresh_logs(self):
        if not hasattr(self, "log_view") or self.stack.currentIndex() != 4:
            return
        launcher_path = log_file()
        game_path = self._game_logs_directory() / "logs" / "latest.log"
        for path, viewer, empty_text in (
                (launcher_path, self.log_view, "Лог лаунчера пока пуст."),
                (game_path, self.game_log_view, "Minecraft ещё не создавал latest.log в этой папке игры."),
        ):
            try:
                with path.open("rb") as handle:
                    handle.seek(0, os.SEEK_END)
                    size = handle.tell()
                    handle.seek(max(0, size - 512 * 1024), os.SEEK_SET)
                    tail = handle.read().decode("utf-8", errors="replace")
                lines = tail.splitlines()[-180:]
                text = "\n".join(lines) if lines else empty_text
                if viewer.toPlainText() != text:
                    viewer.setPlainText(text)
                    cursor = viewer.textCursor()
                    cursor.movePosition(cursor.End)
                    viewer.setTextCursor(cursor)
            except OSError:
                viewer.setPlainText(empty_text)

    def open_log_folder(self):
        self._open_folder(user_data_dir() / "logs")
