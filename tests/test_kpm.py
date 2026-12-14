import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/basic_games/games/kotor"))
import kpm


class KpmTests(unittest.TestCase):
    def test_manifest_preserves_nested_metadata(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "example.kpatch"
            with ZipFile(path, "w") as package:
                package.writestr("manifest.toml", '[patch]\nid="example"\n[patch.supported_versions]\nk1="hash"')
            self.assertEqual(kpm.read_manifest(path)["patch"], {"id": "example", "supported_versions": {"k1": "hash"}})

    def test_failed_update_keeps_working_install(self):
        data = io.BytesIO()
        with ZipFile(data, "w") as package:
            for name in ("KPatchLauncher.exe", "KotorPatcher.dll", "AddressDatabases/game.db"):
                package.writestr("wrapped/bin/" + name, b"fixture")
        digest = hashlib.sha256(data.getvalue()).hexdigest()

        def metadata(tag, checksum):
            asset = {"name": f"KotorPatchManager-v{tag}.zip", "digest": "sha256:" + checksum,
                     "browser_download_url": "https://example.invalid/runtime.zip"}
            return io.BytesIO(json.dumps({"tag_name": tag, "assets": [asset]}).encode())

        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "tools/KPM"
            replies = [metadata("1.0", digest), io.BytesIO(data.getvalue()), metadata("1.1", "0" * 64),
                       io.BytesIO(data.getvalue()), metadata("1.0", digest)]
            with patch.object(kpm, "urlopen", side_effect=replies):
                self.assertEqual(kpm.install_release(target), "1.0")
                with self.assertRaisesRegex(ValueError, "checksum"):
                    kpm.install_release(target)
                self.assertEqual((target / kpm.LAUNCHER).read_bytes(), b"fixture")
                self.assertEqual(kpm.install_release(target), "1.0")
