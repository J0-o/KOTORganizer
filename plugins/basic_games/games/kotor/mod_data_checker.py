import os

import mobase
from basic_games.basic_features import BasicModDataChecker, GlobPatterns
from basic_games.basic_features.utils import is_directory
from patcher_entries import is_output_marker
from vogga_packer.repacker import relative_name

KPM_CONFIG_DIRS = {"mod options", "commands"}


def archive_files(tree, prefix=""):
    for entry in tree:
        key = relative_name(prefix, entry.name())
        if entry.isFile():
            yield key, entry
        else:
            yield from archive_files(entry, key)


def copy_loose_files(output, loose, selected):
    winners = {}
    for folder in selected:
        for destination, entry in loose[folder].items():
            winners[destination.casefold()] = (destination, entry)
    for destination, entry in winners.values():
        output.copy(entry, relative_name(destination))


def _is_root_game_file(name):
    return name.lower() == "dialog.tlk" or name.lower().endswith(".kpatch")



class KotorModDataCheckerBase(BasicModDataChecker):
    _valid_map = {
        "override": (
            ".2da", ".are", ".bik", ".dlg", ".dds", ".fac", ".git", ".gui",
            ".ifo", ".jrl", ".lip", ".lyt", ".mdl", ".mdx", ".mp3",
            ".ncs", ".nss", ".ssf", ".tga", ".tpc", ".ttf", ".txi", ".utc",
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


    def has_restricted_data(self, tree):
        return any(directory.name().lower() in self._restricted_dirs for directory in self._iter_dirs(tree))

    def dataLooksValid(self, filetree: mobase.IFileTree) -> mobase.ModDataChecker.CheckReturn:
        root_files = {entry.name().lower() for entry in filetree if entry.isFile()}
        if any(name.endswith((".patchdata", ".kpatch", ".kpatch.mohidden")) or is_output_marker(name) for name in root_files):
            return mobase.ModDataChecker.VALID
        if self._find_dirs_named(filetree, "tslpatchdata"):
            return mobase.ModDataChecker.INVALID

        if self.has_restricted_data(filetree):
            return mobase.ModDataChecker.INVALID

        directories = [entry.name().lower() for entry in filetree if is_directory(entry)]
        if any(name in self._valid_map for name in directories):
            if root_files <= {"dialog.tlk", "meta.ini"} and all(name in self._valid_map for name in directories):
                return mobase.ModDataChecker.VALID
            return mobase.ModDataChecker.FIXABLE
        if not directories and "dialog.tlk" in root_files and root_files <= {"dialog.tlk", "meta.ini"}:
            return mobase.ModDataChecker.VALID

        try:
            _, loose = self.source_groups(filetree, loose_only=True)
        except ValueError:
            return mobase.ModDataChecker.INVALID
        return mobase.ModDataChecker.FIXABLE if loose else mobase.ModDataChecker.INVALID


    def source_groups(self, tree, *, loose_only):
        # KPM 0.8.2 ships these configurations directly beside the patch's GUI assets.
        config_destinations = {
            "modoptions additional files": "mod options",
            "expandedvanillaoptions additional files": "mod options",
            "snake additional files": "commands",
        }
        patches = {}
        loose = {}
        for name, entry in archive_files(tree):
            parts = name.split("/")
            folders = [s.casefold() for s in parts[:-1]]
            if "__macosx" in folders or parts[-1].startswith("._"):
                continue
            options = next((i for i, folder in enumerate(folders) if folder in KPM_CONFIG_DIRS), None)
            if options is not None and "tslpatchdata" not in folders[:options]:
                if not any(self._is_ignored_source_dir_name(s) for s in folders[:options]):
                    group = "/".join(parts[:options + 1])
                    loose.setdefault(group, {})["/".join(parts[options:])] = entry
            elif "tslpatchdata" in folders:
                end = folders.index("tslpatchdata") + 1
                patches.setdefault("/".join(parts[:end]), {})["/".join(parts[end:])] = entry
            elif (folders and folders[-1] in config_destinations and parts[-1].casefold().endswith(".toml")
                  and not any(self._is_ignored_source_dir_name(s) for s in folders)):
                group = "/".join(parts[:-1])
                destination = f"{config_destinations[folders[-1]]}/{parts[-1]}"
                loose.setdefault(group, {})[destination] = entry
            elif not any(self._is_ignored_source_dir_name(s) for s in folders) and self._is_valid_mod_file(entry):
                game = next((i for i, part in enumerate(folders) if part in self._valid_map), None)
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
                if loose_only:
                    group = "/".join(parts[:-1])
                    if parts[-1].casefold() == "dialog.tlk":
                        dest = "dialog.tlk"
                if parts[-1].casefold().endswith(".kpatch"):
                    group = name
                    dest = parts[-1]
                loose.setdefault(group or "(root)", {})[dest] = entry
        return patches, loose

    def fix(self, filetree: mobase.IFileTree) -> mobase.IFileTree | None:
        if self._find_dirs_named(filetree, "tslpatchdata") or self.has_restricted_data(filetree):
            return None
        try:
            _, loose = self.source_groups(filetree, loose_only=True)
        except ValueError:
            return None
        game_dirs = {entry.name() for entry in filetree
                     if is_directory(entry) and entry.name().casefold() in self._valid_map}
        if game_dirs and loose.keys() <= game_dirs:
            self._cleanup_root(filetree)
            return filetree
        if not loose:
            return None

        selected = list(loose)
        if len(selected) > 1:
            from vogga_packer.dialog import option_dialog

            choices = [(label, label, None) for label in selected]
            result = option_dialog(None, choices, {}, loose, None, None)
            if result is None:
                return None
            _, selected = result

        output = filetree.createOrphanTree()
        copy_loose_files(output, loose, selected)
        for entry in filetree:
            if entry.isFile() and entry.name().casefold() == "meta.ini":
                output.copy(entry, entry.name())
        return output
