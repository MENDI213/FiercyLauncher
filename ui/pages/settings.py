"""Вкладка «Настройки»: рейка категорий, строки настроек, графика Minecraft, панель сохранения."""
from __future__ import annotations

import psutil
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFontDatabase, QKeySequence
from PyQt5.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QKeySequenceEdit, QLabel,
                             QLineEdit, QPushButton, QSlider, QStackedWidget, QVBoxLayout, QWidget)

from animations.transitions import TransitionStack
from config.appearance import COLOR_LABELS
from ui.controls import WheelSafeComboBox, WheelSafeSlider, WheelSafeSpinBox
from utils.path_utils import selected_base_from_root
from widgets.buttons import FancyButton
from widgets.cards import Divider, InfoBanner, SectionCard, SettingRow
from widgets.segmented import SegmentedControl
from widgets.switch import SwitchCheckBox

CATEGORIES = (("Лаунчер", "gear"), ("Minecraft", "cube"), ("Графика", "image"),
              ("Оформление", "palette"), ("Управление", "keyboard"))


class _Rail(QFrame):
    """Левая рейка категорий; на узком окне схлопывается до иконок."""

    def __init__(self, on_select, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsRail")
        self._buttons: list[FancyButton] = []
        self._on_select = on_select
        box = QVBoxLayout(self)
        box.setContentsMargins(10, 10, 10, 10)
        box.setSpacing(6)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for index, (text, icon) in enumerate(CATEGORIES):
            b = FancyButton(text)
            b.setObjectName("ChipButton")
            b.setCheckable(True)
            b.setIconName(icon)
            b.setMinimumHeight(44)
            b.setToolTip(text)
            b.clicked.connect(lambda _c=False, i=index: on_select(i))
            self.group.addButton(b, index)
            self._buttons.append(b)
            box.addWidget(b)
        box.addStretch(1)
        self._buttons[0].setChecked(True)
        self._compact = False
        self.setFixedWidth(210)

    def select(self, index: int) -> None:
        if 0 <= index < len(self._buttons):
            self._buttons[index].setChecked(True)

    def set_compact(self, compact: bool) -> None:
        if compact == self._compact:
            return
        self._compact = compact
        for b, (text, _i) in zip(self._buttons, CATEGORIES):
            b.setText("" if compact else text)
        self.setFixedWidth(64 if compact else 210)


class _Shell(QWidget):
    def __init__(self, rail: _Rail, parent=None):
        super().__init__(parent)
        self._rail = rail

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rail.set_compact(self.width() < 820)


def build_settings_page(win) -> QWidget:
    win._settings_search_targets = []
    win._settings_search_empty = []

    rail = _Rail(lambda i: win.settings_tabs.setCurrentIndex(i))
    shell = _Shell(rail)
    outer = QVBoxLayout(shell)
    outer.setContentsMargins(2, 4, 4, 4)
    outer.setSpacing(12)
    outer.addWidget(win._heading("ПАРАМЕТРЫ", "Настройки"))
    win.settings_search_edit = QLineEdit()
    win.settings_search_edit.setObjectName("SettingsSearch")
    win.settings_search_edit.setProperty("settingsTransient", True)
    win.settings_search_edit.setPlaceholderText("Поиск настройки")
    win.settings_search_edit.setClearButtonEnabled(True)
    win.settings_search_edit.setMinimumHeight(46)
    win.settings_search_edit.textChanged.connect(win._filter_settings_cards)
    outer.addWidget(win.settings_search_edit)

    body = QHBoxLayout()
    body.setSpacing(14)
    body.addWidget(rail)
    win.settings_tabs = TransitionStack()
    win.settings_tabs.setObjectName("SettingsCategoryTabs")
    win.settings_tabs.currentChanged.connect(rail.select)
    body.addWidget(win.settings_tabs, 1)
    outer.addLayout(body, 1)

    layouts = []
    for _text, _icon in CATEGORIES:
        scroll, lay = win._scroll_page(margins=(0, 0, 8, 16), spacing=14)
        win.settings_tabs.addWidget(scroll)
        layouts.append(lay)

    def add(cat: int, card: SectionCard, keywords: str) -> None:
        layouts[cat].addWidget(card)
        win._settings_search_targets.append((card, cat, keywords.casefold()))

    def browse_row(edit: QLineEdit, button: FancyButton) -> QWidget:
        holder = QWidget()
        h = QHBoxLayout(holder)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        h.addWidget(edit, 1)
        h.addWidget(button)
        return holder

    # ═══ 0 · ЛАУНЧЕР ═══════════════════════════════════════════════════
    storage = SectionCard("Папка данных", "Внутри создаётся каталог FiercyLauncher. Старые данные не удаляются.", "folder")
    win.game_dir_edit = QLineEdit(str(selected_base_from_root(win.game_root)))
    win.game_dir_edit.setPlaceholderText(r"Например D:\Games")
    win.game_dir_edit.setMinimumHeight(44)
    browse = win._button("Выбрать", icon="folder")
    browse.clicked.connect(win._browse_game_dir)
    storage.body.addWidget(browse_row(win.game_dir_edit, browse))
    win.resolved_root_label = QLabel(f"Используется: {win.game_root}")
    win.resolved_root_label.setObjectName("Muted")
    win.resolved_root_label.setWordWrap(True)
    win.resolved_root_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    storage.body.addWidget(win.resolved_root_label)
    add(0, storage, "папка каталог данные хранилище расположение диск путь перенос лаунчер")

    updates = SectionCard("Обновления", "", "refresh")
    win.auto_update_check = SwitchCheckBox()
    win.auto_update_check.setChecked(win.settings.value("updates/auto_install", True, type=bool))
    updates.body.addWidget(SettingRow("Автообновление", "Только проверенные подписью релизы.", win.auto_update_check))
    add(0, updates, "обновления версия github releases автоматическое обновление лаунчер")

    sources = SectionCard("Источники каталога", "Modrinth работает без ключа. Ключ CurseForge хранится в системном хранилище, не в настройках.", "package")
    win.curseforge_key_edit = QLineEdit()
    win.curseforge_key_edit.setEchoMode(QLineEdit.Password)
    win.curseforge_key_edit.setProperty("settingsTransient", True)
    win.curseforge_key_edit.setPlaceholderText("Ключ API CurseForge")
    win.curseforge_key_edit.setMinimumHeight(44)
    save_key = win._button("Сохранить", icon="check")
    save_key.clicked.connect(win._save_curseforge_key)
    sources.body.addWidget(browse_row(win.curseforge_key_edit, save_key))
    win.curseforge_key_status = QLabel("")
    win.curseforge_key_status.setObjectName("Muted")
    win.curseforge_key_status.setWordWrap(True)
    sources.body.addWidget(win.curseforge_key_status)
    add(0, sources, "curseforge ключ api источники каталог modrinth репозиторий")
    win._refresh_curseforge_key_status()

    discord = SectionCard("Discord", "", "spark")
    win.discord_check = SwitchCheckBox()
    win.discord_check.setProperty("settingsTransient", True)
    win.discord_check.setChecked(win.settings.value("discord/enabled", True, type=bool))
    discord.body.addWidget(SettingRow("Статус в Discord", "«Играет в FiercyLauncher» и текущий раздел.", win.discord_check))
    win.discord_status_label = QLabel("")
    win.discord_status_label.setObjectName("Muted")
    win.discord_status_label.setWordWrap(True)
    discord.body.addWidget(win.discord_status_label)
    add(0, discord, "discord rpc статус presence дискорд активность")

    # ═══ 1 · MINECRAFT ═════════════════════════════════════════════════
    java = SectionCard("Java", "Пусто — выберется автоматически.", "cpu")
    win.java_edit = QLineEdit(str(win.settings.value("game/java_path", "")))
    win.java_edit.setPlaceholderText("Автоматический выбор Java — рекомендуется")
    win.java_edit.setMinimumHeight(44)
    browse_java = win._button("Обзор", icon="folder")
    browse_java.clicked.connect(win._browse_java)
    java.body.addWidget(browse_row(win.java_edit, browse_java))
    win.auto_java_check = SwitchCheckBox()
    win.auto_java_check.setChecked(win.settings.value("game/auto_java", True, type=bool))
    java.body.addWidget(SettingRow("Авто-установка Java", "", win.auto_java_check))
    add(1, java, "java runtime джава путь автоматически")

    total_gb = max(4, int(psutil.virtual_memory().total // (1024 ** 3)))
    max_ram_gb = max(2, min(64, total_gb - 2))
    ram = SectionCard("Оперативная память", f"Всего {total_gb} ГБ, максимум {max_ram_gb} ГБ.", "zap")
    win.ram_value_label = QLabel()
    win.ram_value_label.setObjectName("AppearanceValue")
    win.ram_slider = WheelSafeSlider(Qt.Horizontal)
    win.ram_slider.setRange(2, max_ram_gb)
    win.ram_slider.setSingleStep(1)
    win.ram_slider.setPageStep(2)
    saved = int(win.settings.value("game/ram", min(6, max_ram_gb)))
    win.ram_slider.setValue(max(2, min(max_ram_gb, saved)))
    win.ram_slider.valueChanged.connect(win._update_ram_label)
    top = QHBoxLayout()
    caption = QLabel("Выделенная память")
    caption.setObjectName("RowTitle")
    top.addWidget(caption, 1)
    top.addWidget(win.ram_value_label)
    ram.body.addLayout(top)
    ram.body.addWidget(win.ram_slider)
    presets = QHBoxLayout()
    presets.setSpacing(8)
    win.ram_preset_group = QButtonGroup(win)
    win.ram_preset_group.setExclusive(True)
    win.ram_preset_buttons = {}
    for gb in (2, 4, 6, 8, 12, 16, 24):
        if gb > max_ram_gb:
            continue
        b = FancyButton(f"{gb} ГБ")
        b.setObjectName("RamPresetButton")
        b.setCheckable(True)
        b.setMinimumHeight(36)
        b.clicked.connect(lambda _c=False, v=gb: win.ram_slider.setValue(v))
        win.ram_preset_group.addButton(b, gb)
        win.ram_preset_buttons[gb] = b
        presets.addWidget(b)
    presets.addStretch(1)
    ram.body.addLayout(presets)
    win._update_ram_label(win.ram_slider.value())
    add(1, ram, "память ram гигабайты оперативная выделение xmx")

    jvm = SectionCard("JVM-аргументы", "Память не указывай — она задаётся ползунком.", "sliders")
    win.jvm_edit = QLineEdit(str(win.settings.value("game/jvm_arguments", "")))
    win.jvm_edit.setPlaceholderText("Например: -XX:+UseG1GC -XX:+UnlockExperimentalVMOptions")
    win.jvm_edit.setMinimumHeight(44)
    jvm.body.addWidget(win.jvm_edit)
    add(1, jvm, "jvm аргументы java параметры производительность сборщик мусора")

    versions = SectionCard("Версии", "", "list")
    win.show_snapshots_check = SwitchCheckBox()
    win.show_snapshots_check.setChecked(win.settings.value("versions/show_snapshots", False, type=bool))
    win.show_snapshots_check.toggled.connect(win._version_snapshot_setting_changed)
    versions.body.addWidget(SettingRow("Показывать снапшоты", "", win.show_snapshots_check))
    add(1, versions, "версия minecraft snapshot снапшоты предварительные")

    # ═══ 2 · ГРАФИКА MINECRAFT ═════════════════════════════════════════
    gfx = SectionCard("Графика Minecraft", "Пишется в options.txt выбранной сборки.", "image")
    win.graphics_preset_combo = WheelSafeComboBox()
    for text, value in (("Сбалансированный", "balanced"), ("Производительность", "performance"), ("Качество", "quality")):
        win.graphics_preset_combo.addItem(text, value)
    win.graphics_preset_combo.hide()
    seg = SegmentedControl([("Баланс", "sliders"), ("Производительность", "zap"), ("Качество", "spark")])
    win.graphics_preset_seg = seg
    seg.currentChanged.connect(lambda i: win.graphics_preset_combo.setCurrentIndex(i))
    win.graphics_preset_combo.currentIndexChanged.connect(lambda i: seg.setCurrent(i, emit=False))
    win.graphics_preset_combo.currentIndexChanged.connect(win._apply_graphics_preset)
    gfx.body.addWidget(win.graphics_preset_combo)
    gfx.body.addWidget(seg)
    win.graphics_summary = QLabel("")
    win.graphics_summary.setObjectName("Muted")
    gfx.body.addWidget(win.graphics_summary)
    add(2, gfx, "minecraft графика пресет производительность качество баланс")

    dist = SectionCard("Дальность и частота кадров", "", "cpu")
    win.render_distance_spin = WheelSafeSpinBox()
    win.render_distance_spin.setRange(2, 32)
    win.simulation_distance_spin = WheelSafeSpinBox()
    win.simulation_distance_spin.setRange(2, 32)
    win.max_fps_spin = WheelSafeSpinBox()
    win.max_fps_spin.setRange(30, 260)
    win.max_fps_spin.setSpecialValueText("30")
    for spin in (win.render_distance_spin, win.simulation_distance_spin, win.max_fps_spin):
        spin.setFixedWidth(120)
        spin.setMinimumHeight(40)
    dist.body.addWidget(SettingRow("Дальность прорисовки", "Чанки", win.render_distance_spin))
    dist.body.addWidget(Divider())
    dist.body.addWidget(SettingRow("Дальность симуляции", "Чанки", win.simulation_distance_spin))
    dist.body.addWidget(Divider())
    win.vsync_check = SwitchCheckBox()
    win.vsync_check.setChecked(True)
    dist.body.addWidget(SettingRow("Лимит FPS", "", win.max_fps_spin))
    dist.body.addWidget(Divider())
    dist.body.addWidget(SettingRow("VSync", "", win.vsync_check))
    add(2, dist, "прорисовка симуляция чанки fps кадры vsync вертикальная синхронизация")

    visual = SectionCard("Визуальные эффекты", "", "spark")
    win.graphics_mode_combo = WheelSafeComboBox()
    for label, value in (("Быстро", "0"), ("Красиво", "1"), ("Великолепно", "2")):
        win.graphics_mode_combo.addItem(label, value)
    win.particles_combo = WheelSafeComboBox()
    for label, value in (("Все", "0"), ("Уменьшено", "1"), ("Минимум", "2")):
        win.particles_combo.addItem(label, value)
    win.clouds_combo = WheelSafeComboBox()
    for label, value in (("Выкл.", "0"), ("Быстро", "1"), ("Красиво", "2")):
        win.clouds_combo.addItem(label, value)
    for c in (win.graphics_mode_combo, win.particles_combo, win.clouds_combo):
        c.setFixedWidth(190)
    visual.body.addWidget(SettingRow("Качество графики", "", win.graphics_mode_combo))
    visual.body.addWidget(Divider())
    visual.body.addWidget(SettingRow("Частицы", "", win.particles_combo))
    visual.body.addWidget(Divider())
    visual.body.addWidget(SettingRow("Облака", "", win.clouds_combo))
    add(2, visual, "качество графики частицы облака красиво быстро")
    win._load_minecraft_options()

    def refresh_summary(*_a):
        win.graphics_summary.setText(
            f"Итог: {win.render_distance_spin.value()} чанков · симуляция {win.simulation_distance_spin.value()} · "
            f"{win.max_fps_spin.value()} FPS · VSync {'вкл' if win.vsync_check.isChecked() else 'выкл'} · "
            f"{win.graphics_mode_combo.currentText().lower()}")

    for sig in (win.render_distance_spin.valueChanged, win.simulation_distance_spin.valueChanged,
                win.max_fps_spin.valueChanged, win.graphics_mode_combo.currentIndexChanged,
                win.vsync_check.toggled):
        sig.connect(refresh_summary)
    refresh_summary()
    win.graphics_preset_seg.setCurrent(win.graphics_preset_combo.currentIndex(), emit=False, animate=False)

    # ═══ 3 · ОФОРМЛЕНИЕ ════════════════════════════════════════════════
    theme_card = SectionCard("Тема", "", "palette")
    win.theme_combo = WheelSafeComboBox()
    for label, value in (("Глубокая ночь", "dark"), ("Светлая", "light"), ("Neon", "neon"), ("Emerald", "emerald"),
                         ("Crimson", "crimson"), ("Ocean", "ocean"), ("Мой стиль", "custom")):
        win.theme_combo.addItem(label, value)
    win.theme_combo.setCurrentIndex(max(0, win.theme_combo.findData(str(win.settings.value("appearance/theme", "dark")))))
    win.theme_combo.currentIndexChanged.connect(win._appearance_preset_changed)
    win.theme_combo.setFixedWidth(220)
    theme_card.body.addWidget(SettingRow("Цветовая схема", "", win.theme_combo))
    add(3, theme_card, "внешний вид тема стиль палитра пресет")

    colors = SectionCard("Палитра", "", "palette")
    win.appearance_color_buttons = {}
    grid = QGridLayout()
    grid.setHorizontalSpacing(18)
    grid.setVerticalSpacing(10)
    for index, (key, label) in enumerate(COLOR_LABELS.items()):
        row, col = divmod(index, 2)
        h = QHBoxLayout()
        name = QLabel(label)
        name.setWordWrap(True)
        h.addWidget(name, 1)
        button = QPushButton(win.appearance_palette.get(key, "#000000"))
        button.setObjectName("ColorButton")
        button.setCursor(Qt.PointingHandCursor)
        button.setMinimumWidth(96)
        button.setMinimumHeight(34)
        button.clicked.connect(lambda _c=False, token=key: win._choose_appearance_color(token))
        win.appearance_color_buttons[key] = button
        h.addWidget(button)
        cell = QWidget()
        cell.setLayout(h)
        h.setContentsMargins(0, 0, 0, 0)
        grid.addWidget(cell, row, col)
    colors.body.addLayout(grid)
    add(3, colors, "цвета палитра акцент фон текст границы выделение")

    geometry = SectionCard("Геометрия", "", "sliders")
    win.appearance_sliders = {}
    sgrid = QGridLayout()
    sgrid.setHorizontalSpacing(24)
    sgrid.setVerticalSpacing(12)
    for index, (key, label, mn, mx) in enumerate((
            ("window_radius", "Скругление окна", 0, 36), ("card_radius", "Скругление карточек", 0, 32),
            ("button_radius", "Скругление кнопок", 0, 28), ("control_radius", "Скругление полей", 0, 24),
            ("density", "Плотность интерфейса (%)", 75, 130), ("sidebar_width", "Ширина боковой панели", 190, 330),
            ("titlebar_height", "Высота верхней панели", 48, 100), ("shadow_strength", "Сила теней (%)", 0, 100),
            ("panel_opacity", "Непрозрачность карточек (%)", 35, 100))):
        row, col = divmod(index, 2)
        v = QVBoxLayout()
        v.setSpacing(4)
        line = QHBoxLayout()
        cap = QLabel(label)
        cap.setWordWrap(True)
        value_label = QLabel(str(win.appearance_geometry.get(key, mn)))
        value_label.setObjectName("AppearanceValue")
        line.addWidget(cap, 1)
        line.addWidget(value_label)
        slider = WheelSafeSlider(Qt.Horizontal)
        slider.setRange(mn, mx)
        slider.setValue(int(win.appearance_geometry.get(key, mn)))
        slider.valueChanged.connect(lambda val, k=key, out=value_label: win._appearance_slider_changed(k, val, out))
        slider.sliderReleased.connect(win._appearance_adjusted)
        v.addLayout(line)
        v.addWidget(slider)
        cell = QWidget()
        cell.setLayout(v)
        v.setContentsMargins(0, 0, 0, 0)
        sgrid.addWidget(cell, row, col)
        win.appearance_sliders[key] = slider
    geometry.body.addLayout(sgrid)
    add(3, geometry, "размеры геометрия скругление плотность ширина панели высота заголовка тени прозрачность")

    effects = SectionCard("Эффекты, фон и шрифт", "", "spark")
    flags = (("gradient_check", "Градиентные кнопки", "", "gradients", True),
             ("background_gradient_check", "Градиент фона", "", "background_gradient", True),
             ("shadows_check", "Тени карточек", "", "shadows", True),
             ("low_effects_check", "Слабый ПК", "Отключает анимации.", "low_effects", True))
    for i, (attr, title, desc, key, default) in enumerate(flags):
        box = SwitchCheckBox()
        box.setChecked(bool(win.appearance_geometry.get(key, default)))
        box.toggled.connect(win._appearance_adjusted)
        setattr(win, attr, box)
        if i:
            effects.body.addWidget(Divider())
        effects.body.addWidget(SettingRow(title, desc, box))
    effects.body.addWidget(Divider())
    win.background_image_label = QLabel("Стандартный фон Fiercy")
    win.background_image_label.setObjectName("Muted")
    win.background_image_label.setWordWrap(True)
    wp = QHBoxLayout()
    wp.setSpacing(8)
    choose = win._button("Выбрать фото", icon="image")
    choose.clicked.connect(win.choose_background_image)
    clear = win._button("Убрать", danger=True)
    clear.clicked.connect(win.clear_background_image)
    wp.addWidget(choose)
    wp.addWidget(clear)
    holder = QWidget()
    holder.setLayout(wp)
    wp.setContentsMargins(0, 0, 0, 0)
    effects.body.addWidget(SettingRow("Фоновое изображение", "", holder))
    effects.body.addWidget(win.background_image_label)
    effects.body.addWidget(Divider())
    win.font_combo = WheelSafeComboBox()
    win.font_combo.setEditable(False)
    win.font_combo.setFixedWidth(220)
    win.font_combo.addItems(sorted(set(QFontDatabase().families()), key=str.casefold))
    wanted = str(win.appearance_geometry.get("font_family", "Segoe UI"))
    idx = win.font_combo.findText(wanted, Qt.MatchFixedString)
    if idx < 0:
        win.font_combo.addItem(wanted)
        idx = win.font_combo.findText(wanted, Qt.MatchFixedString)
    win.font_combo.setCurrentIndex(max(0, idx))
    win.font_combo.currentIndexChanged.connect(lambda _i: win._appearance_adjusted())
    effects.body.addWidget(SettingRow("Шрифт интерфейса", "", win.font_combo))
    reset = win._button("Сбросить оформление", ghost=True, icon="refresh")
    reset.clicked.connect(win._reset_appearance)
    effects.body.addWidget(reset, 0, Qt.AlignLeft)
    add(3, effects, "эффекты производительность градиент фон изображение wallpaper фото шрифт тени слабый пк")

    # ═══ 4 · УПРАВЛЕНИЕ ════════════════════════════════════════════════
    keys = SectionCard("Горячие клавиши", "", "keyboard")
    win.hotkeys_enabled_check = SwitchCheckBox()
    win.hotkeys_enabled_check.setChecked(win.settings.value("hotkeys/enabled", True, type=bool))
    win.advanced_hotkeys_check = SwitchCheckBox()
    win.advanced_hotkeys_check.setChecked(win.settings.value("hotkeys/advanced", False, type=bool))
    win.advanced_hotkeys_check.setEnabled(win.hotkeys_enabled_check.isChecked())
    keys.body.addWidget(SettingRow("Горячие клавиши", "", win.hotkeys_enabled_check))
    keys.body.addWidget(Divider())
    keys.body.addWidget(SettingRow("Переназначение", "Разрешает менять сочетания ниже.", win.advanced_hotkeys_check))
    hgrid = QGridLayout()
    hgrid.setHorizontalSpacing(18)
    hgrid.setVerticalSpacing(10)
    win.hotkey_edits = {}
    for index, (key, label, default) in enumerate((
            ("page_game", "Открыть «Игра»", "Ctrl+1"), ("page_mods", "Открыть «Моды и сборки»", "Ctrl+2"),
            ("page_city", "Открыть «FiercyCity»", "Ctrl+3"), ("page_settings", "Открыть «Настройки»", "Ctrl+4"),
            ("page_updates", "Открыть «Обновления и логи»", "Ctrl+5"), ("launch", "Запустить выбранную игру", "F5"),
            ("downloads", "Центр загрузок", "Ctrl+J"), ("notifications", "Уведомления", "Ctrl+Shift+N"),
            ("search", "Поиск модов", "Ctrl+F"), ("back", "Назад", "Alt+Left"), ("forward", "Вперёд", "Alt+Right"))):
        row, col = divmod(index, 2)
        v = QVBoxLayout()
        v.setSpacing(3)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(QLabel(label))
        editor = QKeySequenceEdit()
        editor.setKeySequence(QKeySequence(str(win.settings.value(f"hotkeys/{key}", default))))
        editor.setToolTip("Кликни по полю и нажми новое сочетание. Пустое поле отключает действие.")
        editor.setEnabled(win.hotkeys_enabled_check.isChecked() and win.advanced_hotkeys_check.isChecked())
        editor.keySequenceChanged.connect(win._hotkey_key_changed)
        win.hotkey_edits[key] = editor
        v.addWidget(editor)
        cell = QWidget()
        cell.setLayout(v)
        hgrid.addWidget(cell, row, col)
    keys.body.addLayout(hgrid)
    win.hotkeys_enabled_check.toggled.connect(win._hotkeys_master_changed)
    win.advanced_hotkeys_check.toggled.connect(win._hotkeys_advanced_changed)
    add(4, keys, "горячие клавиши клавиатура управление сочетания ctrl esc мышь")

    for index, lay in enumerate(layouts):
        empty = QLabel("Ничего не найдено в этой категории. Измени поисковый запрос.")
        empty.setObjectName("Muted")
        empty.setAlignment(Qt.AlignCenter)
        empty.hide()
        lay.addWidget(empty)
        lay.addStretch(1)
        win._settings_search_empty.append(empty)

    # ── панель сохранения ────────────────────────────────────────────────
    win.settings_save_bar = QFrame()
    win.settings_save_bar.setObjectName("SaveBar")
    sb = QHBoxLayout(win.settings_save_bar)
    sb.setContentsMargins(18, 10, 12, 10)
    win.settings_dirty_label = QLabel("Все настройки сохранены")
    win.settings_dirty_label.setObjectName("DirtyLabel")
    sb.addWidget(win.settings_dirty_label, 1)
    win.save_settings_button = win._button("Сохранить все настройки", primary=True, icon="check")
    win.save_settings_button.clicked.connect(win.save_settings)
    sb.addWidget(win.save_settings_button)
    outer.addWidget(win.settings_save_bar)
    win._refresh_appearance_color_buttons()
    win._refresh_background_image_preview()
    return shell
