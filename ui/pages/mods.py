"""Вкладка «Моды и сборки»: каталог · мои сборки (master-detail) · создание."""
from __future__ import annotations

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import (QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QMenu, QPushButton, QScroller, QSizePolicy, QVBoxLayout, QWidget)

from animations.transitions import TransitionStack
from ui.controls import SmoothListWidget, SmoothScrollArea, WheelSafeComboBox
from ui.mod_list import InstalledModsView
from ui.modrinth_ui import ModrinthCatalogWidget
from widgets.buttons import IconButton
from widgets.cards import Card, EmptyState, InfoBanner, ResponsiveColumns, SectionCard, SettingRow
from widgets.progress import GlowProgressBar
from widgets.segmented import SegmentedControl
from widgets.switch import SwitchCheckBox

LOADERS = (("Vanilla", "vanilla"), ("Fabric", "fabric"), ("Forge", "forge"),
           ("NeoForge", "neoforge"), ("Quilt", "quilt"))


def _search_field(placeholder: str) -> QLineEdit:
    edit = QLineEdit()
    edit.setObjectName("SearchField")
    edit.setPlaceholderText(placeholder)
    edit.setClearButtonEnabled(True)
    edit.setMinimumHeight(44)
    return edit


def _combo(min_h: int = 42) -> WheelSafeComboBox:
    combo = WheelSafeComboBox()
    combo.setMinimumHeight(min_h)
    combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return combo


def build_mods_page(win) -> QWidget:
    shell = QWidget()
    outer = QVBoxLayout(shell)
    outer.setContentsMargins(2, 4, 4, 4)
    outer.setSpacing(14)

    header = win._heading("БИБЛИОТЕКА", "Моды и сборки")
    outer.addWidget(header)
    win.workspace_switch = SegmentedControl([("Каталог", "search"), ("Мои сборки", "cube"), ("Создать", "plus")])
    outer.addWidget(win.workspace_switch)

    win.profile_workspace = TransitionStack()
    win.profile_workspace.setObjectName("ProfileWorkspace")
    outer.addWidget(win.profile_workspace, 1)

    win.profile_workspace.addWidget(_build_catalog(win))      # 0
    win.profile_workspace.addWidget(_build_mine(win))         # 1
    win.profile_workspace.addWidget(_build_create(win))       # 2

    win.workspace_switch.currentChanged.connect(win._switch_profile_workspace)
    win.profile_workspace.currentChanged.connect(win._profile_workspace_changed)
    win._switch_profile_workspace(0, search=False)
    return shell


