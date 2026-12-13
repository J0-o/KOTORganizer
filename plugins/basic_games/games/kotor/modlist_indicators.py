import logging
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal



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
        mods.onModStateChanged(self.refresh)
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
        indicators = {}
        for name in reversed(names):
            folder = root / name
            packages = sorted(p.name for p in folder.glob("*.patchdata") if p.is_file())
            if packages:
                indicators[name] = {"package": "Patch source: " + ", ".join(packages)}
            yield
        return indicators
