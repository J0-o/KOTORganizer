from pathlib import Path

import mobase
from PyQt6.QtCore import QCoreApplication, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from kpm import LAUNCHER, VERSION_FILE, install_release, read_manifest


def kpm_directory():
    return Path(QCoreApplication.applicationDirPath()) / "tools" / "KPM"


class _InstallWorker(QThread):
    result = pyqtSignal(str)

    def run(self):
        try:
            version = install_release(kpm_directory())
            message = f"KPM {version} installed. Restart MO2 to reload its executable list."
        except Exception as error:
            message = f"KPM installation failed: {error}"
        self.result.emit(message)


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
        self.install = QPushButton()
        self.install.clicked.connect(self.start_install)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.tree = QTreeWidget()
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
        packages = []
        winners = {}
        for name in mods.allModsByProfilePriority():
            if not mods.state(name) & mobase.ModState.ACTIVE:
                continue
            mod = mods.getMod(name)
            if mod is None:
                continue
            for path in sorted(Path(mod.absolutePath()).glob("*.kpatch")):
                if path.is_file():
                    packages.append((name, path))
                    winners[path.name.casefold()] = name
        for name, path in packages:
            row = QTreeWidgetItem(self.tree, [path.stem, name, "", "", path.name])
            try:
                manifest = read_manifest(path)
                patch = manifest["patch"]
                row.setText(0, str(patch.get("name") or path.stem))
                row.setText(2, str(patch.get("version", "")))
                row.setText(3, str(patch.get("author", "")))
                for key, value in patch.items():
                    _metadata(row, key, value)
                for key, value in manifest.items():
                    if key != "patch":
                        _metadata(row, key, value)
            except Exception as error:
                _metadata(row, "Manifest error", str(error))
                row.setText(0, f"{path.stem} (unreadable manifest)")
            winner = winners[path.name.casefold()]
            if name != winner:
                row.setText(4, f"{path.name} (overridden by {winner})")
        self.empty.setVisible(not packages)
