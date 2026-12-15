import html
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from PyQt6.QtCore import QObject, pyqtSignal

from archive_service import ArchiveService
from kbuild_io import BUILD_SUFFIX, load_build_slides, load_kbuild, load_kbuild_bytes
from sync_installer import install_kbuild


_FIXED_ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)



def _kbuild_version_text_from_name(name: str) -> str:
    match = re.search(r"(\d{8})[_-]?(\d{6})", Path(name).stem)
    if not match:
        return "unknown"
    try:
        parsed = datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S")
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return "unknown"


class _FetchWorker(QObject):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str, object)


    def __init__(
        self,
        cache_path: Path,
        build_key: str,
        game_name: str,
        repo: str,
        timeout: int,
        selected_kbuild_name: str = "",
        known_kbuild_names: list[str] | None = None,
    ):
        super().__init__()
        self._cache_path = cache_path
        self._build_key = build_key
        self._game_name = game_name
        self._repo = repo
        self._timeout = timeout
        self._selected_kbuild_name = selected_kbuild_name
        self._known_kbuild_names = set(known_kbuild_names or [])


    def run(self):
        errors: list[str] = []
        remote_sources: dict[str, str] = {}
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            for _remote_kbuild, remote_data, source_url, remote_name in self._download_kbuilds():
                remote_path = self._cache_path.parent / remote_name
                remote_path.write_bytes(remote_data)
                remote_sources[remote_name] = source_url
        except Exception as exc:
            errors.append(str(exc))

        try:
            selected_name = self._selected_kbuild_name_after_fetch(remote_sources)
            selected_path, kbuild = self._latest_local_kbuild(selected_name)
            source_url = remote_sources.get(selected_path.name, "")
            if source_url:
                kbuild["_source_url"] = source_url
                kbuild["_fetched_at"] = datetime.now(timezone.utc).isoformat()
            kbuild["_selected_kson_name"] = selected_path.name
            self._cache_path.write_text(json.dumps(kbuild, indent=2), encoding="utf-8")
            available_kbuilds = self._available_local_kbuilds()
            mod_count = len([mod for mod in kbuild.get("mods", []) if ArchiveService.kbuild_mod_name(mod)])
            details = [
                f"Loaded {mod_count} mods for {kbuild.get('game') or self._build_key}.",
                f"KBuild version: {_kbuild_version_text_from_name(selected_path.name)}",
                f"Selected KBuild: {selected_path}",
                f"Source URL: {kbuild.get('_source_url') or '(local file)'}",
                f"Cache file: {self._cache_path}",
            ]
            if errors:
                details.extend(["", "Fetch warnings:", *errors])
            self.finished.emit(
                {
                    "selected_path": str(selected_path),
                    "kbuild": kbuild,
                    "available_kbuilds": available_kbuilds,
                    "mod_count": mod_count,
                    "details": "\n".join(details),
                    "warnings": errors,
                }
            )
        except Exception as exc:
            self.failed.emit(str(exc), errors)


    def _selected_kbuild_name_after_fetch(self, remote_sources: dict[str, str]) -> str:
        selected_name = self._selected_kbuild_name
        if not remote_sources:
            return selected_name
        newest_remote = max(remote_sources, key=self._kbuild_sort_key)
        if (
            newest_remote not in self._known_kbuild_names
            and self._kbuild_sort_key(newest_remote) > self._kbuild_sort_key(selected_name)
        ):
            return newest_remote
        return selected_name


    def _download_kbuilds(self) -> list[tuple[dict, bytes, str, str]]:
        errors: list[str] = []
        for branch in ("main", "master"):
            try:
                downloads: list[tuple[dict, bytes, str, str]] = []
                for source_url, file_name in self._latest_kbuild_raw_urls(branch):
                    try:
                        data = self._download_bytes(source_url)
                        kbuild = load_kbuild_bytes(data, file_name)
                        mods = kbuild.get("mods", [])
                        if isinstance(mods, list) and any(ArchiveService.kbuild_mod_name(mod) for mod in mods):
                            downloads.append((kbuild, data, source_url, file_name))
                        else:
                            errors.append(f"{source_url} -> no mod entries found")
                    except Exception as exc:
                        errors.append(f"{source_url} -> {exc}")
                if downloads:
                    return downloads
            except Exception as exc:
                errors.append(f"{self._repo}/{branch} -> {exc}")
        raise RuntimeError("Unable to fetch a usable KBuild manifest.\n\n" + "\n".join(errors))


    def _latest_kbuild_raw_urls(self, branch: str) -> list[tuple[str, str]]:
        tree_url = f"https://api.github.com/repos/{self._repo}/git/trees/{branch}?recursive=1"
        payload = json.loads(self._download_text(tree_url))
        files = [
            str(item.get("path", ""))
            for item in payload.get("tree", [])
            if item.get("type") == "blob" and self._is_game_kbuild_path(str(item.get("path", "")))
        ]
        if not files:
            raise RuntimeError(f"No {self._build_key} build files (.kbuild) found on {branch}.")
        latest = sorted(files, key=self._kbuild_sort_key, reverse=True)[:3]
        return [
            (f"https://raw.githubusercontent.com/{self._repo}/{branch}/{quote(path)}", Path(path).name)
            for path in latest
        ]


    def _available_local_kbuilds(self) -> list[str]:
        candidates = [
            path.name
            for path in self._cache_path.parent.glob("*")
            if path.is_file() and path.name != self._cache_path.name and self._is_game_kbuild_path(path.name)
        ]
        return sorted(candidates, key=self._kbuild_sort_key, reverse=True)[:3]


    def _latest_local_kbuild(self, selected_name: str = "") -> tuple[Path, dict]:
        candidates = []
        for path in self._cache_path.parent.glob("*"):
            if not path.is_file() or path.name == self._cache_path.name:
                continue
            if self._is_game_kbuild_path(path.name):
                candidates.append(path)
        if not candidates and self._cache_path.exists():
            candidates.append(self._cache_path)
        if not candidates:
            raise RuntimeError(f"No local {self._build_key} .kbuild files are available.")

        errors: list[str] = []
        ordered = sorted(candidates, key=lambda item: self._kbuild_sort_key(item.name), reverse=True)
        if selected_name:
            selected = next((path for path in ordered if path.name == selected_name), None)
            if selected is not None:
                ordered.remove(selected)
                ordered.insert(0, selected)
        for path in ordered:
            try:
                kbuild = load_kbuild(path)
                mods = kbuild.get("mods", [])
                if isinstance(mods, list) and any(ArchiveService.kbuild_mod_name(mod) for mod in mods):
                    return path, kbuild
                errors.append(f"{path.name}: no mod entries found")
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
        raise RuntimeError("No usable local .kbuild files are available.\n\n" + "\n".join(errors))


    def _download_text(self, url: str) -> str:
        request = Request(url, headers={"User-Agent": "KOTORganizer-MO2-SyncTab/1.0"})
        try:
            with urlopen(request, timeout=self._timeout) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset, errors="replace")
        except URLError as exc:
            raise RuntimeError(str(exc)) from exc


    def _download_bytes(self, url: str) -> bytes:
        request = Request(url, headers={"User-Agent": "KOTORganizer-MO2-SyncTab/1.0"})
        try:
            with urlopen(request, timeout=self._timeout) as response:
                return response.read()
        except URLError as exc:
            raise RuntimeError(str(exc)) from exc


    def _is_game_kbuild_path(self, path: str) -> bool:
        name = Path(path).name.lower()
        if not name.endswith(BUILD_SUFFIX):
            return False
        if self._build_key == "kotor2":
            return name.startswith("kotor2")
        return name.startswith("kotor") and not name.startswith("kotor2")


    @staticmethod
    def _kbuild_sort_key(path: str) -> tuple[str, str]:
        name = Path(path).stem.lower()
        match = re.search(r"(\d{8}[_-]?\d{6})", name)
        timestamp = match.group(1).replace("_", "").replace("-", "") if match else ""
        return timestamp, name

