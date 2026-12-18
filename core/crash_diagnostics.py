"""Локальная диагностика ранних падений и crash-report Minecraft.

Анализ выполняется на компьютере пользователя. Содержимое логов не отправляется в сеть.
"""
from __future__ import annotations

import re
from pathlib import Path

MAX_READ = 1024 * 1024


def _read_tail(path: Path, limit: int = MAX_READ) -> str:
    try:
        if not path.is_file() or path.is_symlink():
            return ""
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            return handle.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _redact(text: str) -> str:
    value = str(text or "")
    # Remove credentials commonly found in launcher/game logs before showing/copying them.
    patterns = (
        (r'(?i)("?(?:access[_-]?token|client[_-]?token|refresh[_-]?token|x-api-key|api[_-]?key|authorization)"?\s*[:=]\s*")([^"]+)(")', r'\1[СКРЫТО]\3'),
        (r'(?i)\b(Bearer\s+)[A-Za-z0-9._~+/-]+=*', r'\1[СКРЫТО]'),
        (r'(?i)\b(access[_-]?token|client[_-]?token|refresh[_-]?token|x-api-key|api[_-]?key)\s*[:=]\s*[^\s,;]+', r'\1=[СКРЫТО]'),
        (r'(?i)(--(?:accessToken|clientToken|session)(?:=|\s+))[^\s,;]+', r'\1[СКРЫТО]'),
    )
    for pattern, replacement in patterns:
        value = re.sub(pattern, replacement, value)
    return value


def _recent_files(pattern: str, folders: tuple[Path, ...], since_timestamp: float = 0.0) -> list[Path]:
    candidates = []
    for folder in folders:
        try:
            for path in folder.glob(pattern):
                if not path.is_file() or path.is_symlink():
                    continue
                if since_timestamp and path.stat().st_mtime < since_timestamp - 3.0:
                    continue
                candidates.append(path)
        except OSError:
            continue
    return candidates


def _latest_crash_report(instance_dir: Path, since_timestamp: float = 0.0) -> Path | None:
    folders = (instance_dir / "crash-reports", instance_dir / "logs" / "crash-reports")
    candidates = _recent_files("*.txt", folders, since_timestamp)
    return max(candidates, key=lambda path: path.stat().st_mtime) if candidates else None


def _latest_jvm_error(instance_dir: Path, since_timestamp: float = 0.0) -> Path | None:
    candidates = _recent_files("hs_err_pid*.log", (instance_dir, instance_dir / "logs"), since_timestamp)
    return max(candidates, key=lambda path: path.stat().st_mtime) if candidates else None


def _relevant_lines(text: str, limit: int = 18) -> list[str]:
    patterns = re.compile(
        r"(?i)(error|exception|caused by:|fatal|crash|mixin|outofmemory|failed to|unsupported|"
        r"no such method|no class def|duplicate mod|invalidmaximum|could not reserve|glfw|opengl)"
    )
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if line and patterns.search(line):
            line = _redact(line)
            if line not in lines:
                lines.append(line[:500])
    return lines[-limit:]


