from configparser import Error as IniError
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import mobase
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from patcher_entries import discover_packages, output_name, save_packages
from patch_targets import patch_changes


class PatchDataTab(QWidget):
    def __init__(self, parent, organizer, patcher):
        super().__init__(parent)
        self.organizer = organizer
        self.patcher = patcher
        self.profile = None
        self.all_packages = []
        self.packages = []
        self.preview_key = None
        self.file_edits = []
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Mod", "Option", "Status / change"])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setStretchLastSection(True)
        self.tree.setColumnWidth(0, 325)
        self.tree.setColumnWidth(1, 180)
        self.recipe = QPlainTextEdit()
        self.recipe.setReadOnly(True)
        self.files = QListWidget()
        preview = QTabWidget()
        preview.addTab(self.recipe, "changes.ini")
        preview.addTab(self.files, "Package files")
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.tree)
        split.addWidget(preview)
        self.summary = QLabel()
        refresh = QPushButton("Refresh")
        runner = QPushButton("Open Patcher")
        runner.clicked.connect(patcher._open_runner_dialog)
        refresh.clicked.connect(self.refresh)
        toolbar = QHBoxLayout()
        toolbar.addWidget(refresh)
        toolbar.addStretch()
        toolbar.addWidget(runner)
        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(self.summary)
        layout.addWidget(split)
        self.tree.currentItemChanged.connect(self.show_package)
        self.tree.itemExpanded.connect(self.expand_targets)
        self.tree.itemChanged.connect(self.toggle)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        organizer.onProfileChanged(lambda *_: self.schedule())
        mods = organizer.modList()
        mods.onModInstalled(lambda *_: self.schedule())
        mods.onModMoved(lambda *_: self.schedule())
        mods.onModRemoved(lambda *_: self.schedule())
        mods.onModStateChanged(lambda *_: self.schedule())

    def schedule(self):
        if self.isVisible():
            self.timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        current = self.package_item()
        key = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        self.profile = Path(self.organizer.profilePath())
        mods = self.organizer.modList()
        order = list(mods.allModsByProfilePriority())
        active = {name: bool(mods.state(name) & mobase.ModState.ACTIVE) for name in order}
        self.all_packages = discover_packages(Path(self.organizer.modsPath()), order, active,
                                              self.patcher._load_enabled_state(self.profile), self.profile)
        self.packages = [package for package in self.all_packages if package.active_mod]
        self.draw(key)

    def draw(self, key):
        expanded = {self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                    for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).isExpanded()}
        self.preview_key = None
        self.file_edits.clear()
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
            selected = None
            for package in self.packages:
                item = QTreeWidgetItem([package.path.parent.name, package.option_name, "Ready"])
                item.setToolTip(0, package.path.name)
                item.setToolTip(1, package.option_name or package.path.name)
                item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
                item.setData(0, Qt.ItemDataRole.UserRole, package.key)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Checked if package.enabled else Qt.CheckState.Unchecked)
                self.tree.addTopLevelItem(item)
                if package.key in expanded:
                    self.expand_targets(item)
                    item.setExpanded(True)
                if package.key == key:
                    selected = item
            self.tree.setCurrentItem(selected or self.tree.topLevelItem(0))
        finally:
            self.tree.blockSignals(False)
        self.summary.setText("Packages are listed by source mod priority. Builds follow [PATCHED] output priority." if self.packages
                             else "No enabled mods contain .patchdata packages.")
        self.show_package()

    def package_item(self):
        item = self.tree.currentItem()
        while item is not None and item.parent() is not None:
            item = item.parent()
        return item

    def expand_targets(self, item):
        if item.childCount():
            return
        if item.parent() is not None:
            index = item.data(0, Qt.ItemDataRole.UserRole)
            if index is not None:
                self.expand_file(item, self.file_edits[index])
            return
        package = self.packages[self.tree.indexOfTopLevelItem(item)]
        nodes = {(): item}
        try:
            if self.preview_key == package.key:
                text = self.recipe.toPlainText()
            else:
                with ZipFile(package.path) as archive:
                    text = self.decode_recipe(archive.read("changes.ini"))
            for parts, action, edits in sorted(patch_changes(text), key=lambda change: change[0]):
                parent = item
                for depth, label in enumerate(parts, 1):
                    path = tuple(part.casefold() for part in parts[:depth])
                    if path not in nodes:
                        nodes[path] = QTreeWidgetItem(parent, [label])
                    parent = nodes[path]
                if parts:
                    actions = parent.text(2).split(", ") if parent.text(2) else []
                    if action not in actions:
                        parent.setText(2, ", ".join([*actions, action]))
                    if edits:
                        index = parent.data(0, Qt.ItemDataRole.UserRole)
                        if index is None:
                            index = len(self.file_edits)
                            self.file_edits.append([])
                            parent.setData(0, Qt.ItemDataRole.UserRole, index)
                            parent.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
                        self.file_edits[index].append(edits)
            if not item.childCount():
                QTreeWidgetItem(item, ["No file changes declared"])
        except (OSError, BadZipFile, KeyError, RuntimeError, ValueError, IniError) as error:
            QTreeWidgetItem(item, ["Cannot read patch targets", "", str(error)])

    def expand_file(self, item, groups):
        nodes = {(): item}
        for edits in groups:
            for path, value in edits:
                parent = item
                for depth, label in enumerate(path, 1):
                    prefix = path[:depth]
                    if prefix not in nodes:
                        nodes[prefix] = QTreeWidgetItem(parent, [label])
                    parent = nodes[prefix]
                previous = parent.text(2)
                parent.setText(2, f"{previous} → {value}" if previous else value)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)

    @staticmethod
    def decode_recipe(data):
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1252", errors="replace")

    def show_package(self, *_):
        index = self.tree.indexOfTopLevelItem(self.package_item())
        if index >= 0 and self.preview_key == self.packages[index].key:
            return
        self.preview_key = None
        self.recipe.clear()
        self.files.clear()
        if index < 0:
            return
        package = self.packages[index]
        try:
            with ZipFile(package.path) as archive:
                names = sorted(info.filename for info in archive.infolist() if not info.is_dir())
                self.files.addItems(names)
                data = archive.read("changes.ini")
            self.recipe.setPlainText(self.decode_recipe(data))
            self.preview_key = package.key
        except (OSError, BadZipFile, KeyError, RuntimeError, ValueError) as error:
            self.recipe.setPlainText(f"Cannot read {package.path.name}\n{error}")

    def generated_name(self, package):
        return output_name(self.profile, package.path.parent.name, package.path.name,
                           package.metadata.short_choice if package.metadata else None)

    def toggle(self, item, column):
        if column == 0 and item.parent() is None:
            package = self.packages[self.tree.indexOfTopLevelItem(item)]
            package.enabled = item.checkState(0) == Qt.CheckState.Checked
            if self.persist() and not package.enabled:
                mods = self.organizer.modList()
                name = self.generated_name(package)
                if self.patcher._owns_package_output(package) and mods.state(name) & mobase.ModState.ACTIVE:
                    mods.setActive(name, False)

    def persist(self):
        if self.profile != Path(self.organizer.profilePath()):
            self.schedule()
            return False
        try:
            save_packages(self.profile, self.all_packages)
        except OSError as error:
            QMessageBox.warning(self, "Patch Data", str(error))
            self.schedule()
            return False
        self.patcher.schedule_refresh()
        return True
