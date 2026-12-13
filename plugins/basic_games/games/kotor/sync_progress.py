"""Modeless progress and offline screenshot slideshow for Sync."""
import random

from PyQt6.QtCore import QRect, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QFontInfo, QPainter, QPixmap
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QToolButton, QVBoxLayout, QWidget


class SlideView(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.image = QPixmap()
        self.caption = ""
        self.byline = ""
        self.page = QUrl()
        self.link = QPushButton(self)
        self.link.setStyleSheet("background: transparent; border: none;")
        self.link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.link.setToolTip("Open mod page on DeadlyStream")
        self.link.setAutoDefault(False)
        self.link.clicked.connect(lambda: QDesktopServices.openUrl(self.page))
        self.link.hide()

    def set_slide(self, image, caption, author, url):
        self.image = image
        self.caption = caption
        self.byline = f"by {author}" if author else ""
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
        base_size = QFontInfo(font).pointSizeF()
        font.setBold(True)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        text_area = QRect(0, 0, max(1, bounds.width() - 32), bounds.height())
        font.setPointSizeF(base_size * 1.5)
        painter.setFont(font)
        byline_height = painter.boundingRect(text_area, int(flags), self.byline).height() if self.byline else 0
        title_font = painter.font()
        title_font.setPointSizeF(base_size * 2)
        painter.setFont(title_font)
        title_height = painter.boundingRect(text_area, int(flags), self.caption).height()
        height = min(bounds.height(), title_height + byline_height + 20)
        bar = QRect(bounds.left(), bounds.bottom() - height + 1, bounds.width(), height)
        self.link.setGeometry(bounds)
        painter.fillRect(bar, QColor(0, 0, 0, 180))
        painter.setPen(Qt.GlobalColor.white)
        content = bar.adjusted(16, 10, -16, -10)
        painter.drawText(content, int(flags), self.caption)
        if self.byline:
            painter.setFont(font)
            painter.drawText(content.adjusted(0, title_height, 0, 0), int(flags), self.byline)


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
        self.navigation = QWidget()
        arrows = QHBoxLayout(self.navigation)
        arrows.setContentsMargins(0, 0, 0, 0)
        for label, arrow, step in (("Previous slide", Qt.ArrowType.LeftArrow, -1),
                                   ("Next slide", Qt.ArrowType.RightArrow, 1)):
            button = QToolButton()
            button.setArrowType(arrow)
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(lambda checked=False, step=step: self.advance(step))
            arrows.addWidget(button)
        controls.addWidget(self.navigation)
        self.navigation.hide()
        self.progress = QProgressBar()
        controls.addWidget(self.progress, 1)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(stop)
        controls.addWidget(self.stop)
        layout.addLayout(controls)
        self.slides = []
        self.index = -1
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
        self.index = -1
        self.advance()
        if self.slides:
            self.view.show()
            self.resize(800, 510)

    def advance(self, step=1):
        self.timer.stop()
        while self.slides:
            self.index = (self.index + step) % len(self.slides)
            data, caption, author, url = self.slides[self.index]
            image = QPixmap()
            if image.loadFromData(data):
                self.view.set_slide(image, caption, author, url)
                multiple = len(self.slides) > 1
                self.navigation.setVisible(multiple)
                if multiple:
                    self.timer.start()
                return
            self.slides.pop(self.index)
            if step > 0:
                self.index -= 1
        self.navigation.hide()
        self.view.hide()

    def finish(self):
        self.timer.stop()
        self.navigation.hide()
        self.slides = []
        self.view.image = QPixmap()
        self.view.hide()
        self.hide()
