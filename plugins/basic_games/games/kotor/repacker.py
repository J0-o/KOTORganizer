"""Split one selected TSLPatcher recipe into loose files and an optional patch ZIP."""
import configparser
import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path, PureWindowsPath
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile


def relative_name(*parts: str) -> str:
    for part in parts:
        p = PureWindowsPath(part)
        if p.anchor or any(
            component == ".." or component.endswith((" ", ".")) or
            re.search(r'[<>:"|?*\x00-\x1f]', component) or
            component.split(".")[0].rstrip().upper() in _DEVICE_NAMES
            for component in p.parts
        ):
            raise ValueError(f"Invalid relative archive path: {part}")
    return PureWindowsPath(*parts).as_posix()


_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    prefix + suffix for prefix in ("COM", "LPT") for suffix in "123456789¹²³"
}


def read_ini(path: Path):
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
        encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    except UnicodeDecodeError:
        encoding = "cp1252"
        text = data.decode(encoding, errors="surrogateescape")
    sections, indexes, lines = parse_recipe_text(text)
    return sections, indexes, lines, encoding


def parse_recipe_text(text):
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",),
                                       comment_prefixes=(";", "#", "//"), strict=False)
    parser.optionxform = str
    lines = text.splitlines(keepends=True)
    section = None
    indexes = {}
    cleaned = []
    for i, raw in enumerate(lines):
        line = raw.partition("//")[0].partition(";")[0].strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
        elif section and "=" in line and not line.startswith("#"):
            key = line.split("=", 1)[0].strip().casefold()
            indexes.setdefault((section, key), []).append(i)
        if section is not None:
            cleaned.append(line)
    parser.read_string("\n".join(cleaned))
    sections = {s.casefold(): {k.casefold(): v.strip() for k, v in parser[s].items()} for s in parser}
    return sections, indexes, lines


@dataclass
class Option:
    label: str
    ini: str
    folder: str
    description: str = ""
    available: bool = True
    info: str = "info.rtf"


MANIFEST = "kotorganizer-package.json"


@dataclass
class RecipeMetadata:
    recipe_id: str
    title: str
    choice: str
    short_choice: str


def recipe_metadata(files, option, mod_name, recipe_folder):
    title = read_ini(files[option.ini])[0].get("settings", {}).get("windowcaption") or mod_name or "Mod"
    choice = option.label if option.label != "Default" else ""
    short = choice
    if choice and option.folder != ".":
        short = re.sub(r"^\d+\s*[-._ ]+\s*", "", PureWindowsPath(option.folder).name) or choice
    elif not choice and PureWindowsPath(recipe_folder).parent.name:
        short = PureWindowsPath(recipe_folder).parent.name
    identity = "\0".join((title, recipe_folder, option.ini, option.label)).casefold()
    return RecipeMetadata(hashlib.sha256(identity.encode("utf-8")).hexdigest(), title, choice, short)


def _short_stem(text, limit):
    words = re.findall(r"[^\W_]+", text)
    compact = "".join(words).lower()
    if len(compact) > limit:
        meaningful = [w for w in words if not re.fullmatch(r"(?:k1|k2|v?\d+)", w, re.I)]
        compact = "".join(w if w.isupper() and len(w) <= 4 else w[0] for w in meaningful).lower() if len(meaningful) > 1 else compact
    stem = compact[:limit] or "mod"
    return "_" + stem if stem.upper() in _DEVICE_NAMES else stem


def package_names(metadata):
    names = {}
    for info in metadata:
        stem = _short_stem(info.title, 20)
        if info.short_choice:
            choice = re.sub(r"\s+(?:patch|installation)$", "", info.short_choice, flags=re.I)
            stem += "-" + _short_stem(choice, 14)
        names.setdefault(stem, []).append(info)
    return {info.recipe_id: stem + ("-" + info.recipe_id[:8] if len(group) > 1 else "") + ".patchdata"
            for stem, group in names.items() for info in group}


