"""Round-trip checks for repacked KBuild mods and portable MO2 metadata."""
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/basic_games/games/kotor"))
from archive_service import ArchiveService
from hash_utils import xxh3_bytes
from kbuild_metadata import export_metadata, restore_metadata
from kbuild_patchdata import package_recipe, rebuild_package


class KBuildRepackTests(unittest.TestCase):
    def test_deadlystream_names_stay_literal_for_downloads(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            service = ArchiveService(root)
            for name in ("Emperor Turnip&#39;s Gizka.rar", "Ajunta&#39;s Swords.7z"):
                mod = {"archive_name": name}
                self.assertEqual(service.expected_archive_name(mod), name)
                self.assertEqual(service.deadlystream_download_name(mod), name)
                for spelling in (name, name.replace("&#39;", "'")):
                    path = root / spelling
                    path.touch()
                    self.assertEqual(service.resolve_named_archive_path(name), path)
                    path.unlink()

    def test_package_manifest_fields_and_legacy_payload(self):
        fields = {"recipe_id": "a" * 64, "title": "Example", "choice": "Option", "short_choice": "Opt"}
        data = json.dumps(fields, indent=2).encode("utf-8")
        name = "kotorganizer-package.json"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package = root / "example.patchdata"
            with ZipFile(package, "w") as archive:
                archive.writestr(name, data)
            member, = package_recipe(package, [], {})["members"]
            expected = {"path": name, "xxh3": xxh3_bytes(data)}
            self.assertEqual(member, {**expected, "metadata": fields})
            legacy = {**expected, "payload_base64": base64.b64encode(data).decode("ascii")}
            for instruction in (member, legacy):
                rebuild_package(package, root, [instruction])
                with ZipFile(package) as archive:
                    self.assertEqual(archive.read(name), data)

    def test_package_round_trip(self):
        source = b"[Settings]\r\n; caf\xe9\r\n[InstallList]\r\nFile0=loose.tga\r\n[GFFList]\r\nFile0=a.utc"
        original = source.replace(b"[InstallList]\r\nFile0=loose.tga\r\n", b"")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "option.ini").write_bytes(source)
            base = {"path": "option.ini", "data": source, "xxh3": xxh3_bytes(source)}
            for target in [original, original.replace(b"a.utc", b"b.utc\r\nFile1=c.utc")]:
                package = root / "mod.patchdata"
                with ZipFile(package, "w") as z:
                    z.writestr("changes.ini", target)
                    z.writestr("kotorganizer-package.json", b'{ "title": "Example" }\n')
                action = package_recipe(package, [base], {})
                edits = action["members"][0]["line_edits"]
                if target == original:
                    self.assertEqual(edits, [{"line": 2, "delete": 2}])
                rebuilt = root / "rebuilt.patchdata"
                rebuild_package(rebuilt, root, action["members"])
                with ZipFile(package) as a, ZipFile(rebuilt) as b:
                    self.assertEqual(a.namelist(), b.namelist())
                    for name in a.namelist():
                        self.assertEqual(a.read(name), b.read(name))
                previous = rebuilt.read_bytes()
                action["members"][0]["xxh3"] = "incorrect"
                with self.assertRaisesRegex(ValueError, "hash mismatch"):
                    rebuild_package(rebuilt, root, action["members"])
                self.assertEqual(rebuilt.read_bytes(), previous)

    def test_meta_round_trip_with_category_id_collision(self):
        raw = b'[General]\r\ncategory="7,2"\r\ncomments="Original, comment"\r\n[Other]\r\ncategory=7\r\n'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            meta = root / "meta.ini"
            meta.write_bytes(raw)
            catalog = {7: "Immersion", 2: "Bugfix"}
            saved = export_metadata(root, catalog)
            self.assertEqual(restore_metadata(saved, root, catalog), [])
            self.assertEqual(meta.read_bytes(), raw)
            self.assertEqual(restore_metadata(saved, root, {7: "Other", 8: "Immersion", 9: "Bugfix"}), [])
            self.assertEqual(meta.read_bytes(), raw.replace(b'"7,2"', b'"8,9"'))
            self.assertEqual(restore_metadata(saved, root, {}), ["Immersion", "Bugfix"])
