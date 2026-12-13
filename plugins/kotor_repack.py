"""MO2 archive installer for KotOR TSLPatcher repacks."""
import logging
import shutil
import sys
import tempfile
from pathlib import Path, PureWindowsPath

import mobase
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QLabel,
                             QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QTreeWidget,
                             QSplitter, QTreeWidgetItem, QVBoxLayout, QWidget)

_shared = Path(__file__).resolve().parent / "basic_games" / "games" / "kotor"
if str(_shared) not in sys.path:
    sys.path.insert(0, str(_shared))
from moddatachecker import KotorModDataCheckerBase
from patch_targets import recipe_targets
from rtf_reader import rtf_to_text
from repacker import add_only_conflicts, authored_text, package_names, read_ini, recipe_metadata, recipe_options, relative_name, split_recipe


def archive_files(tree, prefix=""):
    for entry in tree:
        key = relative_name(prefix, entry.name())
        if entry.isFile():
            yield key, entry
        else:
            yield from archive_files(entry, key)


def archive_readmes(tree):
    by_folder = {}
    for name, entry in archive_files(tree):
        path = PureWindowsPath(name)
        if "__macosx" in name.casefold().split("/"):
            continue
        filename = "".join(path.name.casefold().split())
        if filename not in {"readme.rtf", "readment.rtf", "readmertf"}:
            continue
        previous = by_folder.get(path.parent)
        if previous is None or path.name.casefold() == "readme.rtf":
            by_folder[path.parent] = (path, entry)
    return by_folder


def choice_details(folder, option, inis, loose):
    if option is None:
        return "\n".join(["Loose files", *sorted(loose[folder], key=str.casefold)])
    lines = []
    if option.description:
        lines.extend(["Option description", option.description, ""])
    recipe_path = f"TSLPatcher recipe: {folder}/{option.ini}"
    if not option.available:
        return "\n".join([*lines, recipe_path, "This recipe is missing from the archive."])
    sections, indexes, source_lines, _ = read_ini(inis[folder][option.ini])
    message = authored_text(indexes, source_lines, "settings", "confirmmessage")
    if message and message.casefold() != "n/a":
        lines.extend(["Install message", message, ""])
    lines.append(recipe_path)
    loose_files, edits = [], []
    for parts, action, _ in recipe_targets(sections, indexes, source_lines):
        target = "/".join(parts)
        is_copy = action in {"Replace or add", "Add if missing"}
        in_module = PureWindowsPath(*parts[:-1]).suffix.lower() in {".mod", ".rim", ".erf", ".sav"}
        group = loose_files if is_copy and not in_module else edits
        group.append(f"{target}  ({action})")
    for title, rows in [("Loose files", loose_files), (".patchdata instructions", edits)]:
        if rows:
            lines.extend(["", title, *rows])
    return "\n".join(lines).strip()


def option_dialog(parent, choices, inis, loose, readme_for):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Repack for MO2")
    layout = QVBoxLayout(dialog)
    message = QLabel("This archive uses TSLPatcher. Repacking installs loose files as ordinary MO2 files "
                     "so mod priority controls conflicts. Edits that need the patcher are saved in a "
                     ".patchdata package for the Patch Data tab.\n\n"
                     "Select one part to install. Install the archive again to choose another part.")
    message.setWordWrap(True)
    layout.addWidget(message)
    panes = QSplitter(Qt.Orientation.Horizontal)
    layout.addWidget(panes, 1)
    readme = QPlainTextEdit()
    readme.setReadOnly(True)
    readme.setPlaceholderText("No RTF readme found for this selection.")
    panes.addWidget(readme)
    right = QWidget()
    right_layout = QVBoxLayout(right)
    right_layout.setContentsMargins(0, 0, 0, 0)
    panes.addWidget(right)
    listing = QListWidget()
    listing.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    right_layout.addWidget(listing)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setPlaceholderText("Select a part to preview its contents.")
    right_layout.addWidget(details, 2)
    panes.setSizes([520, 480])
    dialog.resize(1040, 620)
    for label, _, option in choices:
        item = QListWidgetItem(label, listing)
        if option:
            item.setToolTip(option.description)
            if not option.available:
                item.setText(f"{label} (missing {option.ini})")
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    ok = buttons.button(QDialogButtonBox.StandardButton.Ok)

    def update_selection():
        selected = listing.selectedItems()
        ok.setEnabled(bool(selected))
        folder, option = choices[listing.row(selected[0])][1:] if selected else ("", None)
        try:
            readme.setPlainText(readme_for(relative_name(folder, option.folder) if option else folder))
        except (ValueError, OSError) as error:
            readme.setPlainText(f"Readme unavailable: {error}")
        if not selected:
            details.clear()
            return
        try:
            details.setPlainText(choice_details(folder, option, inis, loose))
        except (KeyError, ValueError, OSError) as error:
            details.setPlainText(f"Preview unavailable: {error}")

    listing.itemSelectionChanged.connect(update_selection)
    if len(choices) == 1 and listing.item(0).flags() & Qt.ItemFlag.ItemIsEnabled:
        listing.setCurrentRow(0)
    update_selection()
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() and listing.selectedItems():
        return choices[listing.row(listing.selectedItems()[0])]
    return None


