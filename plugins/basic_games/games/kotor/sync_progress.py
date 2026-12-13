"""Modeless progress and offline screenshot slideshow for Sync."""
import random

from PyQt6.QtCore import QRect, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget


class SlideView(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.image = QPixmap()
        self.caption = ""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self.image.isNull():
            return
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        bounds = QRect(0, 0, size.width(), size.height())
        bounds.moveCenter(self.rect().center())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(bounds, self.image)
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap
        text_area = QRect(0, 0, max(1, bounds.width() - 32), bounds.height())
        height = min(bounds.height(), painter.boundingRect(text_area, int(flags), self.caption).height() + 20)
        bar = QRect(bounds.left(), bounds.bottom() - height + 1, bounds.width(), height)
        painter.fillRect(bar, QColor(0, 0, 0, 180))
        painter.setPen(Qt.GlobalColor.white)
        painter.drawText(bar.adjusted(16, 0, -16, 0), int(flags), self.caption)


class SyncProgressDialog(QDialog):
    def __init__(self, parent, stop):
        super().__init__(parent)
        self.setWindowTitle("KOTOR Mod Sync")
        layout = QVBoxLayout(self)
        self.view = SlideView(self)
        self.view.setMinimumHeight(180)
        layout.addWidget(self.view, 1)
        self.view.hide()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setFixedHeight(self.status.fontMetrics().height() + self.status.fontMetrics().lineSpacing())
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.progress = QProgressBar()
        controls.addWidget(self.progress, 1)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(stop)
        controls.addWidget(self.stop)
        layout.addLayout(controls)
        self.slides = []
        self.index = 0
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.advance)

    def start(self):
        self.stop.setEnabled(True)
        self.stop.show()
        self.progress.setRange(0, 0)
        self.status.setText("Preparing sync…")
        self.resize(720, 105)
        self.show()
        self.raise_()

    def set_slides(self, slides):
        self.slides = list(slides)
        random.shuffle(self.slides)
        self.index = 0
        if slides:
            self.advance()
        if self.slides:
            self.view.show()
            self.resize(800, 510)
            if len(self.slides) > 1:
                self.timer.start()

    def advance(self):
        while self.slides:
            data, caption = self.slides[self.index]
            image = QPixmap()
            if image.loadFromData(data):
                self.view.image = image
                self.view.caption = caption
                self.view.update()
                self.index = (self.index + 1) % len(self.slides)
                return
            self.slides.pop(self.index)
            self.index = 0
        self.timer.stop()
        self.view.hide()

    def finish(self):
        self.timer.stop()
        self.slides = []
        self.view.image = QPixmap()
        self.view.hide()
        self.hide()
