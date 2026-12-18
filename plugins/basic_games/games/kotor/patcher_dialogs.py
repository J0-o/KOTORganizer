
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget




class _PatcherRunnerDialog(QDialog):

    def __init__(self, parent: QWidget | None, owner: "PatcherController"):
        super().__init__(parent)
        self._owner = owner
        self.setWindowTitle("Patcher")
        self.resize(860, 620)
        self._busy_frames = ("|", "/", "-", "\\")
        self._busy_frame = 0
        self._busy_text = "Ready"

        layout = QVBoxLayout(self)
        buttons = QHBoxLayout()
        self._run_patcher_btn = QPushButton("Start", self)
        self._run_patcher_btn.clicked.connect(self._owner._run_patcher)
        self._stop_btn = QPushButton("Stop", self)
        self._stop_btn.setAutoDefault(False)
        self._stop_btn.setDefault(False)
        self._stop_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._owner._stop_patcher)
        buttons.addWidget(self._run_patcher_btn)
        buttons.addWidget(self._stop_btn)
        self._status_label = QLabel("Ready", self)
        buttons.addWidget(self._status_label)
        buttons.addStretch()
        layout.addLayout(buttons)

        self._log_box = QPlainTextEdit(self)
        self._log_box.setReadOnly(True)
        self._log_box.setPlaceholderText("Patcher prepare/run logs will appear here.")
        self._log_box.document().setMaximumBlockCount(20000)
        layout.addWidget(self._log_box, 1)

        self._busy_timer = QTimer(self)
        self._busy_timer.setInterval(180)
        self._busy_timer.timeout.connect(self._advance_busy_status)


    def set_log_text(self, text: str):
        self._log_box.setPlainText(text)
        self._log_box.verticalScrollBar().setValue(self._log_box.verticalScrollBar().maximum())


    def append_log_text(self, text: str):
        if not text:
            return
        self._log_box.moveCursor(QTextCursor.MoveOperation.End)
        self._log_box.insertPlainText(text)
        self._log_box.ensureCursorVisible()


    def _advance_busy_status(self):
        self._busy_frame = (self._busy_frame + 1) % len(self._busy_frames)
        self._status_label.setText(f"{self._busy_frames[self._busy_frame]} {self._busy_text}")


    def set_busy_status(self, status: str):
        self._busy_text = status
        if self._busy_timer.isActive():
            self._status_label.setText(f"{self._busy_frames[self._busy_frame]} {self._busy_text}")


    def set_running(self, running: bool, status: str = "Running"):
        self._run_patcher_btn.setEnabled(not running)
        self._stop_btn.setEnabled(running)
        if running:
            self._busy_text = status
            self._busy_frame = 0
            self._status_label.setText(f"{self._busy_frames[self._busy_frame]} {self._busy_text}")
            self._busy_timer.start()
        else:
            self._busy_timer.stop()
            self._status_label.setText("Ready")
