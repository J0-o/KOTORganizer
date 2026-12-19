import html
import json
import re
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from PyQt6.QtCore import QObject, pyqtSignal

from archive_service import ArchiveService
from kbuild_io import BUILD_SUFFIX, load_active_build, load_build_slides, load_kbuild, load_kbuild_bytes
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
    finished = pyqtSignal(object, str)
    failed = pyqtSignal(str, bool)


    def __init__(self, cache_path: Path, build_key: str, repo: str, timeout: int, custom_path: Path | None = None):
        super().__init__()
        self._cache_path = cache_path
        self._build_key = build_key
        self._repo = repo
        self._timeout = timeout
        self._custom_path = custom_path

    def run(self):
        try:
            warning = ""
            if self._custom_path is not None:
                selected = self._custom_path
                build = load_kbuild(selected)
                self._check_build(build)
                build["_custom_kbuild_path"] = str(selected.resolve())
                build["_source_url"] = selected.resolve().as_uri()
                build.pop("_fetched_at", None)
            else:
                downloaded = None
                try:
                    name, data, url = self._download_latest()
                    downloaded = self._cache_path.parent / name
                    self._write_file(downloaded, data)
                except Exception as error:
                    downloaded = None
                    warning = f"Could not fetch the latest KBuild. {error}"
                try:
                    selected, build = self._latest_local()
                except RuntimeError as error:
                    raise RuntimeError(f"{warning} {error}".strip()) from error
                if warning:
                    active_name = build.get("_selected_kson_name") if selected == self._cache_path else selected.name
                    warning += f" Using {active_name or selected.name}."
                if selected == downloaded:
                    build["_source_url"] = url
                    build["_fetched_at"] = datetime.now(timezone.utc).isoformat()
            if selected != self._cache_path:
                build["_selected_kson_name"] = selected.name
                self._write_file(self._cache_path, json.dumps(build, indent=2).encode("utf-8"))
            self.finished.emit(self._cache_path, warning)
        except Exception as error:
            self.failed.emit(str(error), self._custom_path is not None)


    @staticmethod
    def _write_file(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                stream.write(data)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


    def _check_build(self, build):
        game = str(build.get("game") or "").strip().casefold()
        if game in {"kotor", "kotor2"} and game != self._build_key:
            raise ValueError(f"This KBuild is for {game}. The active game is {self._build_key}.")
        mods = build.get("mods")
        if not isinstance(mods, list) or not any(ArchiveService.kbuild_mod_name(mod) for mod in mods):
            raise ValueError("The KBuild contains no mod entries.")


    def _download_latest(self):
        candidates = []
        page = 1
        while True:
            url = f"https://api.github.com/repos/{self._repo}/releases?per_page=100&page={page}"
            releases = json.loads(self._download_bytes(url))
            for release in releases:
                title = release.get("name") or release["tag_name"]
                if release["draft"] or release["prerelease"] or not self._matches_game(title):
                    continue
                for asset in release["assets"]:
                    name = asset["name"]
                    if Path(name).name == name and asset["state"] == "uploaded" and self._is_game_kbuild_path(name):
                        candidates.append((release["published_at"], self._kbuild_sort_key(name), name, asset["browser_download_url"]))
            if len(releases) < 100:
                break
            page += 1
        if not candidates:
            raise ValueError(f"No published {self._build_key} KBuild release with a matching asset found.")
        _, _, name, url = max(candidates)
        data = self._download_bytes(url)
        self._check_build(load_kbuild_bytes(data, name))
        return name, data, url


    def _latest_local(self):
        candidates = sorted((p for p in self._cache_path.parent.glob("*.kbuild")
                             if self._is_game_kbuild_path(p.name)),
                            key=lambda p: self._kbuild_sort_key(p.name), reverse=True)
        for path in [*candidates, self._cache_path]:
            try:
                build = load_active_build(path) if path == self._cache_path else load_kbuild(path)
                self._check_build(build)
                if path != self._cache_path:
                    build.pop("_custom_kbuild_path", None)
                return path, build
            except Exception:
                continue
        raise RuntimeError("No usable cached KBuild is available.")


    def _download_bytes(self, url):
        request = Request(url, headers={"User-Agent": "KOTORganizer-MO2-SyncTab/1.0"})
        with urlopen(request, timeout=self._timeout) as response:
            return response.read()


    def _is_game_kbuild_path(self, path: str) -> bool:
        name = Path(path).name.lower()
        if not name.endswith(BUILD_SUFFIX) or name == f"{self._build_key}_latest_build.kbuild":
            return False
        return self._matches_game(name)

    def _matches_game(self, name: str) -> bool:
        name = name.casefold()
        return name.startswith(self._build_key) and (self._build_key == "kotor2" or not name.startswith("kotor2"))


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
                    package = Path(manifest.get("_custom_kbuild_path") or self._profile_path / selected)
                    if package.name == selected:
                        self.slides_ready.emit(load_build_slides(package, manifest.get("mods", [])))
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
