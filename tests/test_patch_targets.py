import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/basic_games/games/kotor"))
from patch_targets import patch_changes


class PatchTargetTests(unittest.TestCase):
    def test_edits_resolve_fields_and_cells_for_the_destination_file(self):
        recipe = r"""
[GFFList]
File0=source.git
[source.git]
!Filename=area.git
Creature List\2\XPosition=276.5
AddField0=new_door
[new_door]
Path=Door List
FieldType=Struct
AddField0=door_tag
[door_tag]
FieldType=ExoString
Label=Tag
Value=BridgeDoor
[2DAList]
Table0=appearance.2da
[appearance.2da]
ChangeRow0=soldier
[soldier]
RowIndex=261
texa=2DAMEMORY1
[TLKList]
Replace0=append.tlk
[append.tlk]
25859=27
[SSFList]
File0=test.ssf
[test.ssf]
Battlecry 1=StrRef12
[HACKList]
File0=test.ncs
[test.ncs]
0x20=u16:42
"""
        files = {path[-1]: list(edits) for path, _, edits in patch_changes(recipe)}
        self.assertIn((("Creature List", "2", "XPosition"), "276.5"), files["area.git"])
        self.assertIn((("Door List", "New Struct (AddField0)", "Tag"), "BridgeDoor"), files["area.git"])
        self.assertIn((("ChangeRow0 (row index 261)", "texa"), "2DAMEMORY1"), files["appearance.2da"])
        self.assertEqual(files["dialog.tlk"], [(("String 25859",), "append.tlk entry 27")])
        self.assertEqual(files["test.ssf"], [(("Battlecry 1",), "StrRef12")])
        self.assertEqual(files["test.ncs"], [(("Byte offset 0x20",), "u16:42")])

    def test_destination_tree_uses_output_paths(self):
        recipe = r"""
[InstallList]
install_folder0=Modules\first.mod
[install_folder0]
File0=guard.utc
Replace1=voice.dlg
[GFFList]
File0=second_guard.utc
[second_guard.utc]
!Destination=Modules\second.mod
!Filename=guard.utc
[CompileList]
File0=hello.nss
[2DAList]
Table0=appearance.2da
[TLKList]
StrRef0=0
"""
        self.assertEqual({(path, action) for path, action, edits in patch_changes(recipe)}, {
            (("Modules", "first.mod", "guard.utc"), "Add if missing"),
            (("Modules", "first.mod", "voice.dlg"), "Replace or add"),
            (("Modules", "second.mod", "guard.utc"), "Edit fields"),
            (("Override", "hello.ncs"), "Compile script"),
            (("Override", "appearance.2da"), "Edit table"),
            (("dialog.tlk",), "Edit talk table"),
        })
