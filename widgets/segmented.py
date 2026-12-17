from __future__ import annotations

from PyQt5.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics, QLinearGradient, QPainter
from PyQt5.QtWidgets import QSizePolicy, QWidget

from animations import easing
from animations.animator import Tween
from styles import theme_state as theme
from widgets.helpers import rounded_path
from widgets.icons import icon_pixmap


class SegmentedControl(QWidget):
    """Переключатель сегментов со скользящим индикатором."""

    currentChanged = pyqtSignal(int)

    def __init__(self, items: list[tuple[str, str]] | list[str], parent=None, height: int = 42):
        super().__init__(parent)
        self._items = [(i, "") if isinstance(i, str) else i for i in items]
        self._current = 0
        self._hover_index = -1
        self._x = Tween(self, 280, 0.0, lambda _v: self.update(), easing.IN_OUT)
        self._w = Tween(self, 280, 0.0, lambda _v: self.update(), easing.IN_OUT)
        self.setFixedHeight(height)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.TabFocus)

    def _font(self) -> QFont:
        f = QFont(self.font())
        f.setWeight(QFont.DemiBold)
        return f

    def _rects(self) -> list[QRectF]:
        fm = QFontMetrics(self._font())
        pad = 4
        widths = [fm.horizontalAdvance(t) + 34 + (24 if ic else 0) for t, ic in self._items]
        total = sum(widths)
        avail = max(1, self.width() - 2 * pad)
        scale = avail / total if total < avail else 1.0
        x, rects = float(pad), []
        for w in widths:
            ww = w * scale if total < avail else w
            rects.append(QRectF(x, pad, ww, self.height() - 2 * pad))
            x += ww
        return rects

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self._font())
        return QSize(sum(fm.horizontalAdvance(t) + 34 + (24 if ic else 0) for t, ic in self._items) + 8, self.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(120, self.height())

    def current(self) -> int:
        return self._current

    def setCurrent(self, index: int, emit: bool = True, animate: bool = True) -> None:
        if not 0 <= index < len(self._items):
            return
        changed = index != self._current
        self._current = index
        rects = self._rects()
        if rects:
            r = rects[index]
            if animate:
                self._x.to(r.left())
                self._w.to(r.width())
            else:
                self._x.jump(r.left())
                self._w.jump(r.width())
        self.update()
        if changed and emit:
            self.currentChanged.emit(index)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.setCurrent(self._current, emit=False, animate=False)

    def showEvent(self, e):
        super().showEvent(e)
        self.setCurrent(self._current, emit=False, animate=False)

    def mouseMoveEvent(self, e):
        for i, r in enumerate(self._rects()):
            if r.contains(e.pos()):
                if i != self._hover_index:
                    self._hover_index = i
                    self.update()
                return

    def leaveEvent(self, e):
        self._hover_index = -1
        self.update()

    def mousePressEvent(self, e):
        for i, r in enumerate(self._rects()):
            if r.contains(e.pos()):
                self.setCurrent(i)
                return

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        radius = float(theme.radius("button_radius", 13)) + 2
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.fillPath(rounded_path(outer, radius), theme.mix(theme.qcolor("input"), theme.qcolor("panel"), 0.4))
        p.setPen(theme.qcolor("border"))
        p.drawPath(rounded_path(outer, radius))
        pill = QRectF(self._x.value, 4, self._w.value, self.height() - 8)
        grad = QLinearGradient(pill.topLeft(), pill.bottomRight())
        grad.setColorAt(0, theme.qcolor("accent"))
        grad.setColorAt(1, theme.qcolor("accent2"))
        p.fillPath(rounded_path(pill, radius - 3), grad)
        font = self._font()
        p.setFont(font)
        for i, (r, (text, icon)) in enumerate(zip(self._rects(), self._items)):
            active = i == self._current
            col = theme.qcolor("button_text") if active else (
                theme.qcolor("text") if i == self._hover_index else theme.qcolor("muted"))
            p.setPen(col)
            fm = QFontMetrics(font)
            tw = fm.horizontalAdvance(text)
            total = tw + (24 if icon else 0)
            x = r.center().x() - total / 2.0
            if icon:
                p.drawPixmap(int(x), int(r.center().y() - 9), icon_pixmap(icon, 18, col))
                x += 24
            p.drawText(QRectF(x, r.top(), tw + 4, r.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.end()
