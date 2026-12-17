# FiercyLauncher — редизайн 1.0.2.5

Стек не менялся: **PyQt5** (вся логика запуска, FiercyZombi, синхронизация, обновления и проверки целостности сохранена без изменений поведения).

## Установка и запуск
```
pip install -r requirements.txt
python main.py
```
Минимум для работы: `pip install PyQt5 minecraft-launcher-lib requests packaging psutil keyring certifi pypresence`
Сборка exe: `pyinstaller launcher.spec`

## Discord Rich Presence
1. https://discord.com/developers/applications → New Application, имя **FiercyLauncher** (Discord покажет «Играет в FiercyLauncher»).
2. Скопируй *Application ID* в `config/discord.json` (`application_id`) или в переменную `FIERCY_DISCORD_APP_ID`.
3. Rich Presence → Art Assets: загрузи картинки с ключами из `config/discord.json` → `assets` (`fiercy_logo`, `minecraft`, `fiercyzombi`, `launcher`, `play`, `mods`, `city`, `settings`, `updates`).
4. Включение/выключение — Настройки → Лаунчер → Discord Rich Presence.

Без Application ID или без запущенного Discord лаунчер работает как обычно: RPC молча отключён или ждёт Discord (повтор 5 → 60 с).
Статусы: в лаунчере · раздел (Игра / Моды и сборки / FiercyCity / Настройки / Обновления) · выбирает версию · запускает Minecraft · в игре (с таймером; FiercyZombi выделен отдельно).

## Структура
```
main.py, update_helper.py, fiercy_setup.py, set_version.py, package_release.py   # точки входа и инструменты
ui/            main_window.py, title_bar.py, helpers.py, rows.py, controls.py, modrinth_ui.py, activity_drawer.py
  pages/       game.py, mods.py, city.py, settings.py, updates.py          # новые вкладки
  controllers/ game, profiles, mods, imports, settings, city, updates, activity, shell, presence   # логика окна
widgets/       buttons, cards, nav, segmented, switch, progress, hero, icons (SVG), toast, window_controls, ...
animations/    easing.py, animator.py, transitions.py                       # единая система движения
styles/        tokens.py, qss.py, theme_state.py                            # токены, QSS, палитра времени выполнения
core/          minecraft_service, mod_service, fiercy_pack*, profile_manager, ...
services/      github_service, update_download, remote_sources, fiercycity_catalog, tls_bootstrap, discord_rpc
utils/         file_utils, path_utils, image_utils, logging_setup, version_metadata, resources
config/        appearance.py, app_config.py, discord.json, version.py
assets/, content/, tests/
```

## Анимации
Все кривые — в `animations/easing.py` (OUT / IN_OUT / IN / SPRING), длительности — `styles/tokens.py`.
`Tween` — единый примитив для hover/press/focus; `TransitionStack` — переход между экранами (снимок + сдвиг + растворение).
При включённом «Режиме слабого ПК» все анимации применяются мгновенно.

## Тесты
`QT_QPA_PLATFORM=offscreen pytest -q` — 201 тест, включая запуск настоящего окна, источники каталога, подпись релизов и пинг сервера.

## Новое в этой версии
* **Каталог:** Modrinth · CurseForge · Fiercy (сайт). Ключ CurseForge: `config/secrets.local.json`, переменная `FIERCY_CURSEFORGE_API_KEY` или Настройки → Лаунчер → Источники.
* **Сервер:** карточка на вкладке «Игра» — онлайн, копирование адреса. Домен можно закрыть удалённо (`server.enabled=false` в удалённом launcher.json) или убрав DNS-запись; прямой IP админа — только в `config/server.local.json`.
* **Безопасность:** подпись релизов Ed25519, фильтр внешних ссылок, запрет опасных JVM-флагов, проверка файлов сайта по SHA-256.
* **Установщик и подпись:** `docs/INSTALLER_AND_SIGNING.md`.