class _SyncWorker(QObject):
    slides_ready = pyqtSignal(object)
    mods_cleared = pyqtSignal()
    progress = pyqtSignal(int, int, str, str)
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)


    def __init__(self, kbuild_path: Path, downloads_path: Path, mods_path: Path, profile_path: Path, categories_path: Path):
        super().__init__()
        self._kbuild_path = kbuild_path
        self._downloads_path = downloads_path
        self._mods_path = mods_path
        self._profile_path = profile_path
        self._categories_path = categories_path
        self._cancel_requested = False


    def cancel(self):
        self._cancel_requested = True


    def run(self):
        try:
            preview_warning = ""
            try:
                manifest = load_kbuild(self._kbuild_path)
                selected = manifest.get("_selected_kson_name", "")
                if selected and Path(selected).name == selected and selected.lower().endswith(BUILD_SUFFIX):
                    self.slides_ready.emit(load_build_slides(self._profile_path / selected, manifest.get("mods", [])))
            except Exception as exc:
                preview_warning = f"Slideshow unavailable: {exc}"
            result = install_kbuild(
                self._kbuild_path,
                self._downloads_path,
                self._mods_path,
                self._profile_path,
                progress=self.progress.emit,
                cancelled=lambda: self._cancel_requested,
                categories_path=self._categories_path,
                mods_cleared=self.mods_cleared.emit,
            )
            if preview_warning:
                result.warnings.append(preview_warning)
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class _ValidationWorker(QObject):
    progress = pyqtSignal(int, int, int, object)
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)


    def __init__(self, cache_path: Path, downloads_path: Path, kbuild: dict, row_specs: list[dict]):
        super().__init__()
        self._cache_path = cache_path
        self._downloads_path = downloads_path
        self._kbuild = kbuild
        self._row_specs = row_specs
        self._cancel_requested = False


    def cancel(self):
        self._cancel_requested = True


    def run(self):
        try:
            runner = ArchiveService(self._downloads_path, self._cache_path)
            runner.prepare_tslrcm_archives_for_validation(self._kbuild)

            mods_by_name: dict[str, list[dict]] = {}
            for mod in self._kbuild.get("mods", []):
                if not isinstance(mod, dict):
                    continue
                mod_name = runner.kbuild_mod_name(mod)
                if mod_name:
                    mods_by_name.setdefault(mod_name, []).append(mod)

            hash_cache: dict[Path, str] = {}
            counts = {"ok": 0, "empty": 0, "missing": 0, "mismatch": 0, "skipped": 0}
            total = len(self._row_specs)

            for current, spec in enumerate(self._row_specs, start=1):
                if self._cancel_requested:
                    self.failed.emit("Validation stopped.")
                    return
                mod = spec.get("mod")
                if not isinstance(mod, dict):
                    matches = mods_by_name.get(str(spec.get("mod_name") or ""), [])
                    mod = matches.pop(0) if matches else None
                if not isinstance(mod, dict):
                    result = runner._result(
                        "skipped",
                        "Skipped",
                        str(spec.get("mod_name") or ""),
                        "",
                        "",
                        None,
                        "",
                        "No matching KBuild mod entry was found for this row.",
                    )
                else:
                    result = runner.validate_mod(mod, hash_cache=hash_cache)
                if self._cancel_requested:
                    self.failed.emit("Validation stopped.")
                    return
                counts[str(result.get("bucket") or "skipped")] += 1
                self.progress.emit(current, total, int(spec.get("row_index", current - 1)), result)

            self.finished.emit(counts)
        except Exception as exc:
            self.failed.emit(str(exc))


