import os

import mobase
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from basic_games.basic_features import BasicModDataChecker, GlobPatterns
from basic_games.basic_features.utils import is_directory
from patcher_entries import is_output_marker

KPM_CONFIG_DIRS = {"mod options", "commands"}


def _is_root_game_file(name):
    return name.lower() == "dialog.tlk" or name.lower().endswith(".kpatch")



class KotorModDataCheckerBase(BasicModDataChecker):
    _valid_map = {
        "override": (
            ".2da", ".are", ".bik", ".dlg", ".dds", ".fac", ".git", ".gui",
            ".ifo", ".jrl", ".lip", ".lyt", ".mdl", ".mdx", ".mp3",
            ".ncs", ".nss", ".ssf", ".tga", ".tpc", ".txi", ".utc",
            ".utd", ".ute", ".uti", ".utm", ".utp", ".uts", ".utt",
            ".utw", ".wav", ".wok",
        ),
        "movies": (".bik",),
        **dict.fromkeys(KPM_CONFIG_DIRS, ()),
        "data": (".bif",),
        "lips": (".mod",),
        "modules": (".erf", ".rim", ".mod"),
        "streammusic": (".wav",),
        "streamsounds": (".wav",),
        "streamwaves": (".wav",),
        "streamvoice": (".wav",),
        "texturepacks": (".erf",),
    }

    _ignored_exts = (
        ".txt", ".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".gif",
        ".md", ".rtf", ".doc", ".docx", ".ini", ".html", ".url",
        ".log", ".bak", ".xml", ".docx#",
    )

    _restricted_dirs = {"data"}


    def __init__(self):
        all_exts = tuple(ext for exts in self._valid_map.values() for ext in exts)
        self._all_valid_exts = {ext.lower() for ext in all_exts}
        super().__init__(GlobPatterns(all_exts))


    def _iter_dirs(self, node):
        for entry in list(node):
            if is_directory(entry):
                yield entry
                if entry.name().casefold() not in KPM_CONFIG_DIRS:
                    yield from self._iter_dirs(entry)


    def _find_dirs_named(self, node, name_lower: str):
        name_lower = name_lower.lower()
        return [directory for directory in self._iter_dirs(node) if directory.name().lower() == name_lower]


    def _find_entry_by_relpath(self, node, relpath: str):
        parts = [part for part in relpath.replace("\\", "/").split("/") if part]
        if not parts:
            return None
        current = node
        for index, part in enumerate(parts):
            match = next((child for child in list(current) if child.name().lower() == part.lower()), None)
            if match is None:
                return None
            if index == len(parts) - 1:
                return match
            if not is_directory(match):
                return None
            current = match
        return None


    def _is_ignored_source_dir_name(self, name: str) -> bool:
        return name.lower().startswith("source")


    def _is_valid_mod_file(self, file_node) -> bool:
        if is_directory(file_node):
            return False
        file_name = file_node.name().lower()
        if _is_root_game_file(file_name):
            return True
        _, ext = os.path.splitext(file_name)
        if ext in self._ignored_exts:
            return False
        return ext in self._all_valid_exts


    def _cleanup_root(self, filetree: mobase.IFileTree):
        valid_top = set(self._valid_map.keys()) | {"dialog.tlk", "override", "meta.ini"}
        ignored = self._ignored_exts
        valid_exts = set(ext for exts in self._valid_map.values() for ext in exts)

        for entry in list(filetree):
            if entry.name().lower() in valid_top or _is_root_game_file(entry.name()) or is_output_marker(entry.name().lower()):
                continue
            entry.detach()

        override_dirs = self._find_dirs_named(filetree, "override")
        if not override_dirs:
            return

        override = override_dirs[0]
        for child in list(override):
            if is_directory(child):
                child.detach()
                continue
            if _is_root_game_file(child.name()):
                filetree.move(child, child.name())
                continue

            _, ext = os.path.splitext(child.name().lower())
            if ext in ignored or ext not in valid_exts:
                child.detach()


    def dataLooksValid(self, filetree: mobase.IFileTree) -> mobase.ModDataChecker.CheckReturn:
        root_files = {entry.name().lower() for entry in filetree if entry.isFile()}
        if any(name.endswith((".patchdata", ".kpatch", ".kpatch.mohidden")) or is_output_marker(name) for name in root_files):
            return mobase.ModDataChecker.VALID
        if self._find_dirs_named(filetree, "tslpatchdata"):
            return mobase.ModDataChecker.INVALID

        for directory in self._iter_dirs(filetree):
            if directory.name().lower() in self._restricted_dirs:
                return mobase.ModDataChecker.INVALID

        ignored = self._ignored_exts


        def parent_has_valid_dir(node) -> bool:
            parent = node.parent()
            while parent is not None and parent != filetree:
                if parent.name().lower() in self._valid_map:
                    return True
                parent = parent.parent()
            return False

        for entry in list(filetree):
            if not is_directory(entry):
                continue
            if self._is_ignored_source_dir_name(entry.name()):
                continue
            if entry.name().lower() in self._valid_map:
                continue

            for child in list(entry):
                if self._is_valid_mod_file(child):
                    return mobase.ModDataChecker.FIXABLE

            for child in list(entry):
                if not is_directory(child):
                    continue
                if child.name().lower() in self._valid_map:
                    for grandchild in list(child):
                        if self._is_valid_mod_file(grandchild):
                            return mobase.ModDataChecker.FIXABLE

        for directory in self._iter_dirs(filetree):
            if self._is_ignored_source_dir_name(directory.name()):
                continue
            if directory.name().lower() in self._valid_map:
                continue
            if parent_has_valid_dir(directory):
                continue
            for child in list(directory):
                if self._is_valid_mod_file(child):
                    return mobase.ModDataChecker.FIXABLE

        has_top_level_game_dir = False
        has_nested_game_dir = False
        for entry in list(filetree):
            if is_directory(entry) and entry.name().lower() in self._valid_map:
                has_top_level_game_dir = True
                continue
            if is_directory(entry):
                for directory in self._iter_dirs(entry):
                    if directory.name().lower() in self._valid_map:
                        has_nested_game_dir = True
                        break
            if has_nested_game_dir:
                break

        if has_nested_game_dir and not has_top_level_game_dir:
            return mobase.ModDataChecker.FIXABLE
        if has_top_level_game_dir:
            for entry in list(filetree):
                if is_directory(entry):
                    if entry.name().lower() not in self._valid_map:
                        return mobase.ModDataChecker.FIXABLE
                    continue
                if entry.name().lower() not in {"dialog.tlk", "meta.ini"} and not is_output_marker(entry.name().lower()):
                    return mobase.ModDataChecker.FIXABLE
            return mobase.ModDataChecker.VALID

        all_valid_exts = tuple(ext for exts in self._valid_map.values() for ext in exts)
        if any(not is_directory(entry) and entry.name().lower().endswith(all_valid_exts) for entry in filetree):
            return mobase.ModDataChecker.FIXABLE

        if any(not is_directory(entry) and entry.name().lower() == "dialog.tlk" for entry in filetree):
            return mobase.ModDataChecker.VALID

        return mobase.ModDataChecker.INVALID


    def loose_sources(self, filetree):
        sources = {}

        def collect(node, prefix):
            if prefix and node.name().casefold() in KPM_CONFIG_DIRS:
                sources[prefix] = node
                return
            if any(self._is_valid_mod_file(entry) for entry in node):
                label = prefix or "(root)"
                if label in sources:
                    label = "./" + label
                sources[label] = node
            for entry in node:
                if is_directory(entry) and not self._is_ignored_source_dir_name(entry.name()):
                    collect(entry, f"{prefix}/{entry.name()}" if prefix else entry.name())

        collect(filetree, "")
        return sources


    def fix(self, filetree: mobase.IFileTree) -> mobase.IFileTree | None:
        return self.fix_sources(filetree)


    def fix_sources(self, filetree, extract_file=None):
        if self._find_dirs_named(filetree, "tslpatchdata"):
            return None
        loose_mapping = self.loose_sources(filetree)
        valid_dirs = [node for node in loose_mapping.values() if node != filetree]

        def _iter_valid_loose_moves(node):
            def option_files(directory, prefix):
                for child in directory:
                    destination = f"{prefix}/{child.name()}"
                    if is_directory(child):
                        yield from option_files(child, destination)
                    else:
                        yield child, destination

            if node != filetree and node.name().casefold() in KPM_CONFIG_DIRS:
                yield from option_files(node, node.name())
                return
            for child in node:
                if self._is_valid_mod_file(child):
                    destination = child.name() if _is_root_game_file(child.name()) else f"override/{child.name()}"
                    yield child, destination

        root_files = [entry for entry in list(filetree) if not is_directory(entry)]
        loose_valid = [entry for entry in root_files if self._is_valid_mod_file(entry)]
        total_choices = len(valid_dirs) + (1 if loose_valid else 0)

        top_level_game_dirs = [
            entry
            for entry in list(filetree)
            if is_directory(entry) and entry.name().lower() in self._valid_map
        ]
        extra_valid_dirs = [
            directory
            for directory in valid_dirs
            if not (directory.parent() == filetree and directory.name().lower() in self._valid_map)
        ]
        if top_level_game_dirs and not loose_valid and not extra_valid_dirs:
            self._cleanup_root(filetree)
            return filetree

        if total_choices > 1:
            def _choose_install_sources(loose_labels: list[str]) -> list[str] | None:
                dialog = QDialog()
                dialog.setWindowTitle("Select Install Sources")
                dialog.resize(800, 450)
                layout = QVBoxLayout(dialog)
                loose_panel = QWidget(dialog)
                loose_layout = QVBoxLayout(loose_panel)
                loose_layout.setContentsMargins(0, 0, 0, 0)
                loose_layout.addWidget(QLabel("Loose-file mod sources"))
                loose_layout.addWidget(
                    QLabel("Check sources to install, then drag to set consolidation order.")
                )
                location_list = QListWidget(loose_panel)
                location_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
                location_list.setDefaultDropAction(Qt.DropAction.MoveAction)
                location_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
                location_list.setDragEnabled(True)
                location_list.setAcceptDrops(True)
                location_list.setDropIndicatorShown(True)
                location_list.setDragDropOverwriteMode(False)
                for label in loose_labels:
                    item = QListWidgetItem(label)
                    item.setFlags(
                        item.flags()
                        | Qt.ItemFlag.ItemIsUserCheckable
                        | Qt.ItemFlag.ItemIsDragEnabled
                        | Qt.ItemFlag.ItemIsSelectable
                        | Qt.ItemFlag.ItemIsEnabled
                    )
                    item.setCheckState(Qt.CheckState.Unchecked)
                    location_list.addItem(item)
                if not loose_labels:
                    location_list.setEnabled(False)
                loose_layout.addWidget(location_list)

                controls = QHBoxLayout()
                select_all_button = QPushButton("Select All", loose_panel)
                clear_all_button = QPushButton("Clear All", loose_panel)
                controls.addWidget(select_all_button)
                controls.addWidget(clear_all_button)
                controls.addStretch(1)
                loose_layout.addLayout(controls)
                split = QSplitter(Qt.Orientation.Horizontal, dialog)
                split.addWidget(loose_panel)
                file_panel = QWidget()
                file_layout = QVBoxLayout(file_panel)
                file_layout.setContentsMargins(0, 0, 0, 0)
                file_layout.addWidget(QLabel("Files in selected source"))
                preview = QListWidget()
                file_layout.addWidget(preview)
                split.addWidget(file_panel)
                layout.addWidget(split)
                preview_files = []

                def show_files(current, _previous):
                    preview.clear()
                    preview_files.clear()
                    if current is None:
                        return
                    files = sorted(_iter_valid_loose_moves(loose_mapping[current.text()]),
                                   key=lambda pair: pair[0].name().casefold())
                    for entry, destination in files:
                        preview_files.append(entry)
                        item = QListWidgetItem(entry.name(), preview)
                        item.setToolTip(f"Installs to {destination}")

                def open_file(item):
                    entry = preview_files[preview.row(item)]
                    try:
                        if extract_file is None:
                            raise RuntimeError("Open this archive through the KOTORganizer installer to preview files.")
                        path = extract_file(entry)
                        if not path or not os.path.isfile(path):
                            raise RuntimeError("MO2 could not extract the selected file.")
                        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
                            raise RuntimeError(f"Windows could not open {entry.name()} with an associated application.")
                    except Exception as error:
                        QMessageBox.warning(dialog, "Open file", str(error))

                preview.itemDoubleClicked.connect(open_file)
                location_list.currentItemChanged.connect(show_files)
                location_list.setCurrentRow(0)


                def _set_loose_checks(state: Qt.CheckState):
                    for i in range(location_list.count()):
                        location_list.item(i).setCheckState(state)


                select_all_button.clicked.connect(lambda: _set_loose_checks(Qt.CheckState.Checked))
                clear_all_button.clicked.connect(lambda: _set_loose_checks(Qt.CheckState.Unchecked))

                buttons = QDialogButtonBox(
                    QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
                )
                buttons.accepted.connect(dialog.accept)
                buttons.rejected.connect(dialog.reject)
                layout.addWidget(buttons)

                if dialog.exec() == int(QDialog.DialogCode.Accepted):
                    return [
                        location_list.item(i).text()
                        for i in range(location_list.count())
                        if location_list.item(i).checkState() == Qt.CheckState.Checked
                    ]
                return None

            selected_loose = _choose_install_sources(list(loose_mapping))
            if selected_loose:
                chosen_nodes = [loose_mapping[label] for label in selected_loose if label in loose_mapping]
                final_moves = {}
                for node in chosen_nodes:
                    for file_node, destination in _iter_valid_loose_moves(node):
                        final_moves[destination.lower()] = (file_node, destination)

                output = filetree.createOrphanTree()
                for file_node, destination in final_moves.values():
                    output.copy(file_node, destination)
                return output

            return None

        if len(valid_dirs) == 1 and valid_dirs[0].name().casefold() in KPM_CONFIG_DIRS:
            output = filetree.createOrphanTree()
            output.copy(valid_dirs[0], valid_dirs[0].name())
            return output

        root_dirs = [entry for entry in list(filetree) if is_directory(entry)]
        if len(root_dirs) == 1:
            keep = root_dirs[0]

            if not self._find_dirs_named(filetree, "override"):
                filetree.addDirectory("override")


            def _move_files_only(node: mobase.IFileTree):
                for child in list(node):
                    if is_directory(child):
                        _move_files_only(child)
                    else:
                        if _is_root_game_file(child.name()):
                            existing = self._find_entry_by_relpath(filetree, child.name())
                            if existing is not None and existing is not child:
                                existing.detach()
                            filetree.move(child, child.name())
                        else:
                            destination = f"override/{child.name()}"
                            existing = self._find_entry_by_relpath(filetree, destination)
                            if existing is not None and existing is not child:
                                existing.detach()
                            filetree.move(child, destination)

            _move_files_only(keep)
            self._cleanup_root(filetree)
            return filetree

        if loose_valid:
            if not self._find_dirs_named(filetree, "override"):
                filetree.addDirectory("override")

            for file_node in loose_valid:
                if _is_root_game_file(file_node.name()):
                    continue
                destination = f"override/{file_node.name()}"
                existing = self._find_entry_by_relpath(filetree, destination)
                if existing is not None and existing is not file_node:
                    existing.detach()
                filetree.move(file_node, destination)

            self._cleanup_root(filetree)
            return filetree

        return filetree