# ════════════════════════════════════════════════════════════════ каталог
def _build_catalog(win) -> QWidget:
    page = QWidget()
    box = QVBoxLayout(page)
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(12)

    win.catalog_source = str(win.settings.value("catalog/source", "modrinth"))
    if win.catalog_source not in ("modrinth", "curseforge", "fiercy", "ftb"):
        win.catalog_source = "modrinth"
    win.catalog_controls_widget = QWidget()
    win.catalog_controls_widget.setObjectName("ModrinthCatalogControls")
    controls = QVBoxLayout(win.catalog_controls_widget)
    controls.setContentsMargins(0, 0, 0, 0)
    controls.setSpacing(10)

    target = Card()
    t = QHBoxLayout(target)
    t.setContentsMargins(16, 12, 16, 12)
    t.setSpacing(12)
    label = QLabel("В СБОРКУ")
    label.setObjectName("SectionTitle")
    t.addWidget(label)
    win.catalog_profile_combo = _combo(40)
    win.catalog_profile_combo.setMinimumWidth(260)
    win.catalog_profile_combo.setToolTip("Сборка, в папку которой будут установлены моды, ресурспаки и шейдеры.")
    win.catalog_profile_combo.currentIndexChanged.connect(win._catalog_profile_changed)
    t.addWidget(win.catalog_profile_combo, 2)
    win.catalog_target_hint = QLabel("Выбери сборку для установки.")
    win.catalog_target_hint.setObjectName("Muted")
    win.catalog_target_hint.setWordWrap(True)
    t.addWidget(win.catalog_target_hint, 3)
    controls.addWidget(target)

    # Скрытый комбобокс хранит текущий тип; кнопки-«таблетки» синхронизированы с ним.
    win.mod_content_type_combo = WheelSafeComboBox()
    for text, value in (("Готовые сборки", "modpack"), ("Моды", "mod"),
                        ("Ресурспаки", "resourcepack"), ("Шейдеры", "shader")):
        win.mod_content_type_combo.addItem(text, value)
    win.mod_content_type_combo.hide()
    win.mod_type_button_group = QButtonGroup(win)
    win.mod_type_button_group.setExclusive(True)
    win.mod_type_buttons = {}
    filters = QHBoxLayout()
    filters.setSpacing(8)
    for index, (text, value) in enumerate((("Моды", "mod"), ("Ресурспаки", "resourcepack"),
                                           ("Шейдеры", "shader"), ("Сборки", "modpack"))):
        button = QPushButton(text)
        button.setObjectName("ModTypeFilter")
        button.setCheckable(True)
        button.setMinimumHeight(40)
        button.setCursor(Qt.PointingHandCursor)
        button.setFocusPolicy(Qt.NoFocus)
        win.mod_type_button_group.addButton(button, index)
        win.mod_type_buttons[value] = button
        filters.addWidget(button, 1)
        button.clicked.connect(lambda checked=False, v=value: win._select_mod_content_type(v))
    win.mod_type_buttons["modpack"].setChecked(True)
    win._set_combo_value(win.mod_content_type_combo, "modpack")
    win.mod_sort_combo = WheelSafeComboBox()
    for text, value in (("По загрузкам", "downloads"), ("Популярные", "follows"),
                        ("Новинки", "newest"), ("Недавно обновлялись", "updated")):
        win.mod_sort_combo.addItem(text, value)
    win.mod_sort_combo.setMinimumHeight(40)
    win.mod_sort_combo.setMinimumWidth(150)
    win.catalog_source_combo = WheelSafeComboBox()
    win.catalog_source_combo.setMinimumHeight(40)
    win.catalog_source_combo.setMinimumWidth(130)
    for label, value in (('Modrinth', 'modrinth'), ('CurseForge', 'curseforge'), ('Fiercy', 'fiercy'), ('FTB', 'ftb')):
        win.catalog_source_combo.addItem(label, value)
    win.catalog_source_combo.setCurrentIndex(win.catalog_source_combo.findData(win.catalog_source))
    win.catalog_source_combo.currentIndexChanged.connect(win._catalog_source_changed)
    filters.addWidget(win.catalog_source_combo)
    filters.addWidget(win.mod_sort_combo)
    controls.addLayout(filters)

    search_row = QHBoxLayout()
    search_row.setSpacing(10)
    win.mod_search_edit = _search_field("Поиск")
    search_row.addWidget(win.mod_search_edit, 1)
    search_button = win._button("Найти", primary=True, icon="search")
    search_button.clicked.connect(win.search_mods)
    search_row.addWidget(search_button)
    controls.addLayout(search_row)
    box.addWidget(win.catalog_controls_widget)

    win.mod_catalog_widget = ModrinthCatalogWidget()
    win.mod_catalog_widget.setMinimumHeight(340)
    win.mod_catalog_widget.projectDetailsRequested.connect(win.open_modrinth_project_details)
    win.mod_catalog_widget.installRequested.connect(win.install_modrinth_project)
    win.mod_catalog_widget.removeRequested.connect(win.remove_modrinth_project)
    win.mod_catalog_widget.cancelRequested.connect(win.cancel_modrinth_install)
    win.mod_catalog_widget.loadMoreRequested.connect(lambda: win.search_mods(load_more=True))
    win.mod_catalog_stack = TransitionStack()
    win.mod_catalog_stack.setObjectName("ModrinthContentStack")
    win.mod_catalog_page = QWidget()
    inner = QVBoxLayout(win.mod_catalog_page)
    inner.setContentsMargins(0, 0, 0, 0)
    inner.setSpacing(6)
    inner.addWidget(win.mod_catalog_widget, 1)
    win.mod_status_label = QLabel("")
    win.mod_status_label.setObjectName("Muted")
    win.mod_status_label.setWordWrap(True)
    inner.addWidget(win.mod_status_label)
    win.mod_catalog_stack.addWidget(win.mod_catalog_page)
    box.addWidget(win.mod_catalog_stack, 1)

    win.mod_search_timer = QTimer(win)
    win.mod_search_timer.setSingleShot(True)
    win.mod_search_timer.setInterval(450)
    win.mod_search_timer.timeout.connect(win.search_mods)
    win.mod_search_edit.textChanged.connect(lambda _t: win.mod_search_timer.start())
    win.mod_search_edit.returnPressed.connect(win.search_mods)
    win.mod_content_type_combo.currentIndexChanged.connect(win._catalog_filters_changed)
    win.mod_sort_combo.currentIndexChanged.connect(win._catalog_filters_changed)
    return page


