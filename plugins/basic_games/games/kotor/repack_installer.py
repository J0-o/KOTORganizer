"""MO2 archive installer for KotOR TSLPatcher repacks."""
import logging
import re
import shutil
import tempfile
from pathlib import Path, PureWindowsPath

import mobase
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QMessageBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from mod_data_checker import KotorModDataCheckerBase, archive_files, copy_loose_files
from patcher_entries import is_output_marker
from repack_dialog import option_dialog
from rtf_reader import rtf_to_text
from repacker import add_only_conflicts, package_names, recipe_metadata, recipe_options, split_recipe


def archive_readmes(tree):
    def rank(path):
        name = path.name.casefold()
        return (name == "info.rtf", name != "readme.rtf",
                path.suffix.casefold() not in {".rtf", ".txt", ".md"}, name)

    by_folder = {}
    for name, entry in archive_files(tree):
        path = PureWindowsPath(name)
        if "__macosx" in name.casefold().split("/") or path.name.startswith("._"):
            continue
        filename = re.sub(r"[\s_-]+", "", path.name.casefold())
        info = filename == "info.rtf" and "tslpatchdata" in name.casefold().split("/")[:-1]
        if not info and "readme" not in filename:
            continue
        previous = by_folder.get(path.parent)
        if previous is None or rank(path) < rank(previous[0]):
            by_folder[path.parent] = (path, entry)
    return by_folder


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


class KotorRepackInstaller(mobase.IPluginInstallerSimple):
    def init(self, organizer):
        self.organizer = organizer
        return True

    def name(self):
        return "KOTORganizer Repacker"

    def author(self):
        return "KOTORganizer"

    def description(self):
        return "Repack KotOR loose files and TSLPatcher archives for MO2."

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
        loose_only = not checker._find_dirs_named(tree, "tslpatchdata")
        if loose_only and any(entry.name().lower().endswith(".patchdata") or is_output_marker(entry.name())
               or entry.name().lower() == "fomod" for entry in tree):
            return False
        if loose_only and checker.has_restricted_data(tree):
            return False
        try:
            patches, loose = checker.source_groups(tree, loose_only=loose_only)
        except ValueError:
            return False
        return bool(patches or loose)

    def extract(self, entries):
        if not entries:
            return {}
        paths = self._manager().extractFiles(list(entries.values()))
        if len(paths) != len(entries):
            raise ValueError("Archive extraction was canceled or incomplete.")
        return dict(zip(entries, map(Path, paths)))

    def install(self, name, tree, version, nexus_id):
        checker = KotorModDataCheckerBase()
        try:
            patches, loose = checker.source_groups(tree, loose_only=not checker._find_dirs_named(tree, "tslpatchdata"))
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
            named_readmes = [item for item in entries.values() if item[0].name.casefold() != "info.rtf"]
            readmes = {}

            def readme_for(folder):
                directory = PureWindowsPath(folder)
                nearby = [entries[p] for p in (directory, *directory.parents) if p in entries]
                match = next((item for item in nearby if item[0].name.casefold() != "info.rtf"),
                             nearby[0] if nearby else None)
                if match is None and len(named_readmes) == 1:
                    match = named_readmes[0]
                if match is None and len(entries) == 1:
                    match = next(iter(entries.values()))
                if match is None:
                    return ""
                key, entry = match
                if key not in readmes:
                    extracted = self.extract({key: entry})[key]
                    if key.suffix.casefold() in {".pdf", ".doc", ".docx", ".odt"}:
                        readmes[key] = (key.name, extracted)
                        return readmes[key]
                    data = extracted.read_bytes()
                    try:
                        text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
                    except UnicodeDecodeError:
                        text = data.decode("cp1252", errors="replace")
                    readmes[key] = rtf_to_text(text) if text.lstrip().startswith("{\\rtf") else text
                return readmes[key]

            selected = option_dialog(self._parentWidget(), choices, option_inis, loose, readme_for,
                                     self._manager().extractFile)
            if not selected:
                return mobase.InstallResult.CANCELED

            output = tree.createOrphanTree()
            part, loose_choices = selected
            copy_loose_files(output, loose, loose_choices)
            if part is None:
                return output
            label, folder, option = part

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
                        if not assets and not package.exists() and not loose_choices:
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
                elif not assets and not loose_choices:
                    raise ValueError(f"{label} contains no files or patch operations.")
            return output
        except Exception as error:
            logging.getLogger("mobase").exception("KOTOR archive repack failed")
            QMessageBox.warning(self._parentWidget(), "Cannot repack archive", str(error))
            return mobase.InstallResult.FAILED
