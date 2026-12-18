import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/basic_games/games/kotor"))
from release_update import RETIRED_FILES, install_payload


class ReleaseUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.extracted = Path(temp.name) / "extract"
        self.release = self.extracted / "wrapped"
        self.root = Path(temp.name) / "mo2"
        self.manifest = self.release / RETIRED_FILES
        self.manifest.parent.mkdir(parents=True)
        (self.release / "plugins/basic_games/games/game_kotor.py").touch()
        (self.release / "plugins/new.py").write_text("new")
        (self.root / "plugins").mkdir(parents=True)
        self.old = self.root / "plugins/old.py"
        self.old.write_text("old")

    def test_rename_and_retry_preserve_unlisted_files(self):
        other = self.root / "plugins/other.py"
        other.write_text("other")
        self.manifest.write_text("plugins/old.py\nplugins/already-absent.py\n")
        for _ in range(2):
            install_payload(self.extracted, self.root)
            self.assertFalse(self.old.exists())
            self.assertEqual((self.root / "plugins/new.py").read_text(), "new")
            self.assertEqual(other.read_text(), "other")

    def test_package_without_list_only_copies(self):
        install_payload(self.release, self.root)
        self.assertTrue(self.old.is_file())
        self.assertTrue((self.root / "plugins/new.py").is_file())

    def test_copy_failure_keeps_retired_file(self):
        self.manifest.write_text("plugins/old.py")
        with patch("release_update.shutil.copytree", side_effect=OSError("copy failed")):
            with self.assertRaises(OSError):
                install_payload(self.extracted, self.root)
        self.assertTrue(self.old.is_file())

    def test_invalid_list_is_rejected_before_changes(self):
        (self.root / "plugins/subfolder").mkdir()
        for invalid in ("plugins/../outside", "mods/user-file", "plugins/*.py", "plugins/subfolder",
                        "plugins/C:/outside", "plugins/new.py"):
            with self.subTest(path=invalid):
                self.manifest.write_text(f"plugins/old.py\n{invalid}")
                with self.assertRaises(ValueError):
                    install_payload(self.extracted, self.root)
                self.assertTrue(self.old.exists())
                self.assertFalse((self.root / "plugins/new.py").exists())
