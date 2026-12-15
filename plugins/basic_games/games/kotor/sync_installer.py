import base64
import configparser
import json
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from archive_service import ArchiveService
from kson_io import load_kson
from kson_metadata import category_catalog, restore_metadata
from kson_patchdata import restore_package
from patcher_entries import PatchEntry, collect_patch_entries


@dataclass
class SyncInstallResult:
    mod_count: int
    warnings: list[str]
    pending_categories: dict[str, list[str]] = field(default_factory=dict)


def install_kson_build(
    kson_path: Path,
    downloads_path: Path,
    mods_path: Path,
    profile_path: Path,
    progress=None,
    cancelled=None,
    categories_path=None,
    mods_cleared=None,
) -> SyncInstallResult:
    payload = load_kson(kson_path)
    if not isinstance(payload.get("mods"), list):
        raise ValueError("Build is missing its mod list.")
    mods = sorted(
        [mod for mod in payload["mods"] if not _truthy(mod.get("_sync_skip", False))],
        key=lambda item: int(item.get("priority", 0) or 0),
    )
    warnings: list[str] = []
    catalog = category_catalog(categories_path or mods_path.parent / "categories.dat") if any(
        "mo2_metadata" in mod for mod in mods) else {}
    pending_categories = {}
    installed_archives = []
    total = len(mods)
    mods_path.mkdir(parents=True, exist_ok=True)
    incoming = set()
    for mod in mods:
        name = str(mod.get("mod_name") or "").strip()
        if not name or Path(name).name != name or name in {".", ".."} or name.casefold() in incoming:
            raise ValueError(f"Invalid or duplicate mod folder: {name}")
        incoming.add(name.casefold())
    if cancelled and cancelled():
        raise RuntimeError("Sync stopped.")

    profile_files = {path: path.read_bytes() if path.exists() else None
                     for path in (profile_path / "modlist.txt", profile_path / "tslpatch_order.json")}
    preserved_mods = []
    with tempfile.TemporaryDirectory(dir=mods_path.parent, prefix="kotorganizer_sync_stage_") as stage:
        staged = Path(stage)
        backup_root = mods_path.parent / "_kotorganizer_sync_old_mods"
        backup_root.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(dir=backup_root))
        published = []
        try:
            for folder in sorted(mods_path.iterdir()):
                if not folder.is_dir():
                    continue
                name = folder.name.casefold()
                if name.startswith(("[nodelete]", "[no delete]")) and name not in incoming:
                    preserved_mods.append(folder.name)
                else:
                    folder.rename(backup / folder.name)
            if mods_cleared:
                mods_cleared()
            for index, mod in enumerate(mods, start=1):
                if cancelled and cancelled():
                    raise RuntimeError("Sync stopped.")
                mod_name = str(mod.get("mod_name") or "").strip()
                if progress:
                    progress(index, total, mod_name, "Preparing mod folder")
                pending, archive_path = _install_mod(mod, downloads_path, staged, warnings, progress, index, total, catalog)
                if archive_path:
                    installed_archives.append((mod, archive_path, mod_name))
                if pending:
                    pending_categories[mod_name] = pending
            if cancelled and cancelled():
                raise RuntimeError("Sync stopped.")
            for folder in staged.iterdir():
                target = mods_path / folder.name
                folder.rename(target)
                published.append(target)
            _write_modlist(profile_path, [mod for mod in reversed(mods) if mod.get("mod_name")], preserved_mods)
            _delete_patch_order(profile_path, warnings)
            _write_patch_order(profile_path, mods_path, mods, preserved_mods, warnings)
        except Exception:
            for target in reversed(published):
                target.rename(staged / target.name)
            for folder in backup.iterdir():
                folder.rename(mods_path / folder.name)
            for path, original in profile_files.items():
                if original is None:
                    path.unlink(missing_ok=True)
                elif not path.exists() or path.read_bytes() != original:
                    path.write_bytes(original)
            _cleanup_old_mods(backup, warnings)
            raise
        _cleanup_old_mods(backup, warnings)

    for mod, archive_path, mod_name in installed_archives:
        _mark_archive_meta_installed(mod, archive_path, mod_name)
    return SyncInstallResult(mod_count=total, warnings=warnings, pending_categories=pending_categories)


def _delete_patch_order(profile_path: Path, warnings: list[str]) -> None:
    patch_order_path = profile_path / "tslpatch_order.json"
    if not patch_order_path.exists():
        return
    try:
        patch_order_path.unlink()
    except Exception as exc:
        warnings.append(f"failed to delete tslpatch_order.json: {exc}")


def _write_patch_order(
    profile_path: Path,
    mods_path: Path,
    mods: list[dict],
    preserved_mods: list[str],
    warnings: list[str],
) -> None:
    try:
        ordered_mods = [mod for mod in reversed(mods) if str(mod.get("mod_name") or "").strip()]
        profile_order = [*sorted(preserved_mods, key=str.casefold), *[str(mod.get("mod_name") or "").strip() for mod in ordered_mods]]
        active_state = {mod_name: True for mod_name in preserved_mods}
        active_state.update({
            str(mod.get("mod_name") or "").strip(): bool(mod.get("enabled", True))
            for mod in mods
            if str(mod.get("mod_name") or "").strip()
        })
        entries = collect_patch_entries(mods_path, profile_order, active_state)
        _write_patch_order_entries(profile_path / "tslpatch_order.json", entries)
    except Exception as exc:
        warnings.append(f"failed to write tslpatch_order.json: {exc}")


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _write_patch_order_entries(path: Path, entries: list[PatchEntry]) -> None:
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


