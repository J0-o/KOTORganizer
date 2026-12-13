from configparser import Error as IniError
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import mobase
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from patcher_entries import discover_packages, output_name
from patch_targets import patch_changes


class PatchDataTab(QWidget):
    def __init__(self, parent, organizer, patcher):
        super().__init__(parent)
        self.organizer = organizer
        self.patcher = patcher
        self.packages = []
        self.file_edits = []
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Mod", "Option"])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setStretchLastSection(True)
        self.tree.setColumnWidth(0, 325)
        self.tree.setColumnWidth(1, 180)
        self.empty_notice = QLabel("No enabled mods contain .patchdata packages.")
        refresh = QPushButton("Refresh")
        clean = QPushButton("Clean Up")
        clean.setToolTip("Remove all [PATCHED] mod folders from this MO2 instance.")
        clean.clicked.connect(self.clean_up)
        runner = QPushButton("Open HoloPatcher")
        runner.clicked.connect(patcher._open_runner_dialog)
        refresh.clicked.connect(self.refresh)
        toolbar = QHBoxLayout()
        toolbar.addWidget(refresh)
        toolbar.addWidget(clean)
        toolbar.addStretch()
        toolbar.addWidget(runner)
        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(self.empty_notice)
        layout.addWidget(self.tree)
        self.tree.itemExpanded.connect(self.expand_targets)
        self.tree.currentItemChanged.connect(self.highlight_package)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        organizer.onProfileChanged(lambda *_: self.schedule())
        mods = organizer.modList()
        mods.onModInstalled(lambda *_: self.schedule())
        mods.onModMoved(lambda *_: self.schedule())
        mods.onModRemoved(lambda *_: self.schedule())
        mods.onModStateChanged(lambda *_: self.schedule())

    def clean_up(self):
        buttons = QMessageBox.StandardButton
        if QMessageBox.question(self, "Clean Up", "Remove all [PATCHED] mod folders for all profiles "
                                "in this MO2 instance, including their logs and custom priority positions?",
                                buttons.Yes | buttons.Cancel, buttons.Cancel) != buttons.Yes:
            return
        try:
            removed = self.patcher.clean_up_outputs()
        except (OSError, RuntimeError) as error:
            QMessageBox.warning(self, "Clean Up", str(error))
            return
        self.refresh()
        QMessageBox.information(self, "Clean Up", f"Removed {removed} generated mod folders.")

    def schedule(self):
        if self.isVisible():
            self.timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        self.patcher.highlight_mo2_mods()
        super().hideEvent(event)

    def highlight_package(self):
        if not self.isVisible():
            return
        item = self.package_item()
        if item is None:
            self.patcher.highlight_mo2_mods()
            return
        package = self.packages[self.tree.indexOfTopLevelItem(item)]
        source = package.path.parent.name
        output = output_name(Path(self.organizer.profilePath()), source, package.path.name,
                             package.metadata.short_choice if package.metadata else None)
        self.patcher.highlight_mo2_mods(source, output)

    def refresh(self):
        current = self.package_item()
        key = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        mods = self.organizer.modList()
        order = list(mods.allModsByProfilePriority())
        active = {name: bool(mods.state(name) & mobase.ModState.ACTIVE) for name in order}
        self.packages = discover_packages(Path(self.organizer.modsPath()), order, active)
        self.draw(key)

    def draw(self, key):
        expanded = {self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                    for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).isExpanded()}
        self.file_edits.clear()
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
            selected = None
            for package in self.packages:
                item = QTreeWidgetItem([package.path.parent.name, package.option_name])
                item.setToolTip(0, package.path.name)
                item.setToolTip(1, package.option_name or package.path.name)
                item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
                item.setData(0, Qt.ItemDataRole.UserRole, package.key)
                self.tree.addTopLevelItem(item)
                if package.key in expanded:
                    self.expand_targets(item)
                    item.setExpanded(True)
                if package.key == key:
                    selected = item
            self.tree.setCurrentItem(selected or self.tree.topLevelItem(0))
        finally:
            self.tree.blockSignals(False)
        self.empty_notice.setVisible(not self.packages)
        self.highlight_package()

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
                    actions = parent.toolTip(0).splitlines()
                    if action not in actions:
                        parent.setToolTip(0, "\n".join([*actions, action]))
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
            QTreeWidgetItem(item, [f"Cannot read patch targets: {error}"])

    def expand_file(self, item, groups):
        nodes = {(): item}
        written = set()
        for edits in groups:
            for path, value in edits:
                parent = item
                for depth, label in enumerate(path, 1):
                    prefix = path[:depth]
                    if prefix not in nodes:
                        nodes[prefix] = QTreeWidgetItem(parent, [label])
                    parent = nodes[prefix]
                separator = " → " if path in written else " = "
                parent.setText(0, f"{parent.text(0)}{separator}{value}")
                written.add(path)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)

    @staticmethod
    def decode_recipe(data):
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1252", errors="replace")
