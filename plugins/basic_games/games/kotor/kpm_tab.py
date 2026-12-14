from pathlib import Path

import mobase
from PyQt6.QtCore import QCoreApplication, QSignalBlocker, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from kpm import EXECUTABLE_TITLE, LAUNCHER, VERSION_FILE, install_release, read_manifest
from ui_theme import refresh_mo2


def kpm_directory():
    return Path(QCoreApplication.applicationDirPath()) / "tools" / "KPM"


class _InstallWorker(QThread):
    result = pyqtSignal(str)
    installed = pyqtSignal(str)

    def run(self):
        try:
            version = install_release(kpm_directory())
        except Exception as error:
            self.result.emit(f"KPM installation failed: {error}")
        else:
            self.installed.emit(version)


def _metadata(parent, key, value):
    row = QTreeWidgetItem(parent, [str(key)])
    if isinstance(value, dict):
        for name, child in value.items():
            _metadata(row, name, child)
    elif isinstance(value, list) and any(isinstance(child, (list, dict)) for child in value):
        for index, child in enumerate(value, 1):
            _metadata(row, index, child)
    else:
        row.setText(1, ", ".join(map(str, value)) if isinstance(value, list) else str(value))
        row.setToolTip(1, row.text(1))


class KpmTab(QWidget):
    def __init__(self, parent, organizer):
        super().__init__(parent)
        self.organizer = organizer
        self.run_selector = parent.findChild(QComboBox, "executablesListBox") if parent else None
        self.install = QPushButton()
        self.install.clicked.connect(self.start_install)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.tree = QTreeWidget()
        self.tree.itemChanged.connect(self.toggle_patch)
        self.tree.setHeaderLabels(["Patch", "Source mod / value", "Version", "Author", "File"])
        self.tree.setColumnWidth(0, 240)
        self.tree.setColumnWidth(1, 250)
        self.empty = QLabel("No enabled mods contain root-level .kpatch files.")
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.install)
        toolbar.addWidget(self.status, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(self.empty)
        layout.addWidget(self.tree)
        self.worker = _InstallWorker(self)
        self.worker.result.connect(self.status.setText)
        self.worker.installed.connect(self.install_finished)
        self.worker.finished.connect(self.update_button)
        QCoreApplication.instance().aboutToQuit.connect(lambda: self.worker.wait())
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        organizer.onProfileChanged(self.schedule)
        mods = organizer.modList()
        for signal in (mods.onModStateChanged, mods.onModInstalled, mods.onModRemoved, mods.onModMoved):
            signal(self.schedule)
        self.update_button()
        self.selection_timer = QTimer(self)
        self.selection_timer.setSingleShot(True)
        self.selection_timer.timeout.connect(self.select_on_detection)
        if self.run_selector is not None:
            self.run_selector.model().rowsInserted.connect(self.schedule_selection)
            self.run_selector.currentIndexChanged.connect(self.schedule_selection)
            self.run_selector.activated.connect(self.user_selected_executable)
            self.schedule_selection()

    def user_selected_executable(self, index):
        if index > 0 and self.run_selector.findText(EXECUTABLE_TITLE) >= 0:
            self.organizer.setPersistent(self.organizer.managedGame().name(), "kpmRunSelectionUserChoice",
                                         self.run_selector.itemText(index) != EXECUTABLE_TITLE)

    def schedule_selection(self, *_):
        self.selection_timer.start(0)

    def select_on_detection(self):
        if self.run_selector is None or not self.run_selector.isEnabled():
            return
        if self.organizer.persistent(self.organizer.managedGame().name(), "kpmRunSelectionUserChoice", False):
            return
        index = self.run_selector.findText(EXECUTABLE_TITLE)
        if index >= 0 and index != self.run_selector.currentIndex() and (kpm_directory() / LAUNCHER).is_file():
            self.run_selector.setCurrentIndex(index)

    def install_finished(self, version):
        self.select_on_detection()
        message = f"KPM {version} installed."
        if self.run_selector is None or self.run_selector.findText(EXECUTABLE_TITLE) < 0:
            message += f" Restart MO2 to load {EXECUTABLE_TITLE} in the Run menu."
        self.status.setText(message)

    def schedule(self, *_):
        if self.isVisible():
            self.timer.start(100)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def update_button(self):
        installed = (kpm_directory() / LAUNCHER).is_file()
        self.install.setText("Update KOTOR Patch Manager" if installed else "Install KOTOR Patch Manager")
        self.install.setEnabled(not self.worker.isRunning())
        marker = kpm_directory() / VERSION_FILE
        if installed and marker.is_file() and not self.status.text():
            self.status.setText(f"KPM {marker.read_text().strip()} installed")

    def start_install(self):
        if self.worker.isRunning():
            return
        self.install.setEnabled(False)
        self.status.setText("Checking the latest KPM release…")
        self.worker.start()

    def refresh(self):
        self.tree.clear()
        mods = self.organizer.modList()
        for name in mods.allModsByProfilePriority():
            if not mods.state(name) & mobase.ModState.ACTIVE:
                continue
            mod = mods.getMod(name)
            if mod is None:
                continue
            for path in sorted(Path(mod.absolutePath()).glob("*.kpatch*")):
                if path.name.casefold().endswith((".kpatch", ".kpatch.mohidden")) and path.is_file():
                    self.add_patch(name, path)
        self.update_winners()
        self.empty.setVisible(self.tree.topLevelItemCount() == 0)

    def add_patch(self, name, path):
        hidden = path.suffix.casefold() == ".mohidden"
        filename = path.stem if hidden else path.name
        title = Path(filename).stem
        row = QTreeWidgetItem([title, name, "", "", filename])
        row.setData(0, Qt.ItemDataRole.UserRole, str(path))
        row.setCheckState(0, Qt.CheckState.Unchecked if hidden else Qt.CheckState.Checked)
        row.setToolTip(0, "Enable or hide this file in the source mod for all profiles that use it.")
        try:
            manifest = read_manifest(path)
            patch = manifest["patch"]
            row.setText(0, str(patch.get("name") or title))
            row.setText(2, str(patch.get("version", "")))
            row.setText(3, str(patch.get("author", "")))
            for key, value in patch.items():
                _metadata(row, key, value)
            for key, value in manifest.items():
                if key != "patch":
                    _metadata(row, key, value)
        except Exception as error:
            _metadata(row, "Manifest error", str(error))
            row.setText(0, f"{title} (unreadable manifest)")
        self.tree.addTopLevelItem(row)

    def update_winners(self):
        winners = {}
        for index in reversed(range(self.tree.topLevelItemCount())):
            row = self.tree.topLevelItem(index)
            path = Path(row.data(0, Qt.ItemDataRole.UserRole))
            label = path.name
            if row.checkState(0) == Qt.CheckState.Checked:
                winner = winners.setdefault(label.casefold(), row.text(1))
                if winner != row.text(1):
                    label += f" (overridden by {winner})"
            row.setText(4, label)

    def toggle_patch(self, row, column):
        if column != 0 or row.parent() is not None:
            return
        path = Path(row.data(0, Qt.ItemDataRole.UserRole))
        hidden = path.suffix.casefold() == ".mohidden"
        if hidden != (row.checkState(0) == Qt.CheckState.Checked):
            return
        destination = path.with_suffix("") if hidden else path.with_name(path.name + ".mohidden")
        try:
            if destination.exists():
                raise FileExistsError(f"{destination.name} already exists in {row.text(1)}.")
            path.rename(destination)
        except OSError as error:
            with QSignalBlocker(self.tree):
                row.setCheckState(0, Qt.CheckState.Unchecked if hidden else Qt.CheckState.Checked)
            QMessageBox.warning(self, "KPM patch", str(error))
            return
        with QSignalBlocker(self.tree):
            row.setData(0, Qt.ItemDataRole.UserRole, str(destination))
            self.update_winners()
        refresh_mo2(self.organizer, self)