def choose_add_only_files(parent, conflicts):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Existing add-only files")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Check the files you want to include in this mod."))
    listing = QTreeWidget()
    listing.setRootIsDecorated(False)
    listing.setHeaderLabels(["File to include", "Already supplied by"])
    for destination, providers in sorted(conflicts.items(), key=lambda pair: pair[0].casefold()):
        item = QTreeWidgetItem(listing, [destination, "\n".join(providers)])
        item.setCheckState(0, Qt.CheckState.Unchecked)
    listing.resizeColumnToContents(0)
    layout.addWidget(listing)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.resize(850, 430)
    if not dialog.exec():
        return None
    rows = (listing.topLevelItem(i) for i in range(listing.topLevelItemCount()))
    return {row.text(0) for row in rows if row.checkState(0) == Qt.CheckState.Checked}


def source_groups(tree, checker):
    patches = {}
    loose = {}
    for name, entry in archive_files(tree):
        parts = name.split("/")
        folders = [s.casefold() for s in parts[:-1]]
        if "tslpatchdata" in folders:
            end = folders.index("tslpatchdata") + 1
            patches.setdefault("/".join(parts[:end]), {})["/".join(parts[end:])] = entry
        elif not any(checker._is_ignored_source_dir_name(s) for s in folders) and checker._is_valid_mod_file(entry):
            game = next((i for i, part in enumerate(folders) if part in checker._valid_map), None)
            if game is None:
                group = "/".join(parts[:-1])
                dest = parts[-1] if parts[-1].lower() == "dialog.tlk" else "Override/" + parts[-1]
            elif folders[game] == "override" and game + 1 < len(folders):
                # The existing loose-file installer offers nested Override variants
                # separately and puts their selected files directly in Override.
                group = "/".join(parts[:-1])
                dest = "Override/" + parts[-1]
            else:
                group = "/".join(parts[:game]) or parts[game]
                dest = "/".join(parts[game:])
            loose.setdefault(group or "(root)", {})[dest] = entry
    return patches, loose


