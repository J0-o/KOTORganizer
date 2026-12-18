import configparser
from dataclasses import dataclass
from pathlib import Path



@dataclass(frozen=True)
class ParsedIniData:
    description: str
    files: tuple[str, ...]
    install_paths: tuple[str, ...]
    required: tuple[str, ...]
    destinations: tuple[str, ...]


_SECTION_TYPES = {
    "installlist": "install",
    "compilelist": "compile",
    "tlklist": "tlk",
    "2dalist": "2da",
    "gfflist": "gff",
    "ssflist": "ssf",
}

_GFF_SUFFIXES = {
    ".are", ".dlg", ".git", ".ifo", ".jrl", ".pth", ".utc", ".utd", ".ute", ".uti", ".utm",
    ".utp", ".uts", ".utt", ".utw", ".fac", ".gui", ".res",
}

def _strip_ini_comment(line: str) -> str:
    for marker in ("//", ";"):
        idx = line.find(marker)
        if idx != -1:
            return line[:idx].strip()
    return line.strip()



def _normalize_entry(value: str) -> str:
    value = value.strip().strip('"').strip("'")
    return value.replace("/", "\\").lower()



def _looks_like_file(value: str) -> bool:
    if not value:
        return False
    if value.isdigit():
        return False
    path = Path(value)
    if path.suffix:
        return True
    filename = path.name.lower()
    return "\\" in value or "/" in value or filename == "dialog.tlk"



def _looks_like_install_path(value: str) -> bool:
    if not value or value.isdigit():
        return False
    return not _looks_like_file(value)



def _iter_clean_lines(ini_path: Path) -> list[str]:
    return [
        trimmed
        for raw_line in ini_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        if (trimmed := _strip_ini_comment(raw_line))
    ]



def _parse_config(ini_path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    clean_lines = _iter_clean_lines(ini_path)
    start_index = 0
    for idx, line in enumerate(clean_lines):
        if line.startswith("[") and line.endswith("]"):
            start_index = idx
            break
    parser.read_string("\n".join(clean_lines[start_index:]), source=str(ini_path))
    return parser



def _find_section(parser: configparser.ConfigParser, *names: str) -> str | None:
    lower_map = {section.lower(): section for section in parser.sections()}
    for name in names:
        if not name:
            continue
        hit = lower_map.get(name.lower())
        if hit:
            return hit
    return None



def _target_from_list_value(key: str, value: str, expected_suffixes: set[str] | None = None) -> str:
    key_norm = _normalize_entry(key)
    value_norm = _normalize_entry(value)
    for candidate in (value_norm, key_norm):
        if not candidate:
            continue
        if expected_suffixes is None:
            if _looks_like_file(candidate):
                return candidate
        elif Path(candidate).suffix.lower() in expected_suffixes:
            return candidate
    return value_norm or key_norm



def _join_location_target(location: str, target: str) -> str:
    location = _normalize_entry(location)
    target = _normalize_entry(target)
    if not location:
        return target
    if not target:
        return location
    return f"{location}::{target}"



def _parse_install_folder_and_destination(parser: configparser.ConfigParser) -> tuple[tuple[str, ...], tuple[str, ...]]:
    install_paths: list[str] = []
    destinations: list[str] = []
    for section_name in parser.sections():
        for key, value in parser.items(section_name):
            lower_key = key.lower()
            normalized = _normalize_entry(value)
            if not normalized:
                continue
            if lower_key.startswith("install_folder") and _looks_like_install_path(value.strip()):
                install_paths.append(value.strip())
            elif lower_key == "!destination" and _looks_like_install_path(normalized):
                destinations.append(normalized)
    return tuple(dict.fromkeys(install_paths).keys()), tuple(dict.fromkeys(destinations).keys())



def _parse_required(parser: configparser.ConfigParser) -> tuple[str, ...]:
    required: list[str] = []
    for section_name in parser.sections():
        for key, value in parser.items(section_name):
            if key.lower() == "required":
                normalized = _normalize_entry(value)
                if _looks_like_file(normalized):
                    required.append(normalized)
    return tuple(dict.fromkeys(required).keys())



def _install_files(parser, key, value):
    section = _find_section(parser, key)
    if not section:
        target = _target_from_list_value(key, value)
        if _looks_like_file(target):
            yield target
        return
    for inner_key, filename in parser.items(section):
        if not filename.strip() or not inner_key.lower().startswith(("replace", "file", "install_folder")):
            continue
        target = _target_from_list_value(inner_key, filename)
        if _looks_like_file(target):
            file_section = _find_section(parser, filename)
            options = {k.lower(): v for k, v in parser.items(file_section)} if file_section else {}
            yield _join_location_target(options.get("!destination", value),
                                        options.get("!filename", options.get("!saveas", target)))


def _list_files(parser):
    suffixes = {"2da": {".2da"}, "ssf": {".ssf"}, "gff": _GFF_SUFFIXES}
    for section in parser.sections():
        kind = _SECTION_TYPES.get(section.lower())
        if kind is None:
            continue
        for key, value in parser.items(section):
            if not value.strip():
                continue
            if kind == "install":
                yield from _install_files(parser, key, value)
            elif kind == "tlk":
                yield "dialog.tlk"
            elif kind == "compile":
                target = Path(_target_from_list_value(key, value))
                if target.suffix.lower() in ("", ".nss"):
                    target = target.with_suffix(".ncs")
                yield _normalize_entry(str(target))
            else:
                yield _target_from_list_value(key, value, suffixes[kind])


def parse_tslpatcher_ini(ini_path: Path) -> ParsedIniData:
    parser = _parse_config(ini_path)
    description = parser.get("Settings", "WindowCaption", fallback="").strip()
    install_paths, destinations = _parse_install_folder_and_destination(parser)
    required = _parse_required(parser)
    files = tuple(dict.fromkeys(_list_files(parser)))

    return ParsedIniData(
        description=description,
        files=files,
        install_paths=install_paths,
        required=required,
        destinations=destinations,
    )