def read_package_metadata(path):
    try:
        with ZipFile(path) as archive:
            member = archive.getinfo(MANIFEST)
            if member.file_size > 65536:
                return None
            info = RecipeMetadata(**json.loads(archive.read(member)))
            if (all(isinstance(v, str) for v in vars(info).values())
                    and re.fullmatch(r"[0-9a-f]{64}", info.recipe_id)):
                return info
    except (KeyError, ValueError, TypeError, OSError, RuntimeError, BadZipFile):
        pass
    return None


def authored_text(indexes, lines, section, key):
    rows = indexes.get((section.casefold(), key), ())
    return lines[rows[-1]].partition("=")[2].strip() if rows else ""


def recipe_options(files: dict[str, Path]) -> list[Option]:
    names = {name.casefold(): name for name in files}
    if "namespaces.ini" not in names:
        return [Option("Default", names.get("changes.ini", "changes.ini"), ".", available="changes.ini" in names)]
    sections, indexes, lines, _ = read_ini(files[names["namespaces.ini"]])
    result = []
    for key, section in sections["namespaces"].items():
        if not key.startswith("namespace"):
            continue
        settings = sections[section.casefold()]
        folder = relative_name(settings.get("datapath") or ".")
        filename = settings.get("ininame") or "changes.ini"
        ini = relative_name(folder, filename)
        if ini.casefold() not in names and filename.casefold() in names:
            ini = relative_name(filename)
        result.append(Option(settings.get("name") or section, names.get(ini.casefold(), ini),
                             folder, authored_text(indexes, lines, section, "description"), ini.casefold() in names,
                             relative_name(settings.get("infoname") or "info.rtf")))
    if not result:
        raise ValueError("namespaces.ini contains no selectable recipes")
    return result


@dataclass
class LooseFile:
    destination: str
    source: Path
    replace: bool


def add_only_conflicts(assets, mod_folders):
    by_folder = {}
    for asset in assets:
        if not asset.replace:
            path = Path(asset.destination)
            by_folder.setdefault(path.parent, {})[path.name.casefold()] = asset.destination
    conflicts = {}
    for label, folder in mod_folders:
        for parent, names in by_folder.items():
            try:
                with os.scandir(folder / parent) as entries:
                    for entry in entries:
                        destination = names.get(entry.name.casefold())
                        if destination and entry.is_file():
                            conflicts.setdefault(destination, []).append(label)
            except (FileNotFoundError, NotADirectoryError):
                continue
    return conflicts


