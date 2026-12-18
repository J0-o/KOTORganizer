import logging
from pathlib import Path

import mobase
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from texture_tab import KotorTextureTab


class ModListIndicators(QObject):
    updated = pyqtSignal(dict)

    def __init__(self, parent, organizer, game):
        super().__init__(parent)
        self.organizer = organizer
        self.game = game
        self.scan = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.advance)
        mods = organizer.modList()
        mods.onModInstalled(self.refresh)
        mods.onModRemoved(self.refresh)
        mods.onModMoved(self.refresh)
        mods.onModStateChanged(lambda _changes: self.refresh())
        organizer.onProfileChanged(self.refresh)

    def refresh(self, *_):
        self.scan = None
        self.timer.start(200)

    def advance(self):
        if self.scan is None:
            self.scan = self.scan_profile()
        try:
            next(self.scan)
        except StopIteration as done:
            self.scan = None
            self.updated.emit(done.value)
        except (OSError, RuntimeError):
            self.scan = None
            logging.getLogger("mobase").exception("Could not refresh KOTOR mod list indicators")
        else:
            self.timer.start(0)

    def scan_profile(self):
        mods = self.organizer.modList()
        root = Path(self.organizer.modsPath())
        names = list(mods.allModsByProfilePriority())
        active = {name for name in names if mods.state(name) & mobase.ModState.ACTIVE}
        indicators = {}
        winners = {}
        # Highest priority supplies each visible path. Yield between mods to keep MO2 responsive.
        for name in reversed(names):
            folder = root / name
            packages = sorted(p.name for p in folder.glob("*.patchdata") if p.is_file())
            if packages:
                indicators[name] = {"package": "Patch source: " + ", ".join(packages)}
            override = folder / "Override"
            if name in active and override.is_dir():
                KotorTextureTab._scan_root_for_winners(name, override, winners)
            yield
        game_override = Path(self.game.overrideDirectory().absolutePath())
        if game_override.is_dir():
            KotorTextureTab._scan_root_for_winners(None, game_override, winners)

        conflicts = {}
        for path, (tga_mod, tga_path) in sorted(winners.items()):
            if not path.endswith(".tga"):
                continue
            other = winners.get(path[:-4] + ".tpc")
            if other is None:
                continue
            tpc_mod, tpc_path = other
            pair = f"{tga_path} ({tga_mod or 'Game Override'}) / {tpc_path} ({tpc_mod or 'Game Override'})"
            for name in {tga_mod, tpc_mod} - {None}:
                conflicts.setdefault(name, []).append(pair)
        for name, pairs in conflicts.items():
            details = "\n".join(pairs[:8])
            if len(pairs) > 8:
                details += f"\n…and {len(pairs) - 8} more"
            indicators.setdefault(name, {})["texture"] = f"TGA/TPC conflicts ({len(pairs)})\n{details}"
        return indicators