RULES = (
    ("memory", re.compile(r"(?i)(OutOfMemoryError|GC overhead limit exceeded|Could not reserve enough space|Cannot allocate memory)"),
     "Не хватило оперативной памяти", "Minecraft или моды исчерпали доступную память.",
     "Уменьши или увеличь выделение RAM с учётом свободной памяти системы; закрой тяжёлые приложения. Не выделяй почти всю физическую память компьютера."),
    ("java", re.compile(r"(?i)(UnsupportedClassVersionError|class file version .*?(?:only recognizes|is .*? while)|requires java (?:version )?\d+|Java version .*?not supported)"),
     "Несовместимая версия Java", "Версия Java не подходит для Minecraft, загрузчика или одного из модов.",
     "Проверь требуемую версию Java для этой версии Minecraft и выбери соответствующую 64-битную Java в настройках."),
    ("jvm_args", re.compile(r"(?i)(Unrecognized VM option|Invalid maximum heap size|Could not create the Java Virtual Machine|Error: A fatal exception has occurred)"),
     "Ошибка параметров Java", "JVM не смогла принять параметры запуска.",
     "Удали нестандартные JVM-аргументы в настройках или верни их к значениям по умолчанию."),
    ("mixin", re.compile(r"(?i)(MixinApplyError|MixinTransformerError|InvalidMixinException|Mixin .* failed|Critical injection failure)"),
     "Конфликт модов или несовместимый Mixin", "Один из модов применяет несовместимые изменения к Minecraft или другому моду.",
     "Отключи недавно добавленные или обновлённые моды. Проверь совместимость версий модов с Minecraft и загрузчиком."),
    ("mod_loading", re.compile(r"(?i)(ModLoadingException|Failed to load mod|DuplicateModsFoundException|duplicate mod|Mod .* requires .* version|missing or unsupported dependencies)"),
     "Ошибка загрузки модов", "Загрузчик обнаружил конфликт, дубликат или отсутствующую зависимость.",
     "Проверь упомянутый в логе mod ID, его зависимости и соответствие загрузчику. Удали дубликаты JAR-файлов."),
    ("class_link", re.compile(r"(?i)(NoClassDefFoundError|ClassNotFoundException|NoSuchMethodError|NoSuchFieldError|IncompatibleClassChangeError)"),
     "Несовместимый мод или отсутствующая библиотека", "Minecraft не нашёл класс/метод, который ожидает один из модов.",
     "Проверь, что все моды предназначены для этой версии Minecraft и одного загрузчика. Удали устаревшие дубликаты и проверь зависимости."),
    ("graphics", re.compile(r"(?i)(GLFW error|OpenGL.*(?:error|unsupported|failed)|Could not create window|Failed to create.*(?:context|display)|Pixel format not accelerated)"),
     "Проблема графического драйвера", "Ошибка возникла при создании графического контекста или окна Minecraft.",
     "Обнови драйвер видеокарты с сайта NVIDIA/AMD/Intel, отключи шейдеры и оверлеи и попробуй запустить игру без модов графики."),
    ("native_crash", re.compile(r"(?i)(EXCEPTION_ACCESS_VIOLATION|SIGSEGV|SIGBUS|Problematic frame|A fatal error has been detected by the Java Runtime Environment)"),
     "Аварийное завершение JVM или нативной библиотеки", "Java завершилась на уровне нативного кода; это часто связано с видеодрайвером, нативной библиотекой или модом, использующим JNI.",
     "Открой hs_err_pid log и посмотри секции Problematic frame и Native frames. Обнови видеодрайвер, проверь Java x64 и временно отключи моды с нативными компонентами."),
    ("native", re.compile(r"(?i)(UnsatisfiedLinkError|Failed to load native library|Can't load library|The specified module could not be found)"),
     "Не удалось загрузить системную библиотеку", "Minecraft или загрузчик не смогли загрузить нативную библиотеку.",
     "Проверь архитектуру Java (x64), установку игровых библиотек и антивирусный карантин. Затем выполни проверку файлов Minecraft."),
    ("corrupt", re.compile(r"(?i)(ZipException|zip file is empty|invalid LOC header|unexpected end of file|checksum.*(?:failed|mismatch)|corrupt.*(?:jar|archive|file))"),
     "Повреждён игровой файл или мод", "Архив JAR/ZIP не прошёл чтение или проверку.",
     "Выполни проверку/восстановление файлов игры и заново скачай указанный мод или библиотеку."),
    ("missing_file", re.compile(r"(?i)(FileNotFoundException|NoSuchFileException|Could not find or load main class|Failed to find.*(?:jar|library))"),
     "Не найден необходимый файл", "Minecraft не смог найти файл, библиотеку или главный класс.",
     "Проверь целостность установленной версии и убедись, что антивирус не удалил файлы. Повтори восстановление версии."),
)


