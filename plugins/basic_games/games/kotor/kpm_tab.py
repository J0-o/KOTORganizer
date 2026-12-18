from pathlib import Path
from zipfile import BadZipFile

import mobase
from PyQt6.QtCore import QCoreApplication, QFile, QSignalBlocker, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from kpm import LAUNCHER, VERSION_FILE, executable_hashes, game_version_label, install_release, read_manifest
from ui_theme import mo2_conflict_red, refresh_mo2, tree_conflict_row_color

MANIFEST_DETAILS_ROLE = Qt.ItemDataRole.UserRole + 1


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


class KpmTab(QWidget):
    def __init__(self, parent, organizer, game, highlight_mods):
        super().__init__(parent)
        self.organizer = organizer
        self.game = game
        self.highlight_mods = highlight_mods
        self.run_selector = parent.findChild(QComboBox, "executablesListBox") if parent else None
        self.install = QPushButton()
        self.install.clicked.connect(self.start_install)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.game_version = QLabel()
        self.tree = QTreeWidget()
        self.tree.itemChanged.connect(self.toggle_patch)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.patch_menu)
        self.tree.setRootIsDecorated(False)
        self.tree.setItemsExpandable(False)
        self.tree.setHeaderLabels(["Patch", "Mod"])
        self.tree.setColumnWidth(0, 240)
        self.tree.setColumnWidth(1, 250)
        self.empty = QLabel("No enabled mods contain root-level .kpatch files.")
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.install)
        toolbar.addWidget(self.status, 1)
        toolbar.addWidget(self.game_version)
        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(self.empty)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Patch manifest details")
        self.details.setPlaceholderText("Select a patch to see its manifest details.")
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.tree)
        splitter.addWidget(self.details)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([300, 150])
        splitter.handle(1).setToolTip("Drag to resize patch details")
        layout.addWidget(splitter, 1)
        self.tree.currentItemChanged.connect(self.show_selection)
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
        mods.onModStateChanged(lambda _changes: self.schedule())
        for signal in (mods.onModInstalled, mods.onModRemoved, mods.onModMoved):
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
        if index > 0 and self.run_selector.findText(self.game.kpm_executable_title) >= 0:
            self.organizer.setPersistent(self.organizer.managedGame().name(), "kpmRunSelectionUserChoice",
                                         self.run_selector.itemText(index) != self.game.kpm_executable_title)

    def schedule_selection(self, *_):
        self.selection_timer.start(0)

    def select_on_detection(self):
        if self.run_selector is None or not self.run_selector.isEnabled():
            return
        if self.organizer.persistent(self.organizer.managedGame().name(), "kpmRunSelectionUserChoice", False):
            return
        index = self.run_selector.findText(self.game.kpm_executable_title)
        if index >= 0 and index != self.run_selector.currentIndex() and (kpm_directory() / LAUNCHER).is_file():
            self.run_selector.setCurrentIndex(index)

    def install_finished(self, version):
        self.select_on_detection()
        message = f"KPM {version} installed."
        if self.run_selector is None or self.run_selector.findText(self.game.kpm_executable_title) < 0:
            message += f" Restart MO2 to load {self.game.kpm_executable_title} in the Run menu."
        self.status.setText(message)
        self.refresh()

    def schedule(self, *_):
        if self.isVisible():
            self.timer.start(100)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        self.highlight_mods()
        super().hideEvent(event)

    def show_selection(self):
        row = self.tree.currentItem()
        if row is None:
            self.details.clear()
        else:
            role = Qt.ItemDataRole.UserRole
            self.details.setPlainText("\n".join(filter(None, (row.data(1, role), row.data(0, MANIFEST_DETAILS_ROLE)))))
        if self.isVisible():
            if row is None:
                self.highlight_mods()
            else:
                self.highlight_mods(row.text(1))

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
        current = self.tree.currentItem()
        selected = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        self.tree.clear()
        mods = self.organizer.modList()
        executable = Path(self.game.gameDirectory().absoluteFilePath(self.game.binaryName()))
        hashes = executable_hashes(executable)
        version = game_version_label(kpm_directory() / "bin/AddressDatabases", hashes)
        conflict_color = tree_conflict_row_color(self.tree, mo2_conflict_red(), 0.34)
        for name in mods.allModsByProfilePriority():
            if not mods.state(name) & mobase.ModState.ACTIVE:
                continue
            mod = mods.getMod(name)
            if mod is None:
                continue
            for path in sorted(Path(mod.absolutePath()).glob("*.kpatch*")):
                if path.name.casefold().endswith((".kpatch", ".kpatch.mohidden")) and path.is_file():
                    row, manifest_version = self.add_patch(name, path, executable.name, hashes, conflict_color)
                    version = version or manifest_version
                    if str(path) == selected:
                        self.tree.setCurrentItem(row)
        fallback = "Unrecognized version" if hashes else "Executable unavailable"
        self.game_version.setText(version or f"{executable.name} · {fallback}")
        self.game_version.setToolTip(str(executable))
        self.update_winners()
        self.show_selection()
        self.empty.setVisible(self.tree.topLevelItemCount() == 0)

    def add_patch(self, name, path, exe_name, hashes, conflict_color):
        hidden = path.suffix.casefold() == ".mohidden"
        filename = path.stem if hidden else path.name
        title = Path(filename).stem
        row = QTreeWidgetItem([title, name])
        row.setData(0, Qt.ItemDataRole.UserRole, str(path))
        row.setCheckState(0, Qt.CheckState.Unchecked if hidden else Qt.CheckState.Checked)
        unsupported = False
        matched_version = ""
        details = []
        try:
            manifest = read_manifest(path)
            patch = manifest["patch"]
            row.setText(0, str(patch.get("name") or title))
            for key in ("version", "author"):
                if patch.get(key):
                    details.append(f"{key.title()}: {patch[key]}")
            tooltip = str(patch.get("description") or "").strip()
            versions = patch.get("supported_versions", {})
            if not isinstance(versions, dict):
                raise ValueError("Invalid supported_versions table")
            if versions:
                details.append("Supported versions: " + ", ".join(versions))
            if not versions:
                reason = "This patch lists no supported executable versions."
                unsupported = True
            elif not hashes:
                reason = f"Compatibility unknown: could not read {exe_name}."
            elif hashes.isdisjoint(str(value).lower() for value in versions.values()):
                reason = f"This patch does not list your version of {exe_name}."
                unsupported = True
            else:
                reason = ""
                matched_version = next(key for key, digest in versions.items() if str(digest).lower() in hashes)
            tooltip = "\n\n".join(filter(None, (tooltip, reason)))
        except (OSError, BadZipFile, KeyError, ValueError, RuntimeError) as error:
            tooltip = f"Manifest error: {error}"
            row.setText(0, f"{title} (unreadable manifest)")
        details.append(tooltip)
        row.setData(0, MANIFEST_DETAILS_ROLE, "\n".join(filter(None, details)))
        for column in range(row.columnCount()):
            row.setToolTip(column, tooltip)
            if unsupported:
                row.setBackground(column, conflict_color)
        self.tree.addTopLevelItem(row)
        return row, matched_version

    def patch_menu(self, position):
        row = self.tree.itemAt(position)
        if row is None:
            return
        path = Path(row.data(0, Qt.ItemDataRole.UserRole))
        mod_name = row.text(1)
        menu = QMenu(self)
        delete = menu.addAction("Delete patch…")
        if menu.exec(self.tree.viewport().mapToGlobal(position)) is delete:
            self.delete_patch(path, mod_name)

    def delete_patch(self, path, mod_name):
        buttons = QMessageBox.StandardButton
        if QMessageBox.question(self, "Delete KPM patch",
                                f"Move {path.name} from {mod_name} to the Recycle Bin?\n\n"
                                "This affects every profile that uses this mod.",
                                buttons.Yes | buttons.Cancel, buttons.Cancel) != buttons.Yes:
            return
        if not QFile(str(path)).moveToTrash():
            QMessageBox.warning(self, "Delete KPM patch", f"Could not move {path.name} to the Recycle Bin.")
            return
        self.refresh()
        refresh_mo2(self.organizer, self)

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
            row.setData(1, Qt.ItemDataRole.UserRole, f"File: {label}")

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
        self.show_selection()
        refresh_mo2(self.organizer, self)
