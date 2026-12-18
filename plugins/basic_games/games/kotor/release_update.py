import os
import re
import shutil
from pathlib import Path, PureWindowsPath


RETIRED_FILES = Path("plugins/basic_games/games/kotor/retired-files.txt")


def _reserved_name(part: str) -> bool:
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def find_payload_root(extracted: Path) -> Path:
    roots = [extracted, *(child for child in extracted.iterdir() if child.is_dir())]
    markers = (Path("plugins/basic_games/games/game_kotor.py"), Path("plugins/basic_games/games/game_kotor2.py"))
    matches = [root for root in roots if any((root / marker).is_file() for marker in markers)]
    if len(matches) != 1:
        raise ValueError("The release ZIP does not contain one identifiable KOTORganizer plugin layout.")
    return matches[0]


def _retired_files(payload: Path, mo2_root: Path) -> list[Path]:
    manifest = payload / RETIRED_FILES
    if not manifest.exists():
        return []
    targets = []
    for line in manifest.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        parts = line.split("/")
        if (len(parts) < 2 or parts[0] not in {"plugins", "stylesheets"}
                or re.search(r'[<>:"\\|?*\x00-\x1f]', line)
                or any(not part or part.endswith((".", " ")) or _reserved_name(part) for part in parts)):
            raise ValueError(f"Invalid retired file path: {line}")
        target = mo2_root.joinpath(*parts)
        if target.resolve() != target or (target.exists() and not target.is_file()):
            raise ValueError(f"Retired path must identify a regular file inside MO2: {line}")
        if payload.joinpath(*parts).exists():
            raise ValueError(f"Release both supplies and retires the same path: {line}")
        targets.append(target)
    return targets


def install_payload(extracted: Path, mo2_root: Path) -> None:
    payload = find_payload_root(extracted)
    targets = _retired_files(payload, mo2_root.resolve())
    for folder in ("plugins", "stylesheets"):
        source = payload / folder
        if source.is_dir():
            shutil.copytree(source, mo2_root / folder, dirs_exist_ok=True)
    for target in targets:
        target.unlink(missing_ok=True)
