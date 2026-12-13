import hashlib
import json
import logging
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tslpatcher_parser import TslPatcherOperation, parse_tslpatcher_ini
from repacker import RecipeMetadata, expand_package, read_package_metadata


logger = logging.getLogger("mobase")



@dataclass
class PatchEntry:
    enabled: bool
    priority: int
    mod_name: str
    patch_name: str
    description: str
    ini_short_path: str
    destination: str
    install_paths: str
    files: str
    required: str
    operations: tuple[TslPatcherOperation, ...]
    package: Path
    metadata: RecipeMetadata | None = None


@dataclass
class Package:
    path: Path
    enabled: bool
    active_mod: bool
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


def output_name(profile, source, patch, short_choice=None):
    label = source if patch.casefold() in {"default", f"{source}.patchdata".casefold()} else f"{source} - {patch}"
    if short_choice is not None:
        label = f"{source} — {short_choice}" if short_choice else source
    label = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", label)
    return f"[PATCHED] {label} ({profile.name})"


def output_rank(order_index, profile, source, patch, info=None):
    name = output_name(profile, source, patch, info.short_choice if info else None)
    return order_index.get(name, order_index.get(source, -1))


def discover_packages(mods_root, profile_order, active_state, enabled_state, profile_path=None):
    settings = {}
    if profile_path:
        path = profile_path / "patchdata_order.json"
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
            settings = {row["package"]: row["enabled"] for row in rows
                        if isinstance(row, dict) and isinstance(row.get("package"), str)
                        and isinstance(row.get("enabled"), bool)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("Cannot read package order %s: %s", path, exc)
    result = []
    for name in profile_order:
        if name.casefold().startswith("[patched]"):
            continue
        folder = mods_root / name
        paths = sorted(path for path in folder.glob("*.patchdata") if path.is_file())
        if not paths:
            continue
        active = active_state.get(name, False)
        for path in paths:
            default = enabled_state.get((name, path.name), True) if active else True
            key = f"{name}/{path.name}"
            package = Package(path, default, active, read_package_metadata(path))
            package.enabled = settings.get(package.key, settings.get(key, default))
            result.append(package)
    return result


def save_packages(profile, packages):
    path = profile / "patchdata_order.json"
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=profile, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump([{"package": p.key, "enabled": p.enabled} for p in packages], stream, indent=2)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)



def collect_patch_entries(
    mods_root: Path,
    profile_order: list[str],
    enabled_state: dict[tuple[str, str], bool],
    active_state: dict[str, bool],
    profile_path: Path | None = None,
) -> list[PatchEntry]:
    if not mods_root.exists():
        return []

    order_index = {name: index for index, name in enumerate(profile_order)}
    packages = discover_packages(mods_root, profile_order, active_state, enabled_state, profile_path)
    entries = []
    for package in packages:
        if not package.active_mod:
            continue
        path = package.path
        source = path.parent.name
        try:
            parsed = parse_tslpatcher_ini(expand_package(path) / "changes.ini")
        except Exception as exc:
            logger.warning("Cannot read patch package %s: %s", path, exc)
            continue
        entries.append(PatchEntry(
            enabled=package.enabled,
            priority=output_rank(order_index, profile_path or Path("Default"), source, path.name, package.metadata),
            mod_name=source,
            patch_name=path.name,
            description=parsed.description,
            ini_short_path="changes.ini",
            destination="; ".join(parsed.destinations),
            install_paths="; ".join(parsed.install_paths),
            files="; ".join(parsed.files),
            required="; ".join(parsed.required),
            operations=parsed.operations,
            package=path,
            metadata=package.metadata,
        ))
    return entries
