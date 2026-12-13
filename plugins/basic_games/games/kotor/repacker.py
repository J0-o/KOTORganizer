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


def recipe_options(files: dict[str, Path]) -> list[Option]:
    names = {name.casefold(): name for name in files}
    if "namespaces.ini" not in names:
        return [Option("Default", names.get("changes.ini", "changes.ini"), ".", available="changes.ini" in names)]
    sections, _, _, _ = read_ini(files[names["namespaces.ini"]])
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
                             folder, settings.get("description", ""), ini.casefold() in names,
                             relative_name(settings.get("infoname") or "info.rtf")))
    if not result:
        raise ValueError("namespaces.ini contains no selectable recipes")
    return result
