import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/basic_games/games/kotor"))
from patcher_entries import output_name, collect_patch_entries, discover_packages
from vogga_packer.repacker import Option, add_only_conflicts, expand_package, package_names, recipe_metadata, recipe_options, split_recipe


class RepackerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sources = {}
        self.package = self.root / "mods/Test/Test.patchdata"
        self.package.parent.mkdir(parents=True)

    def file(self, name, text):
        path = self.root / "source" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("cp1252"))
        self.sources[name] = path

    def test_unreadable_enabled_package_stops_build(self):
        self.package.write_bytes(b"incomplete package")
        with self.assertRaisesRegex(ValueError, "Test.patchdata"):
            collect_patch_entries(self.package.parents[1], ["Test"], {"Test": True}, require_single=True)

    def test_package_names_and_metadata_survive_rename(self):
        self.file("changes.ini", "[Settings]\nWindowCaption=K1 Ported Alien VO Replacements\n"
                  "[GFFList]\nFile0=test.utc\n")
        self.file("test.utc", "example")
        main = Option("Main Mod Installation", "changes.ini", "1 - Main")
        compat = Option("Community Patch Compatibility", "changes.ini", "2 - K1CP Patch")
        metadata = [recipe_metadata(self.sources, option, "Fallback", "tslpatchdata") for option in (main, compat)]
        first, second = metadata
        self.assertEqual(package_names(metadata), {first.recipe_id: "pavor-main.patchdata",
                                                  second.recipe_id: "pavor-k1cp.patchdata"})
        collision = recipe_metadata(self.sources, main, "Fallback", "other/tslpatchdata")
        self.assertEqual(len(set(package_names([first, collision]).values())), 2)
        split_recipe(self.sources, main, self.package, first)
        mods = self.package.parents[1]
        generated = output_name("Test", "renamed.patchdata")
        order = ["Test", "Other", generated]
        def discover():
            return discover_packages(mods, order, {"Test": True})[0]
        before = discover()
        self.package.rename(self.package.with_name("renamed.patchdata"))
        after = discover()
        self.assertEqual(after.key, before.key)
        self.assertEqual(after.option_name, "Main Mod Installation")
        entries = collect_patch_entries(mods, order, {"Test": True})
        self.assertEqual(entries[0].priority, 2)
        self.assertEqual("[PATCHED] Test - renamed.patchdata", generated)

    def test_long_output_names_keep_distinct_sources_and_package_extension(self):
        source = "A" * 40
        filename = "example.patchdata"
        name = output_name(source, filename)
        self.assertIn(source[:24], name)
        self.assertTrue(name.endswith(" - " + filename))
        self.assertNotEqual(name, output_name(source + "B", filename))
        self.assertLessEqual(len(output_name(source, "a" * 140 + ".patchdata")), 90)

    def test_namespaced_loose_only(self):
        self.file("namespaces.ini", "[Namespaces]\nNamespace0=Red\nNamespace1=Blue\n"
                  "[Red]\nDataPath=red\nIniName=choice.ini\n[Blue]\nIniName=absent.ini\n")
        self.file("red/choice.ini", "[InstallList]\ninstall_folder0=Override\n[install_folder0]\n"
                  "!SourceFolder=assets\nFile0=first.tga\nReplace1=second.tga\n"
                  "[second.tga]\n!SourceFile=alt.tga\n!SaveAs=final.tga\n")
        self.file("red/assets/first.tga", "first")
        self.file("red/assets/alt.tga", "second")
        red, blue = recipe_options(self.sources)
        self.assertFalse(blue.available)
        result = {a.destination: a.source for a in split_recipe(self.sources, red, self.package)}
        self.assertEqual({name: path.read_bytes() for name, path in result.items()},
                         {"Override/first.tga": b"first", "Override/final.tga": b"second"})
        self.assertFalse(self.package.exists())

    def test_install_folder_key_adds_module_and_preserves_gff_edit(self):
        self.file("changes.ini", "[InstallList]\ninstall_folder0=modules\n"
                  "[install_folder0]\ninstall_folder0=tar_m02aa.mod\n"
                  "[GFFList]\nFile0=n_bith001.utc\n[n_bith001.utc]\n"
                  "!Destination=modules\\tar_m02aa.mod\nFirstName(strref)=5581\n")
        self.file("tar_m02aa.mod", "module")
        self.file("n_bith001.utc", "template")
        assets = split_recipe(self.sources, recipe_options(self.sources)[0], self.package)
        self.assertEqual([(a.destination, a.replace) for a in assets], [("modules/tar_m02aa.mod", False)])
        with ZipFile(self.package) as archive:
            self.assertNotIn("tar_m02aa.mod", archive.namelist())
            self.assertIn("n_bith001.utc", archive.namelist())
            recipe = archive.read("changes.ini")
            self.assertNotIn(b"install_folder0=", recipe)
            self.assertIn(b"FirstName(strref)=5581", recipe)

    def test_mixed_round_trip(self):
        self.file("changes.ini", "[Settings]\nWindowCaption=Test\n[InstallList]\n"
                  "install_folder0=Override\n[install_folder0]\nFile0=asset.tga\n"
                  "Replace1=guard.utc\n[guard.utc]\n!Destination=Modules\\area.mod\n"
                  "[GFFList]\nFile0=guard.utc\n")
        self.file("asset.tga", "asset")
        self.file("guard.utc", "template")
        split_recipe(self.sources, recipe_options(self.sources)[0], self.package)
        with ZipFile(self.package) as archive:
            self.assertEqual(set(archive.namelist()), {"changes.ini", "guard.utc"})
            recipe = archive.read("changes.ini")
            self.assertNotIn(b"File0=asset.tga", recipe)
            self.assertIn(b"Replace1=guard.utc", recipe)
        entries = collect_patch_entries(self.package.parents[1], ["Test"], {"Test": True})
        self.assertEqual(len(entries), 1)
        self.assertEqual(collect_patch_entries(self.package.parents[1], ["Test"], {"Test": False}), [])
        self.assertIn(r"modules\area.mod::guard.utc", entries[0].files.split("; "))
        self.assertEqual((expand_package(self.package) / "guard.utc").read_bytes(), b"template")

    def test_shared_source_and_script_includes(self):
        self.file("changes.ini", "[InstallList]\nfolder=Override\n[folder]\nFile0=guard.utc\n"
                  "[GFFList]\nFile0=guard.utc\n[CompileList]\nFile0=test.nss\n")
        for name in ("guard.utc", "test.nss", "include.nss"):
            self.file(name, name)
        assets = [a.destination for a in split_recipe(self.sources, recipe_options(self.sources)[0], self.package)]
        self.assertIn("Override/guard.utc", assets)
        with ZipFile(self.package) as archive:
            self.assertEqual(set(archive.namelist()), {"changes.ini", "guard.utc", "test.nss", "include.nss"})

    def test_add_only_conflicts_use_final_path_and_all_providers(self):
        self.file("changes.ini", "[InstallList]\nfolder=Override\n[folder]\n"
                  "File0=a.utc\nFile1=b.utc\nReplace2=c.utc\nReplace3=d.utc\n"
                  "[a.utc]\n!SaveAs=renamed.utc\n[b.utc]\n!ReplaceFile=1\n"
                  "[c.utc]\n!ReplaceFile=0\n!Destination=Extras\n")
        for name in ("a.utc", "b.utc", "c.utc", "d.utc"):
            self.file(name, "test")
        assets = split_recipe(self.sources, recipe_options(self.sources)[0], self.package)
        providers = []
        for name in ("X", "Y"):
            folder = self.root / name
            providers.append((name, folder))
            (folder / "Override").mkdir(parents=True)
            for filename in ("RENAMED.utc", "b.utc", "c.utc", "d.utc"):
                (folder / "Override" / filename).touch()
        (folder / "Extras").mkdir()
        (folder / "Extras/c.utc").touch()
        self.assertEqual(add_only_conflicts(assets, providers),
                         {"Override/renamed.utc": ["X", "Y"], "Extras/c.utc": ["Y"]})

    def test_invalid_package_member(self):
        with ZipFile(self.package, "w") as archive:
            archive.writestr("../outside", "bad")
        with self.assertRaises(ValueError):
            expand_package(self.package)

    def test_package_order_follows_sources_and_enablement_is_profile_local(self):
        mods = self.package.parents[1]
        for path in (self.package, mods / "Second/Extra.patchdata", mods / "Second/Another.patchdata"):
            path.parent.mkdir(exist_ok=True)
            with ZipFile(path, "w") as archive:
                archive.writestr("changes.ini", "[Settings]\nWindowCaption=Package\n")
        legacy = mods / "Legacy/tslpatchdata"
        legacy.mkdir(parents=True)
        (legacy / "changes.ini").write_text("[Settings]\nWindowCaption=Legacy\n")
        mixed = mods / "Test/tslpatchdata"
        mixed.mkdir()
        (mixed / "changes.ini").write_text("[Settings]\nWindowCaption=Ignored\n")
        order = ["Legacy", "Test", "Second"]
        active = dict.fromkeys(order, True)
        (self.root / "patchdata_order.json").write_text(
            '[{"package":"Second/Another.patchdata","enabled":false}]')
        new = mods / "New/New.patchdata"
        new.parent.mkdir()
        new.write_bytes(self.package.read_bytes())
        active["New"] = True
        generated = output_name("Test", self.package.name)
        moved = [generated, "Second", "New", "Test", "Legacy"]
        visible = discover_packages(mods, moved, active)
        self.assertEqual([p.path for p in visible], [mods / "Second/Another.patchdata",
                         mods / "Second/Extra.patchdata", new, self.package])
        entries = collect_patch_entries(mods, moved, active)
        self.assertTrue(all(e.mod_name != "Legacy" for e in entries))
        run = [e for e in sorted(entries, key=lambda e: e.priority)]
        self.assertEqual([e.package for e in run], [self.package, mods / "Second/Another.patchdata",
                                                   mods / "Second/Extra.patchdata", new])
        with self.assertRaisesRegex(ValueError, "Second contains multiple"):
            collect_patch_entries(mods, moved, active, require_single=True)
        active["Second"] = False
        self.assertEqual([p.path for p in discover_packages(mods, moved, active)], [new, self.package])
        self.assertEqual([e.package for e in collect_patch_entries(mods, moved, active)],
                         [new, self.package])