class _DownloadedValidationWorker(QObject):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, downloads_path: Path, cache_path: Path, mod: dict, archive_path: Path):
        super().__init__()
        self._downloads_path = downloads_path
        self._cache_path = cache_path
        self._mod = mod
        self._archive_path = archive_path
        self._cancel_requested = False

    def cancel(self):
        self._cancel_requested = True

    def run(self):
        try:
            if self._cancel_requested:
                self.failed.emit("Download validation stopped.")
                return
            service = ArchiveService(self._downloads_path, self._cache_path)
            archive_path, wrap_result = self._wrap_loose_download(service, self._archive_path, service.expected_archive_name(self._mod))
            if self._cancel_requested:
                self.failed.emit("Download validation stopped.")
                return
            result = service.validate_archive_path(
                self._mod,
                archive_path,
                allow_content_hash=True,
            )
            if self._cancel_requested:
                self.failed.emit("Download validation stopped.")
                return
            self.finished.emit({"archive_path": str(archive_path), "wrap_result": wrap_result, "validation": result})
        except Exception as exc:
            self.failed.emit(str(exc))

    @staticmethod
    def _wrap_loose_download(service: ArchiveService, archive_path: Path, archive_name: str) -> tuple[Path, str]:
        converted_path, converted_result = service.convert_tslrcm_installer_if_needed(archive_path, archive_name)
        if converted_path != archive_path or converted_result:
            return converted_path, converted_result
        if service.is_known_archive(archive_path):
            return archive_path, ""
        expected_name = html.unescape(archive_name).strip()
        if expected_name:
            wrapped_path = archive_path.with_name(expected_name)
        else:
            wrapped_path = archive_path.with_name(f"{archive_path.name}.zip")
        if wrapped_path.suffix.lower() != ".zip":
            wrapped_path = wrapped_path.with_name(f"{wrapped_path.name}.zip")
        temp_path = wrapped_path.with_name(f"{wrapped_path.name}.tmp")
        original_bytes = archive_path.read_bytes()
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_STORED) as archive:
            info = zipfile.ZipInfo(archive_path.name, _FIXED_ZIP_TIMESTAMP)
            archive.writestr(info, original_bytes, compress_type=zipfile.ZIP_STORED)
        temp_path.replace(wrapped_path)
        if archive_path != wrapped_path and archive_path.exists():
            archive_path.unlink()
        return wrapped_path, f"Wrapped loose file as uncompressed ZIP: {wrapped_path.name}"
