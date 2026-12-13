"""Modeless progress and offline screenshot slideshow for Sync."""
import random

from PyQt6.QtCore import QRect, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QFontInfo, QPainter, QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget


class SlideView(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.image = QPixmap()
        self.caption = ""
        self.page = QUrl()
        self.link = QPushButton(self)
        self.link.setStyleSheet("background: transparent; border: none;")
        self.link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.link.setToolTip("Open mod page on DeadlyStream")
        self.link.setAutoDefault(False)
        self.link.clicked.connect(lambda: QDesktopServices.openUrl(self.page))
        self.link.hide()

    def set_slide(self, image, caption, url):
        self.image = image
        self.caption = caption
        self.page = QUrl(url)
        self.page.setQuery(None)
        self.page.setFragment(None)
        self.link.setDown(False)
        self.link.setAccessibleName(f"Open mod page for {caption}")
        self.link.setVisible(self.page.isValid() and self.page.scheme() in {"https", "http"}
                             and self.page.host() in {"deadlystream.com", "www.deadlystream.com"}
                             and self.page.path().startswith("/files/file/"))
        self.update()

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
        font.setPointSizeF(QFontInfo(font).pointSizeF() * 1.5)
        font.setBold(True)
        painter.setFont(font)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap
        text_area = QRect(0, 0, max(1, bounds.width() - 32), bounds.height())
        height = min(bounds.height(), painter.boundingRect(text_area, int(flags), self.caption).height() + 20)
        bar = QRect(bounds.left(), bounds.bottom() - height + 1, bounds.width(), height)
        self.link.setGeometry(bar)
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
            data, caption, url = self.slides[self.index]
            image = QPixmap()
            if image.loadFromData(data):
                self.view.set_slide(image, caption, url)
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
