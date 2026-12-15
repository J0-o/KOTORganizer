import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/basic_games/games/kotor"))
from sync_installer import install_kson_build


class SyncCleanupTests(unittest.TestCase):
    def test_malformed_build_leaves_installed_mods_in_place(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            existing = root / "mods" / "Existing"
            existing.mkdir(parents=True)
            for payload in ({}, {"mods": [{}]}):
                with self.subTest(payload=payload), patch("sync_installer.load_kson", return_value=payload):
                    with self.assertRaises(ValueError):
                        install_kson_build(root / "build.kbuild", root, existing.parent, root / "profile")
                    self.assertTrue(existing.is_dir())

    def test_clear_before_install_and_rollback(self):
        for outcome in ("complete", "cancel", "missing archive"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                mods, profile = root / "mods", root / "profile"
                profile.mkdir()
                original = b"# original\r\n-Old\r\n+[NODELETE] Keep\r\n"
                modlist = profile / "modlist.txt"
                modlist.write_bytes(original)
                previous = ["Old", "[NODELETE] Keep", "[No Delete] Replace"]
                for name in previous:
                    (mods / name).mkdir(parents=True)
                    (mods / name / "original").touch()
                clear_calls = []
                def cleared():
                    self.assertEqual([p.name for p in mods.iterdir()], ["[NODELETE] Keep"])
                    clear_calls.append(True)
                    modlist.write_bytes(b"# interim refresh\n")
                incoming = {"mod_name": "New"}
                if outcome == "missing archive":
                    incoming.update(archive_name="absent.zip", mo2_metadata={})
                payload = {"mods": [incoming, {"mod_name": "[No Delete] Replace"}]}
                with patch("sync_installer.load_kson", return_value=payload):
                    def sync():
                        return install_kson_build(root / "build.kbuild", root, mods, profile,
                                                  mods_cleared=cleared,
                                                  cancelled=lambda: outcome == "cancel" and bool(clear_calls))
                    if outcome == "complete":
                        sync()
                        self.assertEqual({p.name for p in mods.iterdir()}, {"New", *previous[1:]})
                        self.assertFalse((mods / previous[2] / "original").exists())
                    else:
                        with self.assertRaises((FileNotFoundError, RuntimeError)):
                            sync()
                        self.assertEqual({p.name for p in mods.iterdir()}, set(previous))
                        self.assertTrue(all((mods / name / "original").is_file() for name in previous))
                        self.assertEqual(modlist.read_bytes(), original)
                    self.assertEqual(clear_calls, [True])
