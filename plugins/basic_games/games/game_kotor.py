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
    f"[KOTOR] Plugin loaded from {_plugin_file} "
    f"(path setup: plugin={_plugin_dir_added}, shared={_shared_dir_added}; import probe={KOTOR2_IMPORT_PROBE})."
)


class KotorModDataChecker(KotorModDataCheckerBase):
    pass



class StarWarsKotorGame(KotorGameMixin, BasicGame, mobase.IPluginFileMapper):

    _data_checker = KotorModDataChecker
    Name = "STAR WARS Knights of the Old Republic"
    Author = "J"
    Version = "2.4.0"

    GameName = Name
    GameShortName = "kotor"
    GameNexusName = "kotor"
    GameNexusId = 89
    GameSteamId = 32370
    GameGogId = 1421404580
    GameBinary = "swkotor.exe"
    GameDataPath = "%GAME_PATH%"
    _logger = logger
    _log_prefix = "KOTOR"
    _workshop_app_id = "32370"
    _workshop_game_name = "KOTOR"
    _workshop_warning_text = (
        "Steam Workshop content detected for KOTOR. Workshop mods are unsupported in Mod Organizer 2."
    )


    def iniFiles(self):
        return [self.gameDirectory().absoluteFilePath("swkotor.ini")]


    def executables(self):
        self._log_platform_once()
        exe_path = self.gameDirectory().absoluteFilePath(self.binaryName())
        logger.info(f"[KOTOR Plugin] registering executables: {exe_path}")
        return [
            mobase.ExecutableInfo("KOTOR", exe_path),
            *self._kpm_executables(exe_path),
        ]


def createPlugin() -> mobase.IPluginGame:
    return StarWarsKotorGame()