def split_recipe(files: dict[str, Path], option: Option, package: Path, metadata=None) -> list[LooseFile]:
    """files maps archive-relative names under tslpatchdata to extracted source paths."""
    sections, indexes, lines, encoding = read_ini(files[option.ini])
    prefix = "" if option.folder == "." else option.folder.rstrip("/") + "/"
    sources = {name[len(prefix):].casefold(): (name[len(prefix):], path)
               for name, path in files.items() if name.casefold().startswith(prefix.casefold())}
    removed = set()
    loose = {}
    copy_sections = set()
    for section, destination in sections.get("installlist", {}).items():
        entries = sections[section]
        remaining = False
        for key, filename in entries.items():
            if key == "!sourcefolder":
                continue
            # Some recipes use install_folderN as an add-only file key (Ixgil the Bith).
            if not re.fullmatch(r"(file|replace|install_folder)\d+", key):
                raise ValueError(f"Unrecognized install entry [{section}] {key}")
            options = sections.get(filename.casefold(), {})
            target = relative_name(options.get("!destination", destination))
            if PureWindowsPath(target).suffix.lower() in {".mod", ".rim", ".erf", ".sav"}:
                remaining = True
                continue
            source = relative_name(options.get("!sourcefolder", entries.get("!sourcefolder", ".")),
                                   options.get("!sourcefile", filename))
            output = relative_name(target, options.get("!filename", options.get("!saveas", filename)))
            if output == "." or output.casefold() == "meta.ini" or output.lower().endswith(".patchdata"):
                raise ValueError(f"Invalid loose-file destination: {output}")
            if source.casefold() not in sources:
                raise ValueError(f"Missing loose file {source} in {option.label}")
            if output.casefold() in loose:
                raise ValueError(f"Multiple instructions write {output} in {option.label}")
            replace = options.get("!replacefile", "1" if key.startswith("replace") else "0") == "1"
            loose[output.casefold()] = LooseFile(output, sources[source.casefold()][1], replace)
            copy_sections.add(filename.casefold())
            rows = indexes[section, key]
            if len(rows) != 1:
                raise ValueError(f"Duplicate loose-file instruction [{section}] {key}")
            removed.update(rows)
        if not remaining:
            removed.update(indexes["installlist", section])

    residual = any(i not in removed for (section, key), rows in indexes.items()
                   if section.endswith("list") and not key.startswith("!") for i in rows)
    if residual:
        recipe = "".join(line for i, line in enumerate(lines) if i not in removed)
        # Per-file copy settings can mention the old source name. Only keep it
        # as an input when another instruction can still use that section.
        remaining_values = {}
        for (section, key), rows in indexes.items():
            # A patch destination names the installed target, not a packaged input.
            if key != "!destination" and any(i not in removed for i in rows):
                remaining_values.setdefault(section, []).append(sections[section][key].casefold())
        values = {value for section, entries in remaining_values.items()
                  if section not in copy_sections for value in entries}
        references = "\n".join(value for section, entries in remaining_values.items()
                               if section not in copy_sections or section in values for value in entries)
        unknown_lists = any(section.endswith("list") and section not in
                            {"installlist", "tlklist", "gfflist", "2dalist", "ssflist", "hacklist", "compilelist"}
                            for section in sections)
        info_path = next((p for name, p in files.items()
                          if name.casefold() == relative_name(option.folder, option.info).casefold()), None)
        with ZipFile(package, "w", ZIP_DEFLATED) as archive:
            if metadata:
                archive.writestr(MANIFEST, json.dumps(asdict(metadata), indent=2))
            archive.writestr("changes.ini", recipe.encode(encoding, errors="surrogateescape"))
            if info_path:
                archive.write(info_path, "info.rtf")
            for key, (name, path) in sources.items():
                if key in {MANIFEST, "namespaces.ini", "changes.ini", "info.rtf"} or path == files[option.ini]:
                    continue
                compiler_input = sections.get("compilelist") and key.endswith((".nss", ".exe", ".dll"))
                talk_table = sections.get("tlklist") and key.endswith(".tlk")
                if unknown_lists or compiler_input or talk_table or Path(key).name in references:
                    archive.write(path, relative_name(name))
    return list(loose.values())


# The Patcher tab and its details dialog expect a directory. Materialize each
# installed package once per revision for this MO2 process.
_cache = None
_expanded = {}


def expand_package(package: Path) -> Path:
    global _cache
    stamp = package.stat()
    revision = (stamp.st_mtime_ns, stamp.st_size)
    previous = _expanded.get(package)
    if previous and previous[0] == revision:
        return previous[1]
    if _cache is None:
        _cache = tempfile.TemporaryDirectory(prefix="kotorganizer-patchdata-")
    root = Path(tempfile.mkdtemp(dir=_cache.name))
    try:
        with ZipFile(package) as archive:
            for member in archive.infolist():
                if member.is_dir() or member.filename == MANIFEST:
                    continue
                dest = root / relative_name(member.filename)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, dest.open("xb") as output:
                    shutil.copyfileobj(source, output)
        if not (root / "changes.ini").is_file():
            raise ValueError(f"Missing changes.ini in {package.name}")
    except Exception:
        shutil.rmtree(root)
        raise
    _expanded[package] = (revision, root)
    if previous:
        shutil.rmtree(previous[1], ignore_errors=True)
    return root