# ════════════════════════════════════════════════════════════════ мои сборки
def _build_mine(win) -> QWidget:
    page = QWidget()
    row = QHBoxLayout(page)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)

    # ── слева: компактный список сборок ──────────────────────────────────
    left = Card()
    left.setFixedWidth(258)
    lb = QVBoxLayout(left)
    lb.setContentsMargins(10, 10, 10, 10)
    lb.setSpacing(8)
    win.profiles_combo = WheelSafeComboBox()
    win.profiles_combo.hide()
    win.profiles_combo.currentIndexChanged.connect(win._profile_page_combo_changed)
    win.profiles_search_edit = _search_field("Поиск сборки")
    win.profiles_search_edit.setMinimumHeight(38)
    win.profiles_search_edit.textChanged.connect(win._filter_profile_cards)
    lb.addWidget(win.profiles_search_edit)
    win.profiles_list = SmoothListWidget()
    win.profiles_list.setObjectName("MyProfilesList")
    win.profiles_list.setSelectionMode(QListWidget.SingleSelection)
    win.profiles_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
    win.profiles_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    win.profiles_list.setSpacing(4)
    win.profiles_list.itemClicked.connect(win._profile_card_clicked)
    win.profiles_list.currentItemChanged.connect(win._sync_profile_row_selection)
    QScroller.grabGesture(win.profiles_list.viewport(), QScroller.TouchGesture)
    lb.addWidget(win.profiles_list, 1)
    win.profiles_empty = EmptyState("cube", "Нет сборок", "Создай свою или скачай из каталога.")
    lb.addWidget(win.profiles_empty, 1)
    win.create_profile_button = win._button("Новая сборка", primary=True, icon="plus")
    win.create_profile_button.clicked.connect(win.create_profile)
    lb.addWidget(win.create_profile_button)
    row.addWidget(left)

    # ── справа: шапка с действиями + вкладки ─────────────────────────────
    right = QWidget()
    rb = QVBoxLayout(right)
    rb.setContentsMargins(0, 0, 0, 0)
    rb.setSpacing(10)

    win.profile_header_card = Card(hero=True)
    hb = QHBoxLayout(win.profile_header_card)
    hb.setContentsMargins(16, 12, 14, 12)
    hb.setSpacing(12)
    titles = QVBoxLayout()
    titles.setSpacing(0)
    win.profile_summary_label = QLabel("Нет сборок")
    win.profile_summary_label.setObjectName("CardTitle")
    win.profile_folder_label = QLabel("")
    win.profile_folder_label.setObjectName("Muted")
    titles.addWidget(win.profile_summary_label)
    titles.addWidget(win.profile_folder_label)
    hb.addLayout(titles, 1)
    win.install_profile_button = win._button("Установить", icon="download")
    win.install_profile_button.setToolTip("Установить или проверить файлы сборки")
    win.install_profile_button.clicked.connect(win.install_profile)
    win.cancel_profile_install_button = win._button("Отмена", danger=True)
    win.cancel_profile_install_button.clicked.connect(win.cancel_install)
    win.cancel_profile_install_button.hide()
    win.play_profile_button = win._button("Играть", primary=True, icon="play")
    win.play_profile_button.clicked.connect(win.launch_active_profile)
    folder = IconButton("folder", 40, "Открыть папку сборки")
    folder.clicked.connect(win.open_profile_folder)
    for w_ in (win.install_profile_button, win.cancel_profile_install_button, win.play_profile_button, folder):
        hb.addWidget(w_)
    win.profile_actions_card = win.profile_header_card
    rb.addWidget(win.profile_header_card)

    win.detail_switch = SegmentedControl([("Моды", "package"), ("Параметры", "sliders"), ("Импорт", "upload")], height=38)
    rb.addWidget(win.detail_switch)
    win.profile_tabs = TransitionStack()
    win.profile_tabs.setObjectName("ProfileContentTabs")
    win.detail_switch.currentChanged.connect(win.profile_tabs.setCurrentIndex)
    win.profile_tabs.currentChanged.connect(lambda i: win.detail_switch.setCurrent(i, emit=False))
    win.profile_tabs.currentChanged.connect(win._profile_content_tab_changed)
    win.profile_tabs.addWidget(_pane_content(win))
    win.profile_tabs.addWidget(_pane_setup(win))
    win.profile_tabs.addWidget(_pane_import(win))
    rb.addWidget(win.profile_tabs, 1)
    row.addWidget(right, 1)
    return page