def analyze_minecraft_failure(instance_dir: str | Path, console_log: str | Path | None = None,
                              launch_error: str = "", runtime_seconds: float | None = None,
                              since_timestamp: float = 0.0) -> dict:
    """Analyse the latest crash report and logs; return a UI-friendly local diagnosis."""
    root = Path(instance_dir).expanduser()
    crash_path = _latest_crash_report(root, since_timestamp)
    jvm_error_path = _latest_jvm_error(root, since_timestamp)
    latest_path = root / "logs" / "latest.log"
    console_path = Path(console_log).expanduser() if console_log else root / "logs" / "fiercy-console-latest.log"
    if since_timestamp:
        try:
            if latest_path.stat().st_mtime < since_timestamp - 3.0:
                latest_path = root / "__no_recent_latest_log__"
        except OSError:
            pass
        try:
            if console_path.stat().st_mtime < since_timestamp - 3.0:
                console_path = root / "__no_recent_console_log__"
        except OSError:
            pass
    crash_text = _read_tail(crash_path) if crash_path else ""
    jvm_error_text = _read_tail(jvm_error_path) if jvm_error_path else ""
    latest_text = _read_tail(latest_path)
    console_text = _read_tail(console_path)
    launch_text = str(launch_error or "")[:8000]
    combined = "\n".join(part for part in (crash_text, jvm_error_text, latest_text, console_text, launch_text) if part)
    combined = _redact(combined)

    matched = None
    for rule in RULES:
        if rule[1].search(combined):
            matched = rule
            break

    if matched:
        key, _pattern, title, explanation, recommendation = matched
        confidence = "Высокая" if crash_text else "Средняя"
        source = ("crash-report" if crash_text else "JVM fatal error log" if jvm_error_text
                  else "latest.log" if latest_text else "консоль запуска")
        summary = f"{title}. {explanation}"
    elif crash_text or jvm_error_text:
        key = "unknown_report"
        title = "Причина падения не распознана автоматически"
        explanation = "Файл аварийного отчёта найден, но в нём нет сигнатур из известных правил диагностики."
        recommendation = "Открой crash-report или hs_err_pid log и посмотри блоки Caused by, Problematic frame и stacktrace. Скопируй отчёт для более точного разбора."
        confidence, source = "Низкая", "crash-report" if crash_text else "JVM fatal error log"
        summary = explanation
    elif combined.strip():
        key = "early_exit"
        title = "Minecraft завершился до создания crash-report"
        explanation = "Отчёт о краше не найден. Лаунчер сохранил ранний вывод Java в отдельный консольный лог; точную причину удаётся определить только если JVM успела её вывести."
        recommendation = "Открой консольный лог и latest.log. Если там нет причины, проверь Java, JVM-аргументы, драйвер видеокарты и целостность файлов."
        confidence, source = "Низкая", "консоль запуска" if console_text else "latest.log"
        summary = explanation
    else:
        key = "no_logs"
        title = "Логи Minecraft пока не найдены"
        explanation = "В выбранной папке игры нет crash-report, latest.log или сохранённого вывода запуска."
        recommendation = "Повтори запуск из FiercyLauncher. После старта лаунчер будет сохранять вывод Java, а Minecraft — latest.log."
        confidence, source = "Низкая", "нет данных"
        summary = explanation

    if launch_text and not matched and key in {"early_exit", "unknown_report", "no_logs"}:
        summary += "\n\nСообщение запуска: " + launch_text[:1400]

    lines = _relevant_lines(combined)
    report = str(crash_path) if crash_path else "Не найден"
    jvm_error = str(jvm_error_path) if jvm_error_path else "Не найден"
    latest = str(latest_path) if latest_path.is_file() else "Не найден"
    console = str(console_path) if console_path.is_file() else "Не найден"
    body = [
        f"{title}", f"Уверенность: {confidence}", f"Источник: {source}", "", explanation,
        "", "Что попробовать:", recommendation, "", "Файлы:",
        f"Crash-report: {report}", f"JVM fatal error: {jvm_error}",
        f"latest.log: {latest}", f"Консоль запуска: {console}",
    ]
    if runtime_seconds is not None:
        body.extend(["", f"Время работы процесса: {max(0.0, float(runtime_seconds)):.1f} с"])
    if lines:
        body.extend(["", "Фрагменты логов:", *lines])
    source_log = crash_text or jvm_error_text or latest_text or console_text or launch_text
    if source_log:
        body.extend(["", "Фрагмент исходного лога (секреты скрыты):", _redact(source_log[-120_000:])])
    return {
        "key": key, "title": title, "summary": summary, "explanation": explanation,
        "recommendation": recommendation, "confidence": confidence, "source": source,
        "crash_report_path": str(crash_path) if crash_path else "",
        "jvm_error_path": str(jvm_error_path) if jvm_error_path else "",
        "latest_log_path": str(latest_path) if latest_path.is_file() else "",
        "console_log_path": str(console_path) if console_path.is_file() else "",
        "relevant_lines": lines, "copy_text": _redact("\n".join(body)),
    }