class KotorRepackInstaller(mobase.IPluginInstallerSimple):
    def init(self, organizer):
        self.organizer = organizer
        return True

    def name(self):
        return "KOTORganizer Repacker"

    def author(self):
        return "KOTORganizer"

    def description(self):
        return "Repack a selected TSLPatcher archive option for MO2."

    def version(self):
        return mobase.VersionInfo(1, 0, 0)

    def settings(self):
        return []

    def priority(self):
        return 110

    def isManualInstaller(self):
        return False

    def isArchiveSupported(self, tree):
        game = self.organizer.managedGame()
        if not game or game.gameShortName().lower() not in {"kotor", "kotor2"}:
            return False
        checker = KotorModDataCheckerBase()
        return bool(checker._find_dirs_named(tree, "tslpatchdata") or (
            checker.dataLooksValid(tree) == mobase.ModDataChecker.FIXABLE and len(checker.loose_sources(tree)) > 1))

    def extract(self, entries):
        if not entries:
            return {}
        paths = self._manager().extractFiles(list(entries.values()))
        if len(paths) != len(entries):
            raise ValueError("Archive extraction was canceled or incomplete.")
        return dict(zip(entries, map(Path, paths)))

    def install(self, name, tree, version, nexus_id):
        checker = KotorModDataCheckerBase()
        if not checker._find_dirs_named(tree, "tslpatchdata"):
            output = checker.fix_sources(tree, self._manager().extractFile)
            return output if output is not None else mobase.InstallResult.CANCELED
        try:
            patches, loose = source_groups(tree, KotorModDataCheckerBase())
            choices = []
            recipes = {}
            option_inis = {}
            for folder, entries in patches.items():
                inis = self.extract({k: v for k, v in entries.items() if k.lower().endswith(".ini")})
                option_inis[folder] = inis
                for option in recipe_options(inis):
                    if option.available:
                        recipes[folder, option.ini, option.label] = recipe_metadata(inis, option, str(name), folder)
                    choices.append((folder + " / " + option.label, folder, option))
            choices.extend((label, label, None) for label in loose)
            entries = archive_readmes(tree)
            readmes = {}

            def readme_for(folder):
                directory = PureWindowsPath(folder)
                match = next((entries[p] for p in (directory, *directory.parents) if p in entries), None)
                if match is None and len(entries) == 1:
                    match = next(iter(entries.values()))
                if match is None:
                    return ""
                key, entry = match
                if key not in readmes:
                    data = self.extract({key: entry})[key].read_bytes()
                    try:
                        text = data.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        text = data.decode("cp1252", errors="replace")
                    readmes[key] = rtf_to_text(text) if text.lstrip().startswith("{\\rtf") else text
                return readmes[key]

            selected = option_dialog(self._parentWidget(), choices, option_inis, loose, readme_for)
            if not selected:
                return mobase.InstallResult.CANCELED

            label, folder, option = selected
            output = tree.createOrphanTree()
            if option is None:
                for destination, entry in loose[folder].items():
                    output.copy(entry, relative_name(destination))
                return output

            files = self.extract(patches[folder])
            source_entries = {path: patches[folder][key] for key, path in files.items()}
            info = recipes[folder, option.ini, option.label]
            if len(recipes) == 1:
                info.short_choice = ""
            filename = package_names(recipes.values())[info.recipe_id]
            if any(other.recipe_id != info.recipe_id and other.short_choice.casefold() == info.short_choice.casefold()
                   for other in recipes.values()):
                info.short_choice = f"{info.short_choice or info.title} ({info.recipe_id[:8]})"
            with tempfile.TemporaryDirectory(prefix="kotorganizer-repack-") as work:
                package = Path(work) / filename
                assets = split_recipe(files, option, package, info)
                if any(not asset.replace for asset in assets):
                    mods = self.organizer.modList()
                    root = Path(self.organizer.modsPath())
                    folders = (
                        (mod if mods.state(mod) & mobase.ModState.ACTIVE else f"{mod} (disabled)", root / mod)
                        for mod in reversed(list(mods.allModsByProfilePriority()))
                        if mod.casefold() != str(name).casefold()
                    )
                    conflicts = add_only_conflicts(assets, folders)
                    if conflicts:
                        included = choose_add_only_files(self._parentWidget(), conflicts)
                        if included is None:
                            return mobase.InstallResult.CANCELED
                        assets = [a for a in assets if a.destination not in conflicts or a.destination in included]
                        if not assets and not package.exists():
                            QMessageBox.information(self._parentWidget(), "Repack for MO2",
                                                    "All files were skipped. There is nothing to install.")
                            return mobase.InstallResult.CANCELED
                for asset in assets:
                    output.copy(source_entries[asset.source], asset.destination)
                if package.exists():
                    node = output.addFile(package.name)
                    temp = self._manager().createFile(node)
                    if not temp:
                        raise OSError(f"Cannot stage {package.name}")
                    shutil.copyfile(package, temp)
                elif not assets:
                    raise ValueError(f"{label} contains no files or patch operations.")
            return output
        except Exception as error:
            logging.getLogger("mobase").exception("KOTOR archive repack failed")
            QMessageBox.warning(self._parentWidget(), "Cannot repack archive", str(error))
            return mobase.InstallResult.FAILED


def createPlugin():
    return KotorRepackInstaller()