def _scroll(inner: QWidget) -> QWidget:
    scroll = SmoothScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(scroll.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.verticalScrollBar().setSingleStep(24)
    scroll.setWidget(inner)
    return scroll


def _pane_content(win) -> QWidget:
    card = Card()
    box = QVBoxLayout(card)
    box.setContentsMargins(12, 12, 12, 10)
    box.setSpacing(8)
    bar = QHBoxLayout()
    bar.setSpacing(8)
    win.profile_mod_search_edit = _search_field("Поиск по модам")
    win.profile_mod_search_edit.setMinimumHeight(40)
    win.profile_mod_search_edit.textChanged.connect(win._filter_profile_mod_list)
    win.profile_mod_filter_combo = WheelSafeComboBox()
    win.profile_mod_filter_combo.setMinimumHeight(40)
    win.profile_mod_filter_combo.setFixedWidth(140)
    for text, value in (("Все", "all"), ("Включённые", "enabled"), ("Отключённые", "disabled")):
        win.profile_mod_filter_combo.addItem(text, value)
    win.profile_mod_filter_combo.currentIndexChanged.connect(win._filter_profile_mod_list)
    bar.addWidget(win.profile_mod_search_edit, 1)
    bar.addWidget(win.profile_mod_filter_combo)
    for icon, tip, slot in (("plus", "Добавить .jar", win.add_local_mod_files),
                            ("refresh", "Обновить список", lambda: win._refresh_mod_list(force=True)),
                            ("folder", "Открыть папку mods", lambda: win._open_profile_subfolder("mods"))):
        b = IconButton(icon, 40, tip)
        b.clicked.connect(lambda _c=False, f=slot: f())
        bar.addWidget(b)
    more = IconButton("list", 40, "Ресурспаки, шейдеры, удаление")
    more.clicked.connect(lambda: _more_menu(win, more))
    bar.addWidget(more)
    box.addLayout(bar)

    win.profile_mod_list = InstalledModsView()
    win.profile_mod_list.setObjectName("ProfileModsList")
    win.profile_mod_list.toggled.connect(win._set_mod_enabled)
    win.profile_mod_list.openRequested.connect(win._open_installed_mod)
    win.profile_mod_list.contextRequested.connect(win._show_installed_mod_menu)
    QScroller.grabGesture(win.profile_mod_list.viewport(), QScroller.TouchGesture)
    box.addWidget(win.profile_mod_list, 1)
    win.mods_empty = EmptyState("package", "Модов пока нет", "Добавь .jar или установи из каталога.")
    box.addWidget(win.mods_empty, 1)
    win.mod_count_label = QLabel("")
    win.mod_count_label.setObjectName("SmallNote")
    box.addWidget(win.mod_count_label)
    return card


def _more_menu(win, anchor) -> None:
    menu = QMenu(win)
    menu.addAction("Папка ресурспаков").triggered.connect(lambda: win._open_profile_subfolder("resourcepacks"))
    menu.addAction("Папка шейдеров").triggered.connect(lambda: win._open_profile_subfolder("shaderpacks"))
    menu.addSeparator()
    menu.addAction("Включить / выключить выбранный").triggered.connect(win.toggle_selected_mod)
    menu.addAction("Удалить выбранный").triggered.connect(win.remove_selected_mod)
    menu.exec_(anchor.mapToGlobal(anchor.rect().bottomLeft()))


def _pane_setup(win) -> QWidget:
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(0, 0, 6, 8)
    lay.setSpacing(10)
    win.profile_setup_card = SectionCard("Версия", "", "sliders")
    grid = QGridLayout()
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(10)
    win.profile_setup_version_combo = _combo()
    win.profile_setup_loader_combo = _combo()
    for text, value in LOADERS:
        win.profile_setup_loader_combo.addItem(text, value)
    win.profile_setup_loader_version_combo = _combo()
    win.profile_setup_loader_version_combo.addItem("Последняя стабильная", "")
    for i, (cap, w) in enumerate((("Minecraft", win.profile_setup_version_combo),
                                  ("Загрузчик", win.profile_setup_loader_combo),
                                  ("Версия загрузчика", win.profile_setup_loader_version_combo))):
        label = QLabel(cap)
        label.setObjectName("RowTitle")
        grid.addWidget(label, i, 0)
        grid.addWidget(w, i, 1)
    grid.setColumnStretch(1, 1)
    win.profile_setup_card.body.addLayout(grid)
    win.profile_setup_status = QLabel("")
    win.profile_setup_status.setObjectName("Muted")
    win.profile_setup_status.setWordWrap(True)
    win.profile_setup_card.body.addWidget(win.profile_setup_status)
    win.neoforge_download_button = win._button("Скачать NeoForge", icon="link")
    win.neoforge_download_button.clicked.connect(win.open_neoforge_download)
    win.neoforge_download_button.setVisible(False)
    win.profile_setup_card.body.addWidget(win.neoforge_download_button, 0, Qt.AlignLeft)
    acts = QHBoxLayout()
    acts.setSpacing(8)
    win.save_profile_button = win._button("Сохранить", primary=True, icon="check")
    win.save_profile_button.clicked.connect(win.save_profile_setup)
    win.rename_profile_button = win._button("Переименовать", icon="edit")
    win.rename_profile_button.clicked.connect(win.rename_profile)
    win.delete_profile_button = win._button("Удалить", danger=True, icon="trash")
    win.delete_profile_button.clicked.connect(win.delete_profile)
    for b in (win.save_profile_button, win.rename_profile_button, win.delete_profile_button):
        acts.addWidget(b)
    acts.addStretch(1)
    win.profile_setup_card.body.addLayout(acts)
    lay.addWidget(win.profile_setup_card)
    lay.addStretch(1)
    win.profile_setup_version_combo.currentIndexChanged.connect(win._profile_setup_version_changed)
    win.profile_setup_loader_combo.currentIndexChanged.connect(win._profile_setup_loader_changed)
    win.profile_setup_loader_version_combo.currentIndexChanged.connect(win._profile_setup_changed)
    return _scroll(inner)


def _pane_import(win) -> QWidget:
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(0, 0, 6, 8)
    lay.setSpacing(10)
    win.profile_imports_card = SectionCard("Импорт", "", "upload")
    imp = QGridLayout()
    imp.setHorizontalSpacing(8)
    imp.setVerticalSpacing(8)
    specs = (("Версия с диска", "folder", win.import_local_version), ("Сборка .mrpack", "package", win.import_modpack),
             ("Карта .zip", "globe", win.import_map_zip),
             ("Папка versions", "folder", lambda: win._open_folder(win.game_root / "versions")))
    for i, (text, icon, slot) in enumerate(specs):
        b = win._button(text, icon=icon)
        b.clicked.connect(lambda _c=False, f=slot: f())
        imp.addWidget(b, i // 2, i % 2)
    imp.setColumnStretch(0, 1)
    imp.setColumnStretch(1, 1)
    win.profile_imports_card.body.addLayout(imp)
    win.cancel_modpack_button = win._button("Остановить импорт", danger=True)
    win.cancel_modpack_button.clicked.connect(win.cancel_modpack_import)
    win.cancel_modpack_button.hide()
    win.profile_imports_card.body.addWidget(win.cancel_modpack_button, 0, Qt.AlignLeft)
    win.modpack_progress = GlowProgressBar()
    win.modpack_progress.setRange(0, 100)
    win.modpack_progress.hide()
    win.profile_imports_card.body.addWidget(win.modpack_progress)
    lay.addWidget(win.profile_imports_card)
    lay.addStretch(1)
    return _scroll(inner)


# ════════════════════════════════════════════════════════════════ создание
def _build_create(win) -> QWidget:
    page = QWidget()
    page.setObjectName("CreateProfilePage")
    lay = QVBoxLayout(page)
    lay.setContentsMargins(0, 0, 0, 0)
    card = SectionCard("Новая игровая сборка",
                       "Выбери Minecraft и загрузчик. Сборка получит отдельную папку в instances.", "plus")
    card.setMaximumWidth(760)
    grid = QGridLayout()
    grid.setHorizontalSpacing(16)
    grid.setVerticalSpacing(14)
    win.create_profile_name_edit = QLineEdit()
    win.create_profile_name_edit.setPlaceholderText("Например: Fiercy Survival")
    win.create_profile_name_edit.setMinimumHeight(44)
    win.create_profile_version_combo = _combo(44)
    win.create_profile_loader_combo = _combo(44)
    for text, value in LOADERS:
        win.create_profile_loader_combo.addItem(text, value)
    win.create_profile_loader_version_combo = _combo(44)
    win.create_profile_loader_version_combo.addItem("Последняя стабильная", "")
    win.create_profile_loader_version_combo.setEnabled(False)
    for i, (cap, w) in enumerate((("Название", win.create_profile_name_edit),
                                  ("Minecraft", win.create_profile_version_combo),
                                  ("Загрузчик", win.create_profile_loader_combo),
                                  ("Версия загрузчика", win.create_profile_loader_version_combo))):
        label = QLabel(cap)
        label.setObjectName("RowTitle")
        grid.addWidget(label, i, 0)
        grid.addWidget(w, i, 1)
    grid.setColumnStretch(1, 1)
    card.body.addLayout(grid)
    win.create_profile_status = QLabel("Для Vanilla отдельная версия загрузчика не требуется.")
    win.create_profile_status.setObjectName("Muted")
    win.create_profile_status.setWordWrap(True)
    card.body.addWidget(win.create_profile_status)
    buttons = QHBoxLayout()
    buttons.addStretch(1)
    back = win._button("Назад", ghost=True, icon="arrow-left")
    back.clicked.connect(lambda: win._switch_profile_workspace(1))
    submit = win._button("Создать сборку", primary=True, icon="check")
    submit.clicked.connect(win._submit_create_profile)
    buttons.addWidget(back)
    buttons.addWidget(submit)
    card.body.addLayout(buttons)
    lay.addWidget(card)
    lay.addStretch(1)
    win.create_profile_version_combo.currentIndexChanged.connect(win._load_create_profile_loader_versions)
    win.create_profile_loader_combo.currentIndexChanged.connect(win._load_create_profile_loader_versions)
    win.create_profile_name_edit.returnPressed.connect(win._submit_create_profile)
    return page
