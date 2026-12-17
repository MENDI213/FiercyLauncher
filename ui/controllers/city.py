from __future__ import annotations


import logging
import re
import uuid
from pathlib import Path

from PyQt5.QtWidgets import (
    QPushButton, QMessageBox,
)

from core.neoforge_support import find_installed_neoforge_version
from core.download_control import DownloadTaskControl
from core.fiercy_pack import (FiercyPackSyncWorker, PACK_DEFAULT_MINECRAFT, PACK_DEFAULT_LOADER,
                         PACK_DEFAULT_LOADER_VERSION, PACK_ID, PACK_NAME)

log = logging.getLogger("fiercy.ui")



class CityMixin:
    """Логика раздела «city» (вынесена из прежнего монолитного LauncherWindow)."""

    def _select_fiercycity_build(self, build_id: str):
        if build_id not in self.city_builds_by_id:
            self._notify("Сборка не найдена", "Обнови каталог и попробуй снова.", "warning")
            return
        self.settings.setValue("city/selected_build_id", str(build_id))
        self.settings.sync()
        self._show_fiercycity_build(str(build_id))

    # -------------------------- FiercyZombi GitHub pack --------------------------
    def _fiercyzombi_profile(self) -> dict:
        for profile in self.profile_manager.all():
            if str(profile.get("kind", "")) == PACK_ID or (
                    str(profile.get("modpack_source", "")).casefold() == "github:fiercyzombi"):
                return profile
        return {}

    def _refresh_fiercyzombi_card(self) -> None:
        if not hasattr(self, "fiercyzombi_status"):
            return
        profile = self._fiercyzombi_profile()
        installed = bool(profile and profile.get("installed_version_id"))
        if hasattr(self, "fiercyzombi_folder_label"):
            if profile and profile.get("id"):
                try:
                    folder = self.profile_manager.instance_dir(str(profile["id"]))
                    self.fiercyzombi_folder_label.setText(str(folder))
                    self.fiercyzombi_folder_label.setToolTip(str(folder))
                except Exception:
                    self.fiercyzombi_folder_label.setText("Папка профиля ещё не создана.")
            else:
                self.fiercyzombi_folder_label.setText("Папка появится при первом открытии или установке сборки.")
        busy = bool(self.fiercyzombi_worker and self.fiercyzombi_worker.isRunning())
        self.fiercyzombi_reset_button.setEnabled(installed and not busy)
        self.fiercyzombi_full_reset_button.setEnabled(installed and not busy)
        self.fiercyzombi_install_button.setEnabled(not busy)
        self.fiercyzombi_verify_button.setEnabled(installed and not busy)
        self.fiercyzombi_open_folder_button.setEnabled(installed or bool(profile))
        self.fiercyzombi_cancel_button.setVisible(busy)
        if busy:
            self.fiercyzombi_install_button.setText(
                "ПОЛНЫЙ СБРОС…" if self._fiercyzombi_full_reset_active else
                ("СБРОС НАСТРОЕК…" if self._fiercyzombi_reset_active else
                 ("ПРОВЕРКА ФАЙЛОВ…" if self._fiercyzombi_verify_active else
                  ("ПРОВЕРКА ОБНОВЛЕНИЙ…" if installed else "ПЕРВАЯ УСТАНОВКА…")))
            )
            self.fiercyzombi_verify_button.setText("ПРОВЕРКА…" if self._fiercyzombi_verify_active else "Проверить файлы")
            self._refresh_play_buttons()
            return
        self.fiercyzombi_verify_button.setText("Проверить файлы")
        if installed:
            self.fiercyzombi_install_button.setText("Проверить обновления")
            self.fiercyzombi_status.setText(self._fiercyzombi_status_message or (
                f"Установлена · Minecraft {profile.get('minecraft_version', PACK_DEFAULT_MINECRAFT)} · "
                f"NeoForge {profile.get('loader_version', PACK_DEFAULT_LOADER_VERSION)}"
            ))
        else:
            self.fiercyzombi_install_button.setText("Установить FiercyZombi")
            self._fiercyzombi_status_message = ""
            self.fiercyzombi_status.setText("Сборка не установлена. Нажми «Установить FiercyZombi».")
        self._refresh_play_buttons()

    def _ensure_fiercyzombi_profile(self) -> dict:
        profile = self._fiercyzombi_profile()
        if profile:
            return profile
        profile = self.profile_manager.create(
            PACK_NAME,
            description="Официальная сборка FiercyZombi · Minecraft 1.21.1 NeoForge",
            kind=PACK_ID,
            minecraft_version=PACK_DEFAULT_MINECRAFT,
            loader=PACK_DEFAULT_LOADER,
            loader_version=PACK_DEFAULT_LOADER_VERSION,
            storage_root="shared",
            modpack_source="github:FiercyZombi",
            modpack_name=PACK_NAME,
        )
        self.active_profile_id = str(profile["id"])
        self.catalog_profile_id = str(profile["id"])
        self.settings.setValue("profiles/active", self.active_profile_id)
        self.settings.sync()
        self._refresh_profiles()
        self._refresh_installed_versions()
        return profile

    def open_fiercyzombi_folder(self) -> None:
        try:
            profile = self._fiercyzombi_profile() or self._ensure_fiercyzombi_profile()
            folder = self.profile_manager.instance_dir(str(profile["id"]))
            self._open_folder(folder)
            if hasattr(self, "fiercyzombi_folder_label"):
                self.fiercyzombi_folder_label.setText(str(folder))
                self.fiercyzombi_folder_label.setToolTip(str(folder))
        except Exception as exc:
            log.exception("Не удалось открыть папку FiercyZombi")
            self._notify("Не удалось открыть папку сборки", str(exc), "error")

    def install_fiercyzombi(self) -> None:
        profile = self._fiercyzombi_profile()
        if profile and profile.get("installed_version_id"):
            self._start_fiercyzombi_sync(
                profile, ensure_runtime=False, existing_install=True,
            )
            return
        self._start_fiercyzombi_sync(ensure_runtime=True, existing_install=False)

    def check_fiercyzombi(self) -> None:
        # Compatibility entry point: checking means reconciling official pack updates,
        # never resetting the player's settings.
        self.install_fiercyzombi()

    def reset_fiercyzombi_settings(self) -> None:
        profile = self._fiercyzombi_profile()
        if not profile or not profile.get("installed_version_id"):
            self._notify("Сборка ещё не установлена", "Сначала установи FiercyZombi.", "warning")
            return
        answer = QMessageBox.question(
            self,
            "Сброс настроек FiercyZombi",
            "Восстановить стандартные файлы настроек из GitHub?\n\n"
            "Будут заменены только файлы из config/, defaultconfigs/, kubejs/ и options.txt. "
            "Моды, TACZ-паки, ресурспаки, шейдеры, миры и сохранения не затрагиваются.\n\n"
            "Текущие изменения внутри этих файлов будут потеряны.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._fiercyzombi_status_message = ""
        self._start_fiercyzombi_sync(profile, ensure_runtime=False, reset_settings=True)

    def full_reset_fiercyzombi(self) -> None:
        profile = self._fiercyzombi_profile()
        if not profile or not profile.get("installed_version_id"):
            self._notify("Сборка ещё не установлена", "Сначала установи FiercyZombi.", "warning")
            return
        answer = QMessageBox.question(
            self,
            "Полный сброс FiercyZombi",
            "ВНИМАНИЕ: будет выполнен полный сброс основных файлов FiercyZombi с GitHub.\n\n"
            "Будут очищены mods, config, defaultconfigs, kubejs и файлы options*.txt. Личные файлы внутри этих "
            "четырёх папок тоже будут заменены/удалены, но сначала попадут в резервную копию.\n\n"
            "Папки tacz, datapacks, resourcepacks и shaderpacks НЕ очищаются целиком: файлы, которые есть "
            "в текущем манифесте, обновятся по своим путям, остальные файлы сохранятся.\n\n"
            "Миры saves, папка xaero и резервные копии waypoint, map exports, screenshots, logs и другие "
            "корневые папки не затрагиваются.\n\n"
            "Перед очисткой лаунчер создаст полную резервную копию. Продолжить?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._fiercyzombi_status_message = ""
        self._start_fiercyzombi_sync(
            profile, ensure_runtime=False, existing_install=True, full_reset=True,
            require_fresh_manifest=True,
        )

    def play_fiercyzombi(self) -> None:
        if self._ensure_no_minecraft_running():
            return
        profile = self._fiercyzombi_profile()
        if not profile or not profile.get("installed_version_id"):
            self._notify("FiercyZombi ещё не установлена", "Сначала установи сборку.", "warning")
            return
        if self.maintenance_mode or self.minimum_version_block:
            self._notify("Запуск временно недоступен", self._policy_message(), "warning", 6500)
            return
        account = self._build_launch_account()
        if account:
            self._launch_fiercyzombi_profile(profile, account, self.fiercyzombi_play_button)

    def verify_fiercyzombi_files(self) -> None:
        """Reconcile every launcher-managed pack file against current SHA-256 manifest data."""
        if self._ensure_no_minecraft_running():
            return
        profile = self._fiercyzombi_profile()
        if not profile or not profile.get("installed_version_id"):
            self._notify("Сборка не установлена", "Сначала установи FiercyZombi.", "warning")
            return
        self._start_fiercyzombi_sync(
            profile, ensure_runtime=False, existing_install=True,
            require_fresh_manifest=True, verify_files=True,
        )

    def _launch_fiercyzombi_profile(self, profile: dict, account: dict, button: QPushButton) -> None:
        """Verify mandatory pack updates online and install them before every launch."""
        if self._ensure_no_minecraft_running():
            return
        installed_id = str(profile.get("installed_version_id") or "").strip()
        installed_loader = str(profile.get("loader_version") or "").strip()
        expected_id = f"neoforge-{PACK_DEFAULT_LOADER_VERSION}"
        version_json = self.game_root / "versions" / expected_id / f"{expected_id}.json"
        runtime_valid = False
        try:
            actual_id = find_installed_neoforge_version(
                self.game_root, PACK_DEFAULT_MINECRAFT, PACK_DEFAULT_LOADER_VERSION
            )
            runtime_valid = (
                actual_id == expected_id
                and version_json.is_file()
                and installed_id == expected_id
                and installed_loader == PACK_DEFAULT_LOADER_VERSION
            )
        except Exception as exc:
            log.warning("FiercyZombi NeoForge runtime needs repair before launch: %s", exc)

        # Launch is deliberately gated by an online manifest check. If GitHub
        # cannot confirm the latest revision, the worker fails and the game is
        # not started. If a newer revision exists, managed official mods/TACZ
        # are updated first; local settings and user-owned files stay protected
        # by the SHA-256 ownership policy.
        self._start_fiercyzombi_sync(
            profile, launch_after=(account, button),
            ensure_runtime=not runtime_valid, existing_install=True,
            runtime_only=False, require_fresh_manifest=True,
        )

    def _start_fiercyzombi_sync(self, profile: dict | None = None, launch_after=None,
                                ensure_runtime: bool = True, existing_install: bool | None = None,
                                reset_settings: bool = False, full_reset: bool = False,
                                runtime_only: bool = False, require_fresh_manifest: bool = False,
                                verify_files: bool = False) -> None:
        if self.fiercyzombi_worker and self.fiercyzombi_worker.isRunning():
            self._notify("FiercyZombi уже обрабатывается", "Дождись завершения текущей операции.", "info")
            return
        self._refresh_minecraft_process_state()
        if self.launch_worker and self.launch_worker.isRunning():
            self._notify(
                "Minecraft запускается",
                "Дождись завершения текущего запуска перед проверкой или изменением файлов сборки.",
                "info", 6500,
            )
            return
        if self._minecraft_running:
            self._notify(
                "Сначала закрой Minecraft",
                "Обновление или проверка файлов сборки недоступны, пока игра использует эти файлы.",
                "warning", 6500,
            )
            return
        try:
            profile = profile or self._ensure_fiercyzombi_profile()
            profile_id = str(profile["id"])
            instance_dir = self.profile_manager.instance_dir(profile_id)
            control = DownloadTaskControl()
            task_id = "fiercyzombi-" + uuid.uuid4().hex
            if existing_install is None:
                existing_install = bool(profile.get("installed_version_id"))
            worker = FiercyPackSyncWorker(
                self.game_root, instance_dir,
                str(self.settings.value("game/java_path", "")),
                self.settings.value("game/auto_java", True, type=bool),
                download_control=control,
                # The shared launcher cap was throttling each modpack file
                # (and split its small 1 MB/s budget across concurrent files).
                # FiercyZombi uses one file at a time at full available speed.
                rate_limiter=None,
                ensure_runtime=False if reset_settings else ensure_runtime,
                existing_install=bool(existing_install),
                reset_settings=reset_settings,
                full_reset=full_reset,
                runtime_only=runtime_only,
                require_fresh_manifest=require_fresh_manifest,
                parent=self,
            )
            self.fiercyzombi_worker = worker
            self.fiercyzombi_profile_id = profile_id
            self.fiercyzombi_task_id = task_id
            self._fiercyzombi_launch_after_sync = launch_after
            self._fiercyzombi_reset_active = bool(reset_settings)
            self._fiercyzombi_full_reset_active = bool(full_reset)
            self._fiercyzombi_verify_active = bool(verify_files)
            self._fiercyzombi_status_message = ""
            if full_reset:
                task_title = "FiercyZombi · полный сброс"
                task_details = "Сброс управляемых файлов с резервной копией; карты и дополнительные папки сохраняются."
                status_text = "Создаём резервную копию и полностью переустанавливаем файлы сборки…"
                status_short = "полный сброс FiercyZombi"
            elif verify_files:
                task_title = "FiercyZombi · проверка файлов"
                task_details = "Сверка SHA-256 управляемых файлов по актуальному манифесту; личные файлы сохраняются."
                status_text = "Проверяем контрольные суммы файлов FiercyZombi…"
                status_short = "проверка файлов FiercyZombi"
            elif reset_settings:
                task_title = "FiercyZombi · сброс настроек"
                task_details = "Восстановление config/defaultconfigs/kubejs/options.txt; моды не меняются."
                status_text = "Загрузка исходных настроек из GitHub…"
                status_short = "сброс настроек FiercyZombi"
            elif require_fresh_manifest:
                task_title = "FiercyZombi · обязательная проверка перед запуском"
                task_details = "Проверка актуальности сборки перед запуском Minecraft."
                status_text = "Проверяем обязательные обновления перед запуском…"
                status_short = "обязательная проверка FiercyZombi перед запуском"
            elif runtime_only:
                task_title = "FiercyZombi · восстановление NeoForge"
                task_details = "Восстановление Minecraft / NeoForge без изменения файлов сборки."
                status_text = "Восстановление Minecraft / NeoForge…"
                status_short = "восстановление NeoForge FiercyZombi"
            elif existing_install:
                task_title = "FiercyZombi · проверка обновлений"
                task_details = "Проверка официальных файлов. Личные файлы и настройки сохраняются."
                status_text = "Проверка обновлений FiercyZombi…"
                status_short = "обновление FiercyZombi"
            else:
                task_title = "FiercyZombi · первая установка"
                task_details = "Minecraft 1.21.1 · NeoForge · первая установка файлов."
                status_text = "Первая установка FiercyZombi…"
                status_short = "установка FiercyZombi"
            self._register_download_task(
                task_id, task_title, task_details,
                control=control, worker=worker, state="downloading",
            )
            worker.progress.connect(self._fiercyzombi_progress)
            worker.completed.connect(self._fiercyzombi_completed)
            worker.failed.connect(self._fiercyzombi_failed)
            worker.cancelled.connect(self._fiercyzombi_cancelled)
            worker.finished.connect(self._fiercyzombi_worker_finished)
            self._retain_worker(worker)
            self.fiercyzombi_progress.setValue(0)
            self.fiercyzombi_progress.show()
            self.fiercyzombi_status.setText(status_text)
            self._set_status(status_short)
            worker.start()
            self._refresh_fiercyzombi_card()
        except Exception as exc:
            self._fiercyzombi_verify_active = False
            log.exception("Не удалось подготовить FiercyZombi")
            self._notify("Не удалось подготовить FiercyZombi", str(exc), "error", 8000)
            self._refresh_fiercyzombi_card()

    def _fiercyzombi_progress(self, percent: int, message: str) -> None:
        if percent >= 0:
            self.fiercyzombi_progress.setValue(percent)
        self.fiercyzombi_status.setText(str(message)[:300])
        if self.fiercyzombi_task_id:
            self._update_download_task(
                self.fiercyzombi_task_id,
                state="downloading",
                progress=max(-1, int(percent)),
                details=str(message)[:260],
                speed_label=(re.search(r"([0-9.,]+)\s*МБ/с", str(message)).group(1) + " МБ/с"
                             if re.search(r"([0-9.,]+)\s*МБ/с", str(message)) else ""),
            )

    def _fiercyzombi_completed(self, result: dict) -> None:
        profile_id = self.fiercyzombi_profile_id
        try:
            profile = self.profile_manager.get(profile_id)
            if profile and not result.get("settings_reset"):
                update_values = {"modpack_name": PACK_NAME}
                if result.get("loader_version"):
                    update_values["loader_version"] = str(result["loader_version"])
                if result.get("installed_version_id"):
                    update_values["installed_version_id"] = str(result["installed_version_id"])
                self.profile_manager.update(profile_id, **update_values)
            if self.fiercyzombi_task_id:
                if result.get("runtime_repaired_only"):
                    details = "Minecraft / NeoForge восстановлен. Файлы сборки не менялись."
                elif result.get("full_reset"):
                    details = f"Полный сброс: заново загружено файлов {result.get('files_downloaded', 0)} · резервная копия создана."
                elif self._fiercyzombi_verify_active:
                    details = (f"Проверено файлов: {result.get('files_total', 0)} · скачано: {result.get('files_downloaded', 0)} · "
                               f"обновлено: {result.get('files_updated', 0)} · удалено: {result.get('files_removed', 0)}")
                elif result.get("settings_reset"):
                    details = f"Настроек восстановлено: {result.get('settings_files_reset', 0)} · удалено устаревших: {result.get('files_removed', 0)}"
                else:
                    details = (
                        f"Скачано: {result.get('files_downloaded', 0)} · заменено: {result.get('files_updated', 0)} · "
                        f"удалено: {result.get('files_removed', 0)} · сохранено пользовательских: {result.get('files_preserved', 0)}"
                    )
                self._update_download_task(
                    self.fiercyzombi_task_id, state="completed", progress=100,
                    details=details, speed_label="",
                )
            self._refresh_profiles()
            self._refresh_installed_versions()
            if profile_id == self.active_profile_id:
                self._refresh_mod_list()
            if profile_id == self.catalog_profile_id:
                self._refresh_catalog_project_states()
            self.fiercyzombi_progress.setValue(100)
            self.fiercyzombi_progress.hide()
            if result.get("runtime_repaired_only"):
                self._fiercyzombi_status_message = "Minecraft / NeoForge восстановлен. Файлы сборки и пользовательские настройки не менялись."
                self._notify(
                    "Игровое окружение восстановлено",
                    "Minecraft / NeoForge готовы к запуску. GitHub-манифест и файлы модпака не затрагивались.",
                    "success",
                )
            elif result.get("full_reset"):
                self._fiercyzombi_status_message = (
                    f"Полный сброс завершён · загружено файлов: {result.get('files_downloaded', 0)}. "
                    f"Резервная копия: {result.get('backup_directory', '')}"
                )
                self._notify(
                    "Полный сброс FiercyZombi завершён",
                    f"Официальная сборка загружена заново ({result.get('files_downloaded', 0)} файлов). "
                    f"Резервная копия находится здесь:\n{result.get('backup_directory', '')}",
                    "success", 10000,
                )
            elif self._fiercyzombi_verify_active:
                self._fiercyzombi_status_message = (
                    f"Проверено файлов: {result.get('files_total', 0)} · восстановлено: "
                    f"{result.get('files_downloaded', 0) + result.get('files_updated', 0)} · "
                    f"удалено устаревших: {result.get('files_removed', 0)} · "
                    f"сохранено пользовательских: {result.get('files_preserved', 0)}."
                )
                self._notify(
                    "Проверка файлов FiercyZombi завершена", self._fiercyzombi_status_message, "success",
                )
            elif result.get("settings_reset"):
                self._fiercyzombi_status_message = (
                    f"Настройки восстановлены · файлов: {result.get('settings_files_reset', 0)} · "
                    f"удалено устаревших: {result.get('files_removed', 0)}. Резервные копии сохранены."
                )
                self._notify(
                    "Настройки FiercyZombi сброшены",
                    f"Восстановлено файлов: {result.get('settings_files_reset', 0)}. "
                    f"Устаревших файлов настроек удалено: {result.get('files_removed', 0)}. "
                    "Моды, ресурспаки и сохранения не затронуты.",
                    "success",
                )
            elif not result.get("runtime_repaired_only"):
                self._fiercyzombi_status_message = (
                    f"Проверено · скачано {result.get('files_downloaded', 0)} · "
                    f"обновлено {result.get('files_updated', 0)} · удалено {result.get('files_removed', 0)} · "
                    f"сохранено пользовательских файлов {result.get('files_preserved', 0)}."
                )
                if result.get("manifest_stale"):
                    self._notify(
                        "FiercyZombi проверена по кэшированному манифесту",
                        str(result.get("manifest_warning") or "GitHub временно недоступен."),
                        "warning", 8000,
                    )
                elif result.get("installation_already_complete"):
                    self._notify("Обновлений FiercyZombi нет", "Сборка уже соответствует последнему манифесту. Личные файлы не затронуты.", "success")
                else:
                    self._notify(
                        "Обновление FiercyZombi завершено",
                        f"Новых файлов: {result.get('files_downloaded', 0)} · "
                        f"обновлено: {result.get('files_updated', 0)} · удалено: {result.get('files_removed', 0)}. "
                        f"Пользовательские изменения сохранены: {result.get('files_preserved', 0)}.",
                        "success",
                    )
            launch_after = self._fiercyzombi_launch_after_sync
            if launch_after and profile:
                account, button = launch_after
                self._start_launch(
                    str(result.get("installed_version_id") or profile.get("installed_version_id")),
                    self.game_root,
                    self.profile_manager.instance_dir(profile_id),
                    account, button,
                )
        except Exception as exc:
            log.exception("Не удалось завершить синхронизацию FiercyZombi")
            self._notify("Ошибка подготовки FiercyZombi", str(exc), "error", 8000)
        finally:
            self.fiercyzombi_task_id = ""
            self.fiercyzombi_profile_id = ""
            self._fiercyzombi_launch_after_sync = None
            self._fiercyzombi_reset_active = False
            self._fiercyzombi_full_reset_active = False
            self._fiercyzombi_verify_active = False
            self.fiercyzombi_progress.hide()
            self._refresh_fiercyzombi_card()

    def _fiercyzombi_failed(self, message: str) -> None:
        if self.fiercyzombi_task_id:
            self._update_download_task(self.fiercyzombi_task_id, state="failed", details=str(message)[:260], speed_label="")
        self._fiercyzombi_status_message = "Последняя операция завершилась ошибкой. Подробности в уведомлениях и логах."
        self.fiercyzombi_status.setText(self._fiercyzombi_status_message)
        self.fiercyzombi_progress.hide()
        self._notify("Ошибка FiercyZombi", str(message), "error", 9000)
        self.fiercyzombi_task_id = ""
        self.fiercyzombi_profile_id = ""
        self._fiercyzombi_launch_after_sync = None
        self._fiercyzombi_reset_active = False
        self._fiercyzombi_full_reset_active = False
        self._fiercyzombi_verify_active = False
        self._refresh_fiercyzombi_card()

    def _fiercyzombi_cancelled(self) -> None:
        if self.fiercyzombi_task_id:
            self._update_download_task(self.fiercyzombi_task_id, state="cancelled", details="Операция отменена пользователем.", speed_label="")
        self._fiercyzombi_status_message = "Операция отменена. Незавершённые временные файлы удалены."
        self.fiercyzombi_status.setText(self._fiercyzombi_status_message)
        self.fiercyzombi_progress.hide()
        self.fiercyzombi_task_id = ""
        self.fiercyzombi_profile_id = ""
        self._fiercyzombi_launch_after_sync = None
        self._fiercyzombi_reset_active = False
        self._fiercyzombi_full_reset_active = False
        self._fiercyzombi_verify_active = False
        self._refresh_fiercyzombi_card()

    def cancel_fiercyzombi(self) -> None:
        if self.fiercyzombi_worker and self.fiercyzombi_worker.isRunning():
            self.fiercyzombi_worker.cancel()
            if self.fiercyzombi_task_id:
                self._update_download_task(self.fiercyzombi_task_id, state="cancelling", details="Отменяем операцию…")

    def _fiercyzombi_worker_finished(self) -> None:
        worker = self.sender()
        if worker is self.fiercyzombi_worker:
            self.fiercyzombi_worker = None
        self._refresh_fiercyzombi_card()