def _cleanup_old_mods(old_mods_path: Path | None, warnings: list[str]) -> None:
    if old_mods_path is None or not old_mods_path.exists():
        return
    try:
        _remove_tree(old_mods_path)
        parent = old_mods_path.parent
        if parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
    except Exception as exc:
        warnings.append(f"old mods cleanup failed for {old_mods_path}: {exc}")


def _remove_tree(path: Path) -> None:

    def _retry_writeable(function, failed_path, exc_info):
        try:
            os.chmod(failed_path, stat.S_IWRITE)
            function(failed_path)
        except Exception:
            raise exc_info[1]

    shutil.rmtree(path, onerror=_retry_writeable)


def _install_mod(mod: dict, downloads_path: Path, mods_path: Path, warnings: list[str], progress, index: int, total: int,
                 catalog):
    mod_name = str(mod.get("mod_name") or "").strip()
    archive_service = ArchiveService(downloads_path)
    archive_name = archive_service.expected_archive_name(mod)
    selected_archive_name = archive_name
    mod_path = mods_path / mod_name
    mod_path.mkdir(parents=True)

    if not selected_archive_name:
        if "patchdata" in mod:
            raise ValueError(f"{mod_name}: a .patchdata recipe requires a source archive")
        if "mo2_metadata" in mod:
            return restore_metadata(mod["mo2_metadata"], mod_path, catalog), None
        return [], None

    archive_path = archive_service.resolve_archive_path_for_mod(mod)
    if archive_path is None:
        if "mo2_metadata" in mod or "patchdata" in mod:
            raise FileNotFoundError(f"{mod_name}: archive not found: {selected_archive_name}")
        warnings.append(f"{mod_name}: archive not found: {selected_archive_name}")
        return [], None

    with tempfile.TemporaryDirectory(prefix="kotorganizer_sync_") as temp_dir:
        extract_path = Path(temp_dir)
        if progress:
            progress(index, total, mod_name, f"Extracting {archive_path.name}")
        if not _extract_archive(archive_path, extract_path):
            if "mo2_metadata" in mod or "patchdata" in mod:
                raise ValueError(f"{mod_name}: failed to extract archive: {archive_path.name}")
            warnings.append(f"{mod_name}: failed to extract archive: {archive_path.name}")
            return [], None
        if progress:
            progress(index, total, mod_name, "Applying KSON actions")
        _apply_actions(mod, extract_path, mod_path, warnings)
        if "patchdata" in mod:
            if any(p.suffix.casefold() == ".patchdata" and p.is_file() for p in mod_path.iterdir()):
                raise ValueError(f"{mod_name}: loose-file actions also install a root .patchdata")
            restore_package(mod_path, extract_path, mod["patchdata"])
        if progress:
            progress(index, total, mod_name, "Writing MO2 metadata")
        pending = []
        if "mo2_metadata" in mod:
            pending = restore_metadata(mod["mo2_metadata"], mod_path, catalog)
        else:
            _write_mod_meta(mod, mod_path, archive_path)
        return pending, archive_path


def _apply_actions(mod: dict, extract_path: Path, mod_path: Path, warnings: list[str]):
    mod_name = str(mod.get("mod_name") or "").strip()
    for action in mod.get("actions", []):
        action_type = str(action.get("action") or "").strip().lower()
        if action_type == "delete":
            continue
        source = action.get("source")
        destination = action.get("destination")
        if not destination:
            continue
        destination_path = _safe_join(mod_path, str(destination))
        destination_path.parent.mkdir(parents=True, exist_ok=True)

        if action_type in {"move", "rename"}:
            if not source:
                warnings.append(f"{mod_name}: generated file has no payload and cannot be recreated: {destination}")
                continue
            source_path = _safe_join(extract_path, str(source))
            if source_path.exists():
                shutil.copy2(source_path, destination_path)
            else:
                warnings.append(f"{mod_name}: source file missing in archive: {source}")
        elif action_type == "patched":
            if not source:
                warnings.append(f"{mod_name}: patched file has no source: {destination}")
                continue
            source_path = _safe_join(extract_path, str(source))
            if not source_path.exists():
                warnings.append(f"{mod_name}: patch source missing in archive: {source}")
                continue
            patched = _apply_binary_patch(source_path.read_bytes(), action.get("patch") or {})
            destination_path.write_bytes(patched)
        else:
            warnings.append(f"{mod_name}: unsupported action '{action_type}' for {destination}")



