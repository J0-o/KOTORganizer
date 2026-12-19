"""Modeless progress and offline screenshot slideshow for Sync."""
import random

from PyQt6.QtCore import QRect, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QFontInfo, QPainter, QPixmap, QTextCursor
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QStackedWidget, QToolButton, QVBoxLayout, QWidget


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
        hint = "" if self.link.isHidden() else "click to view on DeadlyStream"
        hint_flags = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        hint_height = painter.boundingRect(text_area, int(hint_flags), hint).height() if hint else 0
        font.setPointSizeF(base_size * 1.5)
        painter.setFont(font)
        byline_height = painter.boundingRect(text_area, int(flags), self.byline).height() if self.byline else 0
        title_font = painter.font()
        title_font.setPointSizeF(base_size * 2)
        painter.setFont(title_font)
        title_height = painter.boundingRect(text_area, int(flags), self.caption).height()
        height = min(bounds.height(), title_height + byline_height + hint_height + 20)
        bar = QRect(bounds.left(), bounds.bottom() - height + 1, bounds.width(), height)
        self.link.setGeometry(bounds)
        painter.fillRect(bar, QColor(0, 0, 0, 180))
        painter.setPen(Qt.GlobalColor.white)
        content = bar.adjusted(16, 10, -16, -10)
        painter.drawText(content, int(flags), self.caption)
        if self.byline:
            painter.setFont(font)
            painter.drawText(content.adjusted(0, title_height, 0, 0), int(flags), self.byline)
        if hint:
            painter.setFont(self.font())
            painter.drawText(content.adjusted(0, title_height + byline_height, 0, 0), int(hint_flags), hint)


class SyncProgressDialog(QDialog):
    def __init__(self, parent, stop):
        super().__init__(parent)
        self.setWindowTitle("KOTOR Sync")
        layout = QVBoxLayout(self)
        self.view = SlideView(self)
        self.view.setMinimumHeight(180)
        self.content = QHBoxLayout()
        layout.addLayout(self.content, 1)
        self.view.hide()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setFixedHeight(self.status.fontMetrics().height() + self.status.fontMetrics().lineSpacing())
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.arrows = []
        for label, arrow, step in (("Previous slide", Qt.ArrowType.LeftArrow, -1),
                                   ("Next slide", Qt.ArrowType.RightArrow, 1)):
            button = QToolButton()
            button.setArrowType(arrow)
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.clicked.connect(lambda checked=False, step=step: self.advance(step))
            self.content.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
            button.hide()
            self.arrows.append(button)
        self.content.insertWidget(1, self.view, 3)
        for widget in (self.view, *self.arrows):
            policy = widget.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            widget.setSizePolicy(policy)
        self.left_panel = QStackedWidget()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(20000)
        self.left_panel.addWidget(self.log)
        self.content.insertWidget(0, self.left_panel, 2)
        self.progress = QProgressBar()
        controls.addWidget(self.progress, 1)
        portal = QPushButton("KOTOR Community Portal")
        portal.setAutoDefault(False)
        portal.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://kotor.neocities.org/")))
        controls.addWidget(portal)
        self.stop = QPushButton("Stop")
        self.stop.setAutoDefault(False)
        self.stop.clicked.connect(stop)
        controls.addWidget(self.stop)
        self.close_button = QPushButton("Close")
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.close)
        controls.addWidget(self.close_button)
        self.close_button.hide()
        layout.addLayout(controls)
        self.slides = []
        self.index = -1
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.advance)
        self.finished.connect(self._release_completed_slides)

    def start(self):
        self.set_slides([])
        self.close_button.hide()
        self.stop.setEnabled(True)
        self.stop.show()
        self.progress.setRange(0, 0)
        self.status.setText("Preparing sync…")
        self.log.setPlainText("Preparing sync…")
        self.progress.setFormat("Installing mods: %v / %m")
        screen = self.screen().availableGeometry()
        self.resize(min(1180, screen.width() - 32), min(510, screen.height() - 32))
        self.show()
        self.raise_()

    def set_slides(self, slides):
        self.slides = list(slides)
        random.shuffle(self.slides)
        self.index = -1
        self.advance()
        if self.slides:
            self.view.show()

    def advance(self, step=1):
        self.timer.stop()
        while self.slides:
            self.index = (self.index + step) % len(self.slides)
            data, caption, author, url = self.slides[self.index]
            image = QPixmap()
            if image.loadFromData(data):
                self.view.set_slide(image, caption, author, url)
                multiple = len(self.slides) > 1
                for arrow in self.arrows:
                    arrow.setVisible(multiple)
                if multiple:
                    self.timer.start()
                return
            self.slides.pop(self.index)
            if step > 0:
                self.index -= 1
        for arrow in self.arrows:
            arrow.hide()
        self.view.hide()

    def finish(self, message="Sync Complete"):
        self.status.setText(message)
        self.log.appendPlainText(message)
        self.log.moveCursor(QTextCursor.MoveOperation.End)
        self.stop.hide()
        self.close_button.show()
        self.progress.setRange(0, 1)
        self.progress.setFormat("%p%" if message == "Sync Complete" else "")
        self.progress.setValue(int(message == "Sync Complete"))
        if not self.isVisible():
            self._release_completed_slides()

    def _release_completed_slides(self):
        if not self.close_button.isHidden():
            self.set_slides([])
            self.view.image = QPixmap()
