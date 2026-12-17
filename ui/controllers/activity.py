from __future__ import annotations

import json

import logging
import re
import uuid
import time
from pathlib import Path



log = logging.getLogger("fiercy.ui")



class ActivityMixin:
    """Логика раздела «activity» (вынесена из прежнего монолитного LauncherWindow)."""

    def _load_notification_history(self) -> list[dict]:
        try:
            raw = self.settings.value("notifications/history", "[]")
            records = json.loads(str(raw or "[]"))
            if isinstance(records, list):
                return [dict(item) for item in records[-100:] if isinstance(item, dict)]
        except (TypeError, ValueError):
            log.warning("История уведомлений повреждена; будет создана новая.")
        return []

    def _load_notification_filters(self) -> dict:
        defaults = {"info": True, "success": True, "warning": True, "error": True}
        try:
            raw = self.settings.value("notifications/filters", "")
            saved = json.loads(str(raw)) if raw else {}
            if isinstance(saved, dict):
                defaults.update({key: bool(saved.get(key, True)) for key in defaults})
        except (TypeError, ValueError):
            pass
        return defaults

    def _persist_notifications(self) -> None:
        self.settings.setValue("notifications/history", json.dumps(self._notifications[-100:], ensure_ascii=False))
        self.settings.sync()

    def _update_notification_counter(self) -> None:
        unread = sum(1 for item in self._notifications
                     if not item.get("read", False)
                     and self._notification_filters.get(str(item.get("kind", "info")), True))
        if hasattr(self, "title_bar"):
            self.title_bar.notifications_button.set_count(unread)
            self.title_bar.notifications_button.setToolTip(f"История уведомлений · непрочитано: {unread}")

    def _refresh_notifications(self) -> None:
        if hasattr(self, "activity_drawer"):
            self.activity_drawer.update_notifications(self._notifications)
        self._update_notification_counter()

    def _set_notification_filters(self, filters: dict) -> None:
        self._notification_filters = {key: bool(filters.get(key, True))
                                      for key in ("info", "success", "warning", "error")}
        self.settings.setValue("notifications/filters", json.dumps(self._notification_filters))
        self.settings.sync()
        self._refresh_notifications()

    def _mark_notification_read(self, notification_id: str) -> None:
        changed = False
        for item in self._notifications:
            if str(item.get("id", "")) == str(notification_id) and not item.get("read", False):
                item["read"] = True
                changed = True
                break
        if changed:
            self._persist_notifications()
            self._refresh_notifications()

    def _clear_all_notifications(self) -> None:
        """Remove the complete notification history and reset the unread counter."""
        if not self._notifications:
            self._refresh_notifications()
            return
        self._notifications.clear()
        self._persist_notifications()
        self._refresh_notifications()

    def toggle_downloads(self) -> None:
        if not hasattr(self, "activity_drawer"):
            return
        if self.activity_drawer.isVisible() and self.activity_drawer.pages.currentIndex() == 0:
            self.activity_drawer.hide()
            return
        self._position_activity_drawer()
        self.activity_drawer.show_downloads()
        self._refresh_activity_drawer()

    def toggle_notifications(self) -> None:
        if not hasattr(self, "activity_drawer"):
            return
        if self.activity_drawer.isVisible() and self.activity_drawer.pages.currentIndex() == 1:
            self.activity_drawer.hide()
            return
        self._position_activity_drawer()
        self.activity_drawer.show_notifications()
        self._refresh_notifications()

    def _position_activity_drawer(self) -> None:
        drawer = getattr(self, "activity_drawer", None)
        if drawer is None:
            return
        parent = self.window_root
        width = min(408, max(300, parent.width() - 24))
        drawer.setFixedWidth(width)
        drawer.setFixedHeight(max(240, parent.height() - 24))
        drawer.move(max(12, parent.width() - width - 12), 12)

    def _schedule_activity_refresh(self) -> None:
        if hasattr(self, "_activity_refresh_timer") and not self._activity_refresh_timer.isActive():
            self._activity_refresh_timer.start()

    def _refresh_activity_drawer(self) -> None:
        drawer = getattr(self, "activity_drawer", None)
        if drawer is None:
            return
        safe_tasks = []
        for task in self._download_tasks.values():
            safe_tasks.append({key: value for key, value in task.items()
                               if key not in {"control", "worker", "cancel_callback"}})
        drawer.update_downloads(safe_tasks)
        active = sum(1 for item in safe_tasks if item.get("state") in {"queued", "downloading", "paused", "cancelling"})
        if hasattr(self, "downloads_button"):
            self.downloads_button.setText(f"Загрузки  ·  {active}" if active else "Загрузки")
        self._update_notification_counter()
        if drawer.isVisible():
            self._position_activity_drawer()

    def _register_download_task(self, task_id: str, title: str, details: str = "",
                                control=None, worker=None, cancel_callback=None, state: str = "queued") -> None:
        self._download_tasks[str(task_id)] = {
            "id": str(task_id), "title": str(title), "details": str(details),
            "state": state, "state_label": {"queued": "В очереди", "downloading": "Скачивается"}.get(state, state),
            "progress": -1, "speed_label": "", "can_pause": bool(control is not None),
            "control": control, "worker": worker, "cancel_callback": cancel_callback,
        }
        if worker is not None:
            self._download_task_workers[str(task_id)] = worker
        self._schedule_activity_refresh()

    def _update_download_task(self, task_id: str, **changes) -> None:
        task = self._download_tasks.get(str(task_id))
        if task is None:
            return
        task.update(changes)
        labels = {"queued": "В очереди", "downloading": "Скачивается", "paused": "На паузе",
                  "cancelling": "Останавливается", "completed": "Готово", "failed": "Ошибка",
                  "cancelled": "Отменено"}
        task["state_label"] = labels.get(task.get("state"), str(task.get("state", "")))
        if task.get("state") in {"completed", "failed", "cancelled"}:
            task["can_pause"] = False
            task["worker"] = None
            task["control"] = None
            task["cancel_callback"] = None
            self._download_task_workers.pop(str(task_id), None)
        self._schedule_activity_refresh()

    def _parse_download_progress(self, task_id: str, message: str, percent: int = -1) -> None:
        text = str(message or "")
        state = self._download_tasks.get(str(task_id), {}).get("state", "downloading")
        match = re.search(r"(?P<pct>\d{1,3})%\s*·\s*(?P<done>[\d.,]+)\s*/\s*(?P<total>[\d.,]+)\s*МБ.*?(?P<speed>[\d.,]+)\s*МБ/с", text)
        speed_match = re.search(r"(?P<speed>[\d.,]+)\s*МБ/с", text)
        if match:
            parsed_pct = int(match.group("pct"))
            speed = match.group("speed").replace(",", ".")
            details = text[:260]
            self._update_download_task(task_id, progress=parsed_pct, details=details,
                                      speed_label=f"{speed} МБ/с")
        else:
            speed_label = f"{speed_match.group('speed').replace(',', '.')} МБ/с" if speed_match else ""
            self._update_download_task(task_id, progress=max(-1, min(100, int(percent))),
                                      details=text[:260], speed_label=speed_label)
        if state == "paused":
            self._update_download_task(task_id, state="paused")

    def _set_download_speed_limit(self, megabytes_per_second: int) -> None:
        limit = max(0, min(1000, int(megabytes_per_second or 0)))
        self.download_rate_limiter.set_limit_mbps(limit)
        self.settings.setValue("downloads/max_speed_mbps", limit)
        self.settings.sync()
        log.info("Ограничение скорости загрузки: %s", "без лимита" if limit == 0 else f"{limit} МБ/с")

    def pause_download_task(self, task_id: str) -> None:
        task = self._download_tasks.get(str(task_id))
        if not task or task.get("state") not in {"downloading", "paused"}:
            return
        control = task.get("control")
        worker = task.get("worker")
        if task.get("state") == "paused":
            if control is not None:
                control.resume()
            elif worker is not None and callable(getattr(worker, "resume", None)):
                worker.resume()
            self._update_download_task(task_id, state="downloading")
        else:
            if control is not None:
                control.pause()
            elif worker is not None and callable(getattr(worker, "pause", None)):
                worker.pause()
            else:
                self._notify("Пауза не поддерживается", "Эту операцию нельзя приостановить на текущем этапе.", "warning")
                return
            self._update_download_task(task_id, state="paused")

    def resume_download_task(self, task_id: str) -> None:
        task = self._download_tasks.get(str(task_id))
        if not task or task.get("state") != "paused":
            return
        control = task.get("control")
        worker = task.get("worker")
        if control is not None:
            control.resume()
        elif worker is not None and callable(getattr(worker, "resume", None)):
            worker.resume()
        self._update_download_task(task_id, state="downloading")

    def cancel_download_task(self, task_id: str) -> None:
        task = self._download_tasks.get(str(task_id))
        if task is None:
            return
        if task.get("state") in {"completed", "failed", "cancelled"}:
            self.remove_download_task(task_id)
            return
        callback = task.get("cancel_callback")
        if callable(callback):
            callback(str(task_id))
            return
        worker = task.get("worker")
        if worker is not None and callable(getattr(worker, "cancel", None)):
            worker.cancel()
            self._update_download_task(task_id, state="cancelling", details="Останавливаем загрузку…")

    def remove_download_task(self, task_id: str) -> None:
        task = self._download_tasks.get(str(task_id))
        if task is None:
            return
        if task.get("state") in {"queued", "downloading", "paused", "cancelling"}:
            self.cancel_download_task(task_id)
            return
        self._download_tasks.pop(str(task_id), None)
        self._download_task_workers.pop(str(task_id), None)
        self._schedule_activity_refresh()

    def _notify(self, title: str, message: str, kind: str = "info", duration: int = 4500):
        kind = kind if kind in {"info", "success", "warning", "error"} else "info"
        log_method = logging.error if kind == "error" else (logging.warning if kind == "warning" else logging.info)
        log_method("%s: %s", title, message.replace("\n", " | "))
        record = {
            "id": uuid.uuid4().hex,
            "time": time.time(),
            "time_label": time.strftime("%d.%m.%Y %H:%M", time.localtime()),
            "title": str(title)[:100], "message": str(message)[:1000],
            "kind": kind, "read": False,
        }
        self._notifications.append(record)
        self._notifications = self._notifications[-100:]
        self._persist_notifications()
        self._refresh_notifications()
        if hasattr(self, "toast") and self._notification_filters.get(kind, True):
            self.toast.show_message(title, message, kind, duration)
