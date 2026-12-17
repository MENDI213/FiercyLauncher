"""Фоновое изображение окна с покрытием и затемнением для читаемости."""
from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import Qt, QSize, QRectF
from PyQt5.QtGui import QImageReader, QPainter, QPainterPath, QPixmap, QColor
from PyQt5.QtWidgets import QLabel

from utils.image_utils import strip_invalid_png_profiles


class WallpaperLabel(QLabel):
    """Background photo rendered with a cover crop and a readability overlay."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = QPixmap()
        self._loaded_path = ""
        self._overlay_alpha = 100
        self._corner_radius = 22
        self.setObjectName("LauncherWallpaper")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setStyleSheet("background: transparent; border: 0;")

    def set_image(self, path: str) -> bool:
        try:
            image_path = Path(path).expanduser().resolve()
            if not image_path.is_file() or image_path.stat().st_size > 32 * 1024 * 1024:
                return False
            if self._loaded_path == str(image_path) and not self._source.isNull():
                self._render_image()
                self.show()
                return True
            from PyQt5.QtCore import QByteArray, QBuffer, QIODevice
            payload = strip_invalid_png_profiles(image_path.read_bytes())
            buffer = QBuffer()
            buffer.setData(QByteArray(payload))
            if not buffer.open(QIODevice.ReadOnly):
                return False
            reader = QImageReader(buffer)
            reader.setAutoTransform(True)
            dimensions = reader.size()
            if dimensions.isValid():
                width, height = dimensions.width(), dimensions.height()
                if width <= 0 or height <= 0 or width * height > 24_000_000:
                    return False
                scale = min(1.0, 4096 / max(width, height))
                if scale < 1.0:
                    reader.setScaledSize(QSize(max(1, int(width * scale)), max(1, int(height * scale))))
            image = QPixmap.fromImage(reader.read())
            buffer.close()
        except (OSError, RuntimeError):
            return False
        if image.isNull():
            return False
        self._source = image
        self._loaded_path = str(image_path)
        self._render_image()
        self.show()
        self.lower()
        return True

    def clear_image(self) -> None:
        self._source = QPixmap()
        self._loaded_path = ""
        self.clear()
        self.hide()

    def set_overlay_alpha(self, alpha: int) -> None:
        self._overlay_alpha = max(0, min(210, int(alpha)))
        self.update()

    def set_corner_radius(self, radius: int) -> None:
        self._corner_radius = max(0, min(48, int(radius)))
        self.update()

    def update_parent_geometry(self) -> None:
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self._render_image()

    def _render_image(self) -> None:
        # Рендер выполняется в paintEvent, чтобы изображение не выходило
        # за скруглённые углы окна на Windows.
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._render_image()

    def paintEvent(self, event):
        if self._source.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        clip = QPainterPath()
        clip.addRoundedRect(0.0, 0.0, float(self.width()), float(self.height()),
                            float(self._corner_radius), float(self._corner_radius))
        painter.setClipPath(clip)
        scaled = self._source.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x = max(0, (scaled.width() - self.width()) // 2)
        y = max(0, (scaled.height() - self.height()) // 2)
        painter.drawPixmap(0, 0, scaled.copy(x, y, self.width(), self.height()))
        if self._overlay_alpha:
            painter.fillRect(self.rect(), QColor(4, 8, 16, self._overlay_alpha))
        painter.end()