def _apply_binary_patch(source: bytes, patch: dict) -> bytes:
    if patch.get("format") == "multi-span-binary-v1":
        result = bytearray(source)
        shift = 0
        for operation in patch.get("operations", []):
            offset = int(operation.get("offset", 0) or 0) + shift
            delete_count = int(operation.get("delete", 0) or 0)
            insert = base64.b64decode(str(operation.get("insert_base64") or ""))
            result[offset:offset + delete_count] = insert
            shift += len(insert) - delete_count
        return bytes(result)
    if patch.get("format") == "single-span-binary-v1":
        prefix = int(patch.get("prefix", 0) or 0)
        source_suffix = int(patch.get("source_suffix", 0) or 0)
        replacement = base64.b64decode(str(patch.get("replacement_base64") or ""))
        suffix = source[len(source) - source_suffix:] if source_suffix else b""
        return source[:prefix] + replacement + suffix
    return source



def _write_modlist(profile_path: Path, mods: list[dict], preserved_mods: list[str]):
    profile_path.mkdir(parents=True, exist_ok=True)
    lines = ["# This file was automatically generated by Mod Organizer."]
    for mod_name in sorted(preserved_mods, key=str.casefold):
        lines.append(f"+{mod_name}")
    for mod in mods:
        name = str(mod.get("mod_name") or "").strip()
        enabled = bool(mod.get("enabled", True))
        lines.append(f"{'+' if enabled else '-'}{name}")
    (profile_path / "modlist.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")



def _write_mod_meta(mod: dict, mod_path: Path, archive_path: Path):
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    meta_path = mod_path / "meta.ini"
    if meta_path.exists():
        parser.read(meta_path, encoding="utf-8")
    if not parser.has_section("General"):
        parser.add_section("General")

    archive_name = archive_path.name
    mod_version = str(mod.get("version") or "").strip()
    archive_release_date = str(mod.get("release_date") or "").strip()
    archive_meta = _read_archive_meta(archive_path)
    archive_meta_version = _archive_meta_value(archive_meta, "version")
    archive_meta_release_date = _archive_meta_value(archive_meta, "ArchiveReleaseDate")
    archive_meta_author = _archive_meta_value(archive_meta, "author")
    effective_version = mod_version or archive_meta_version or archive_meta_release_date
    effective_release_date = archive_release_date or archive_meta_release_date
    effective_author = str(mod.get("author") or "").strip() or archive_meta_author

    fields = {
        "installationFile": archive_name,
        "modName": str(mod.get("mod_name") or "").strip(),
        "buildName": str(mod.get("mod_name") or "").strip(),
        "buildURL": str(mod.get("url") or "").strip(),
        "manualURL": str(mod.get("url") or "").strip(),
        "url": str(mod.get("url") or "").strip(),
        "repository": str(mod.get("repository") or "").strip(),
        "version": effective_version,
        "newestVersion": effective_version,
        "ArchiveReleaseDate": effective_release_date,
        "author": effective_author,
        "modID": str(mod.get("mod_id") or mod.get("modID") or "").strip(),
        "fileID": str(mod.get("file_id") or mod.get("fileID") or "").strip(),
    }
    for key, value in fields.items():
        if value:
            parser.set("General", key, value)
    with meta_path.open("w", encoding="utf-8") as handle:
        parser.write(handle, space_around_delimiters=False)


def _read_archive_meta(archive_path: Path) -> configparser.ConfigParser | None:
    meta_path = archive_path.with_name(f"{archive_path.name}.meta")
    if not meta_path.exists():
        return None
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read(meta_path, encoding="utf-8")
    except Exception:
        return None
    return parser


def _archive_meta_value(parser: configparser.ConfigParser | None, key: str) -> str:
    if parser is None or not parser.has_section("General"):
        return ""
    return str(parser.get("General", key, fallback="") or "").strip()



def _mark_archive_meta_installed(mod: dict, archive_path: Path, mod_name: str):
    meta_path = archive_path.with_name(f"{archive_path.name}.meta")
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    if meta_path.exists():
        parser.read(meta_path, encoding="utf-8")
    if not parser.has_section("General"):
        parser.add_section("General")

    parser.set("General", "installed", "true")
    parser.set("General", "uninstalled", "false")
    parser.set("General", "removed", "false")
    parser.set("General", "modName", mod_name)
    url = str(mod.get("url") or "").strip()
    if url:
        parser.set("General", "manualURL", url)
        parser.set("General", "url", url)
    for source, target in (
        ("version", "version"),
        ("version", "newestVersion"),
        ("release_date", "ArchiveReleaseDate"),
        ("author", "author"),
        ("repository", "repository"),
        ("mod_id", "modID"),
        ("file_id", "fileID"),
    ):
        value = str(mod.get(source) or "").strip()
        if value:
            parser.set("General", target, value)
    with meta_path.open("w", encoding="utf-8") as handle:
        parser.write(handle, space_around_delimiters=False)


def _extract_archive(archive_path: Path, output_path: Path) -> bool:
    return not ArchiveService.extract_archive(archive_path, output_path)



def _safe_join(root: Path, relative_path: str) -> Path:
    resolved = (root / relative_path.replace("\\", "/")).resolve()
    root_resolved = root.resolve()
    if root_resolved != resolved and root_resolved not in resolved.parents:
        raise ValueError(f"Unsafe path outside target folder: {relative_path}")
    return resolved
