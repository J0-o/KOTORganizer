import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/basic_games/games/kotor"))
from patch_workspace import PatchWorkspace


class PatchWorkspaceTests(unittest.TestCase):
    def test_intervening_loose_mod_and_only_changed_files_published(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = PatchWorkspace(root / "cache")
            a, b, c, d = (root / name for name in "ABCD")
            hk = Path("Override/p_hk47.utc")
            zaalbar = Path("Override/p_zaalbar.utc")
            module = Path("Modules/area.mod")
            for relative in (hk, zaalbar, module):
                (a / relative).parent.mkdir(parents=True, exist_ok=True)
                (a / relative).write_bytes(b"base")
                work.seed(relative, a / relative)
            work.finish_prepare()
            for relative in (hk, zaalbar):
                (work.root / relative).write_bytes(b"edit")
            work.publish(b)
            self.assertFalse((b / module).exists())
            (c / hk).parent.mkdir(parents=True)
            (c / hk).write_bytes(b"loose")
            work.seed(hk, c / hk)
            with patch("patch_workspace.shutil.copyfile", side_effect=AssertionError("redundant copy")):
                work.seed(zaalbar, b / zaalbar)
            work.finish_prepare()
            self.assertFalse((work.root / module).exists())
            self.assertEqual((work.root / hk).read_bytes(), b"loose")
            self.assertEqual((work.root / zaalbar).read_bytes(), b"edit")
            (work.root / hk).write_bytes(b"patched loose")
            work.publish(d)
            self.assertEqual((d / hk).read_bytes(), b"patched loose")
            self.assertFalse((d / zaalbar).exists())
            self.assertEqual((b / hk).read_bytes(), b"edit")
