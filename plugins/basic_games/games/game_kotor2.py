import logging
import sys
from pathlib import Path

_plugin_file = Path(__file__).resolve()
_plugin_dir = _plugin_file.parent
_plugin_dir_str = str(_plugin_dir)
_shared_dir = _plugin_dir / "kotor"
_shared_dir_str = str(_shared_dir)
_plugin_dir_added = False
if _plugin_dir_str not in sys.path:
    sys.path.insert(0, _plugin_dir_str)
    _plugin_dir_added = True
_shared_dir_added = False
if _shared_dir_str not in sys.path:
    sys.path.insert(0, _shared_dir_str)
    _shared_dir_added = True

import mobase

from basic_games.basic_game import BasicGame
from import_probe import KOTOR2_IMPORT_PROBE
from shared_game import KotorGameMixin, KotorModDataCheckerBase

logger = logging.getLogger("mobase")
logger.info(
    f"[KOTOR2] Plugin loaded from {_plugin_file} "
    f"(path setup: plugin={_plugin_dir_added}, shared={_shared_dir_added}; import probe={KOTOR2_IMPORT_PROBE})."
)

class Kotor2ModDataChecker(KotorModDataCheckerBase):
    pass


class StarWarsKotor2Game(KotorGameMixin, BasicGame, mobase.IPluginFileMapper):

    _data_checker = Kotor2ModDataChecker
    Name = "STAR WARS Knights of the Old Republic II The Sith Lords"
    Author = "J"
    Version = "2.4.0"

    GameName = Name
    GameShortName = "kotor2"
    GameNexusName = "kotor2"
    GameNexusId = 198
    GameSteamId = 208580
    GameGogId = 1421404581
    GameBinary = "swkotor2.exe"
    GameDataPath = "%GAME_PATH%"
    _logger = logger
    _log_prefix = "KOTOR2"
    _workshop_app_id = "208580"
    _workshop_game_name = "KOTOR II"
    _workshop_warning_text = (
        "Steam Workshop content detected for KOTOR II. Workshop mods are unsupported in Mod Orgainizer 2."
    )


    def iniFiles(self):
        return [self.gameDirectory().absoluteFilePath("swkotor2.ini")]


    def executables(self):
        self._log_platform_once()
        exe_path = self.gameDirectory().absoluteFilePath(self.binaryName())
        logger.info(f"[KOTOR2 Plugin] registering executables: {exe_path}")
        return [
            mobase.ExecutableInfo("KOTOR2", exe_path),
            *self._kpm_executables(exe_path),
        ]


def createPlugin() -> mobase.IPluginGame:
    return StarWarsKotor2Game()
