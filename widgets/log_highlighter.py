"""Подсветка уровней в журналах."""
from __future__ import annotations

import re

from PyQt5.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat


class LogSeverityHighlighter(QSyntaxHighlighter):
    """Readable severity colouring for the diagnostic console."""

    def __init__(self, document):
        super().__init__(document)
        self.rules = []
        for words, color in (
            (("ERROR", "CRITICAL", "ОШИБКА", "FATAL"), "#FF7185"),
            (("WARNING", "WARN", "ПРЕДУПРЕЖДЕНИЕ"), "#F6C66A"),
            (("INFO", "ИНФО"), "#78B7FF"),
            (("DEBUG", "TRACE"), "#9AA8BA"),
            (("SUCCESS", "УСПЕШНО", "ГОТОВО"), "#63D9A2"),
        ):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            if words[0] in ("ERROR", "SUCCESS"):
                fmt.setFontWeight(QFont.Bold)
            self.rules.append((re.compile(r"(?<![A-ZА-ЯЁ0-9_])(?:" + "|".join(re.escape(w) for w in words) + r")(?![A-ZА-ЯЁ0-9_])", re.I), fmt))

    def highlightBlock(self, text):
        for pattern, fmt in self.rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)