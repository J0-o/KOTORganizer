"""KPM release installation and read-only patch metadata."""
import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import tomllib
import zipfile
from contextlib import closing
from pathlib import Path, PureWindowsPath
from urllib.request import Request, urlopen


LATEST_RELEASE = "https://api.github.com/repos/LaneDibello/Kotor-Patch-Manager/releases/latest"
LAUNCHER = Path("bin/KPatchLauncher.exe")
EXECUTABLE_TITLE = "KOTOR + KPM"
VERSION_FILE = ".kotorganizer-kpm-version"


def executable_hashes(executable):
    try:
        with executable.open("rb") as stream:
            current = hashlib.file_digest(stream, "sha256").hexdigest()
    except OSError:
        return set()
    hashes = {current}
    try:
        state = json.loads(executable.with_name("kpm_install_state.json").read_bytes())
    except (OSError, ValueError):
        return hashes
    if isinstance(state, dict) and str(state.get("CurrentHash")).lower() == current:
        original = str(state.get("OriginalHash")).lower()
        if re.fullmatch("[0-9a-f]{64}", original):
            hashes.add(original)
    return hashes


def game_version_label(databases, hashes):
    if hashes:
        for database in databases.glob("*.db"):
            try:
                with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
                    for digest, game, version in connection.execute(
                        "SELECT sha256_hash, game_name, version_string FROM game_version"
                    ):
                        if str(digest).lower() in hashes:
                            words = {"gog": "GOG", "steam": "Steam", "aspyr": "Aspyr", "cd": "CD", "103": "1.03"}
                            version = " ".join(words.get(word, word) for word in str(version).split())
                            return f"{game} · {version}"
            except sqlite3.Error:
                continue
    return ""


def read_manifest(path):
    with zipfile.ZipFile(path) as package:
        info = package.getinfo("manifest.toml")
        if info.file_size > 2 * 1024 * 1024:
            raise ValueError("Patch manifest exceeds 2 MiB")
        manifest = tomllib.loads(package.read(info).decode("utf-8-sig"))
    if not isinstance(manifest.get("patch"), dict):
        raise ValueError("Missing [patch] metadata")
    return manifest


def install_release(target):
    headers = {"User-Agent": "KOTORganizer", "Accept": "application/vnd.github+json"}
    with urlopen(Request(LATEST_RELEASE, headers=headers), timeout=30) as response:
        release = json.load(response)
    tag = release["tag_name"]
    if not re.fullmatch(r"v?[0-9]+(?:\.[0-9]+)+(?:[-.][a-zA-Z0-9.-]+)?", tag):
        raise ValueError("Unexpected KPM release version")
    asset = next((item for item in release["assets"] if
                  item["name"].casefold() == f"KotorPatchManager-v{tag.lstrip('v')}.zip".casefold()), None)
    if not asset or not re.fullmatch(r"sha256:[0-9a-f]{64}", asset.get("digest") or ""):
        raise ValueError("No verified Windows ZIP found in the latest KPM release")
    marker = target / VERSION_FILE
    old_version = marker.read_text().strip() if marker.is_file() else ""
    if old_version == tag and (target / LAUNCHER).is_file():
        return tag
    if target.exists() and not old_version:
        raise ValueError(f"Existing unmanaged installation at {target}")

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        work = Path(temp)
        archive = work / "release.zip"
        req = Request(asset["browser_download_url"], headers={"User-Agent": "KOTORganizer"})
        with urlopen(req, timeout=60) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
        with archive.open("rb") as stream:
            if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != asset["digest"]:
                raise ValueError("KPM release checksum mismatch")
        staged = work / "release"
        with zipfile.ZipFile(archive) as package:
            for name in package.namelist():
                member = PureWindowsPath(name)
                if member.anchor or ".." in member.parts or ":" in name:
                    raise ValueError("Unexpected path in the KPM release")
            package.extractall(staged)
        launchers = list(staged.rglob(LAUNCHER.as_posix()))
        if len(launchers) != 1:
            raise ValueError("KPM release does not contain the expected launcher")
        root = launchers[0].parent.parent
        if not (root / "bin/AddressDatabases").is_dir() or not (root / "bin/KotorPatcher.dll").is_file():
            raise ValueError("KPM runtime files missing from release")
        (root / VERSION_FILE).write_text(tag)
        # Preserve previous installs, including any user-created settings.
        backup = None
        if target.exists():
            backup = Path(tempfile.mkdtemp(prefix="KPM-previous-", dir=target.parent)) / "KPM"
            target.rename(backup)
        try:
            root.rename(target)
        except OSError:
            if backup is not None:
                backup.rename(target)
            raise
    return tag
