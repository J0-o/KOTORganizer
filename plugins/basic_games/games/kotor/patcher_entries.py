from configparser import Error as IniError
from zipfile import BadZipFile

import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tslpatcher_parser import parse_tslpatcher_ini
from vogga_packer.repacker import RecipeMetadata, expand_package, read_package_metadata


logger = logging.getLogger("mobase")



@dataclass
class PatchEntry:
    priority: int
    mod_name: str
    patch_name: str
    description: str
    ini_short_path: str
    destination: str
    install_paths: str
    files: str
    required: str
    package: Path
    metadata: RecipeMetadata | None = None


@dataclass
class Package:
    path: Path
    metadata: RecipeMetadata | None = None

    @property
    def key(self) -> str:
        identifier = self.metadata.recipe_id if self.metadata else self.path.name
        return f"{self.path.parent.name}/{identifier}"

    @property
    def option_name(self):
        if not self.metadata:
            return ""
        return self.metadata.choice or self.metadata.short_choice


LEGACY_OUTPUT_MARKER = ".kotorganizer-output.json"


def is_output_marker(name):
    return name == LEGACY_OUTPUT_MARKER or bool(
        re.fullmatch(r"\.kotorganizer-output-[0-9a-f]{32}\.json\.mohidden", name)
    )


def _marker_path(output):
    key = hashlib.sha256(output.name.casefold().encode("utf-8")).hexdigest()[:32]
    return output / f".kotorganizer-output-{key}.json.mohidden"


def existing_output_marker(output):
    marker = _marker_path(output)
    return marker if marker.is_file() else output / LEGACY_OUTPUT_MARKER


def write_output_marker(output, metadata):
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(metadata, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        temp.replace(_marker_path(output))
        (output / LEGACY_OUTPUT_MARKER).unlink(missing_ok=True)
    finally:
        temp.unlink(missing_ok=True)


def output_name(source, package_name):
    # Preserve normal repacker filenames and bound the total length for older packages.
    stem, suffix = os.path.splitext(package_name)
    label = source[:24].rstrip()
    if len(source) > 24 or len(stem) > 36:
        identity = f"{source.casefold()}/{package_name.casefold()}".encode("utf-8")
        label += "~" + hashlib.sha256(identity).hexdigest()[:6]
    return f"[PATCHED] {label} - {stem[:36]}{suffix}"


def discover_packages(mods_root, profile_order, active_state, *, require_single=False):
    packages = []
    for name in profile_order:
        if not active_state.get(name) or name.casefold().startswith("[patched]"):
            continue
        paths = sorted(p for p in (mods_root / name).glob("*.patchdata") if p.is_file())
        if require_single and len(paths) > 1:
            raise ValueError(f"{name} contains multiple .patchdata files. Install each option as a separate mod.")
        for path in paths:
            packages.append(Package(path, read_package_metadata(path)))
    return packages


def collect_patch_entries(
    mods_root: Path,
    profile_order: list[str],
    active_state: dict[str, bool],
    *, require_single=False,
) -> list[PatchEntry]:
    if not mods_root.exists():
        return []

    order_index = {name: index for index, name in enumerate(profile_order)}
    packages = discover_packages(mods_root, profile_order, active_state, require_single=require_single)
    entries = []
    for package in packages:
        path = package.path
        source = path.parent.name
        try:
            parsed = parse_tslpatcher_ini(expand_package(path) / "changes.ini")
        except (OSError, ValueError, BadZipFile, IniError, RuntimeError) as exc:
            if require_single:
                raise ValueError(f"Cannot read patch package {path}: {exc}") from exc
            logger.warning("Cannot read patch package %s: %s", path, exc)
            continue
        entries.append(PatchEntry(
            priority=order_index.get(output_name(source, path.name), order_index[source]),
            mod_name=source,
            patch_name=path.name,
            description=parsed.description,
            ini_short_path="changes.ini",
            destination="; ".join(parsed.destinations),
            install_paths="; ".join(parsed.install_paths),
            files="; ".join(parsed.files),
            required="; ".join(parsed.required),
            package=path,
            metadata=package.metadata,
        ))
    return entries


def write_patch_order_entries(path: Path, entries: list[PatchEntry]) -> None:
    payload = {"patches": []}
    for entry in entries:
        payload["patches"].append({
            "enabled": True,
            "priority": entry.priority,
            "mod_name": entry.mod_name,
            "patch_name": entry.patch_name,
            "description": entry.description,
            "ini_short_path": entry.ini_short_path,
            "destination": entry.destination,
            "install_paths": entry.install_paths,
            "files": entry.files,
            "required": entry.required,
        })
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
