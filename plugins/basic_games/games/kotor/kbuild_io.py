import json
import re
import sys
import tempfile
from pathlib import Path

from py7z import ArchiveReader, write_7z
from py7z.entry import ArchiveEntryInput


BUILD_SUFFIX = ".kbuild"


_SEVEN_ZIP_SIGNATURE = b"7z\xbc\xaf'\x1c"
_PREVIEW_MEMBER = re.compile(r"previews/([0-9]+)\.(?:jpg|webp)")


def active_build_path(profile: Path, game: str) -> Path:
    path = profile / "active_build.json"
    if not path.exists():
        legacy = profile / f"{game}_latest_build.kbuild"
        if legacy.is_file():
            try:
                legacy.rename(path)
            except OSError:
                if not path.exists() and legacy.is_file():
                    return legacy
    return path


def load_active_build(path: Path) -> dict:
    return _decode_json(path.read_bytes(), path.name)


def _require_build_name(path: Path):
    if path.suffix.casefold() != BUILD_SUFFIX:
        raise ValueError(f"Expected a {BUILD_SUFFIX} file: {path.name}")


def load_kbuild(path: Path) -> dict:
    _require_build_name(path)
    with path.open("rb") as stream:
        signature = stream.read(len(_SEVEN_ZIP_SIGNATURE))
        if signature != _SEVEN_ZIP_SIGNATURE:
            return _decode_json(signature + stream.read(), path.name)
    dll_path = _seven_zip_dll()
    with ArchiveReader(path, dll_path=dll_path) as archive:
        files = [entry for entry in archive.entries() if not entry.is_directory and entry.suffix == ".json"]
        if len(files) != 1:
            raise RuntimeError(f"{path.name} must contain exactly one JSON file")
        return _decode_json(archive.extract_entry(files[0].index), files[0].path)


def load_kbuild_bytes(data: bytes, source_name: str) -> dict:
    _require_build_name(Path(source_name))
    if not data.startswith(_SEVEN_ZIP_SIGNATURE):
        return _decode_json(data, source_name)
    with tempfile.TemporaryDirectory(prefix="kotorganizer_kbuild_read_") as temp_dir:
        path = Path(temp_dir) / Path(source_name).name
        path.write_bytes(data)
        return load_kbuild(path)


def load_build_slides(path: Path, mods: list[dict]):
    selected = {}
    for mod in mods:
        match = _PREVIEW_MEMBER.fullmatch(str(mod.get("preview", "")))
        if match:
            selected.setdefault(match[1], mod)
    if not selected or not path.is_file():
        return []
    with tempfile.TemporaryDirectory(prefix="kotorganizer_slides_") as work:
        root = Path(work)
        with ArchiveReader(path, dll_path=_seven_zip_dll()) as archive:
            # Only unpack the known layout into this private directory.
            for entry in archive.entries():
                name = entry.path.replace("\\", "/")
                if not (_PREVIEW_MEMBER.fullmatch(name) or
                        (entry.is_directory and name == "previews") or
                        (Path(name).name == name and entry.suffix == ".json")):
                    return []
            (root / "previews").mkdir()
            archive.extract_all(root)
        slides = []
        for mod in selected.values():
            image = root / mod["preview"]
            if image.is_file():
                caption = " ".join(str(mod.get(k) or "") for k in ("mod_name", "version")).strip()
                slides.append((image.read_bytes(), caption, str(mod.get("author") or ""), str(mod.get("url") or "")))
        return slides


def write_kbuild(path: Path, payload: dict, images=None) -> Path:
    output_path = path.with_suffix(BUILD_SUFFIX)
    temp_output_path = output_path.with_name(f"{output_path.name}.tmp")
    with tempfile.TemporaryDirectory(prefix="kotorganizer_kbuild_write_") as temp_dir:
        json_path = Path(temp_dir) / f"{output_path.stem}.json"
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        entries = [ArchiveEntryInput.from_path(json_path)]
        for member, image in (images or {}).items():
            entry = ArchiveEntryInput.from_path(image)
            entry.archive_path = member
            entries.append(entry)
        try:
            write_7z(temp_output_path, entries, _seven_zip_dll(), compression_level=9)
            temp_output_path.replace(output_path)
        finally:
            temp_output_path.unlink(missing_ok=True)
    return output_path


def _decode_json(data: bytes, source_name: str) -> dict:
    payload = json.loads(data.decode("utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError(f"{source_name} does not contain a JSON object")
    payload.pop("tslpatch_order", None)  # Ignore the retired field in older builds.
    return payload


def _seven_zip_dll() -> Path:
    module_path = Path(__file__).resolve()
    for root in (Path(sys.executable).resolve().parent, *module_path.parents):
        dll_path = root / "dlls" / "7zip.dll"
        if dll_path.is_file():
            return dll_path
    raise RuntimeError("MO2's dlls\\7zip.dll was not found")
