import shutil
import stat
from pathlib import Path

from patcher_entries import is_output_marker


def same_content(first, second):
    if first.stat().st_size != second.stat().st_size:
        return False
    with first.open("rb") as left, second.open("rb") as right:
        while block := left.read(1024 * 1024):
            if block != right.read(len(block)):
                return False
    return True


class PatchWorkspace:
    """Reuse prepared files only while their provider still wins for the next patch."""

    def __init__(self, root):
        self.root = root
        self.providers = {}
        self.needed = set()

    def seed(self, relative, source):
        relative = Path(relative)
        target = self.root / relative
        copy_needed = self.providers.get(relative) != source or not target.is_file()
        if copy_needed:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                target.chmod(stat.S_IWRITE | stat.S_IREAD)
            shutil.copyfile(source, target)
            self.providers[relative] = source
        self.needed.add(relative)
        return copy_needed

    def finish_prepare(self):
        for relative in self.providers.keys() - self.needed:
            (self.root / relative).unlink(missing_ok=True)
            del self.providers[relative]
        self.needed.clear()

    def publish(self, output):
        for file in self.root.rglob("*"):
            if not file.is_file():
                continue
            relative = file.relative_to(self.root)
            name = relative.as_posix().lower()
            if name in {"swkotor.exe", "swkotor2.exe", "meta.ini"} or is_output_marker(name):
                continue
            previous = self.providers.get(relative)
            if previous is not None and same_content(file, previous):
                continue
            destination = output / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, destination)
            self.providers[relative] = destination
