import os
import winreg
from pathlib import Path

import mobase
from PyQt6.QtCore import QCoreApplication, QDir, QSettings, Qt, QTimer
from PyQt6.QtWidgets import QMainWindow, QMessageBox, QTabWidget, QTreeView

from basic_games.basic_features import BasicGameSaveGameInfo, BasicLocalSavegames
from saves_tab import KotorSaveGame, parse_kotor_save_metadata
from info_tab import KotorInfoTab
from kpm import LAUNCHER
from kpm_tab import KpmTab, kpm_directory
from mod_data_checker import KotorModDataCheckerBase, KPM_CONFIG_DIRS
from patcher_controller import PatcherController
from patchdata_tab import PatchDataTab
from patcher_entries import LEGACY_OUTPUT_MARKER
from sync_tab import KotorSyncTab
from texture_tab import KotorTextureTab



class KotorGameMixin:
    _logger = None
    _log_prefix = "KOTOR"
    _workshop_app_id = ""
    _workshop_game_name = "KOTOR"
    _workshop_warning_text = ""

    def __init__(self):
        super().__init__()
        mobase.IPluginFileMapper.__init__(self)
        self._texture_tab = None
        self._patcher_controller = None
        self._sync_tab = None
        self._info_tab = None
        self._platform_logged = False

    def init(self, organizer: mobase.IOrganizer) -> bool:
        super().init(organizer)
        self._organizer = organizer

        self._register_feature(BasicLocalSavegames(self))
        self._register_feature(BasicGameSaveGameInfo(KotorSaveGame, parse_kotor_save_metadata))
        self._register_feature(self._data_checker())
        organizer.onUserInterfaceInitialized(self._init_custom_tabs_common)
        organizer.onAboutToRun(self._before_run)

        try:
            mg = self._organizer.managedGame()
            if mg and (mg == self or mg.gameName() == self.gameName()) and self.gameDirectory().exists():
                self._log_platform_once(force=True)
        except Exception:
            self._logger.info("[%s] Platform logging failed", self._log_prefix)

        if self._organizer.managedGame() and self._organizer.managedGame().gameName() == self.gameName():
            for d in self.game_directories():
                os.makedirs(d.absolutePath(), exist_ok=True)

        return True


    def listSaves(self, folder: QDir) -> list[mobase.ISaveGame]:
        saves = []
        root = Path(folder.absolutePath())
        for sub in root.iterdir():
            if sub.is_dir() and any(f.suffix == ".sav" for f in sub.iterdir()):
                saves.append(KotorSaveGame(sub))
        return saves


    @property
    def kpm_executable_title(self):
        return f"{self.gameShortName().upper()} + KPM"


    def _kpm_executables(self, game_exe):
        launcher = kpm_directory() / LAUNCHER
        if not launcher.is_file():
            return []
        entry = mobase.ExecutableInfo(self.kpm_executable_title, str(launcher))
        return [entry.withWorkingDirectory(str(launcher.parent))
                .withArgument(f'"{game_exe}"').withArgument("--patches")
                .withArgument(f'"{self.gameDirectory().absolutePath()}"')]


    def game_directories(self) -> list[QDir]:
        return [
            self.dataDirectory(),
            self.lipsDirectory(),
            self.modulesDirectory(),
            self.moviesDirectory(),
            self.overrideDirectory(),
            self.streamMusicDirectory(),
            self.streamSoundsDirectory(),
            self.streamWavesDirectory(),
            self.streamVoiceDirectory(),
            self.texturePacksDirectory(),
            self.savesDirectory(),
        ]


    def dataDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/Data")


    def lipsDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/Lips")


    def modulesDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/Modules")


    def moviesDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/Movies")


    def overrideDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/Override")


    def streamMusicDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/StreamMusic")


    def streamSoundsDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/StreamSounds")


    def streamWavesDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/StreamWaves")


    def streamVoiceDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/StreamVoice")


    def texturePacksDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/TexturePacks")


    def savesDirectory(self):
        return QDir(self.gameDirectory().absolutePath() + "/saves")


    def getModMappings(self) -> dict[str, list[str]]:
        return {
            "Data": [self.dataDirectory().absolutePath()],
            "Lips": [self.lipsDirectory().absolutePath()],
            "Modules": [self.modulesDirectory().absolutePath()],
            "Movies": [self.moviesDirectory().absolutePath()],
            "Override": [self.overrideDirectory().absolutePath()],
            "StreamMusic": [self.streamMusicDirectory().absolutePath()],
            "StreamSounds": [self.streamSoundsDirectory().absolutePath()],
            "StreamWaves": [self.streamWavesDirectory().absolutePath()],
            "StreamVoice": [self.streamVoiceDirectory().absolutePath()],
            "TexturePacks": [self.texturePacksDirectory().absolutePath()],
        }


    def _active_mod_paths(self):
        mods_root = Path(self._organizer.modsPath())
        modlist = self._organizer.modList().allModsByProfilePriority()

        for mod_name in modlist:
            if self._organizer.modList().state(mod_name) & mobase.ModState.ACTIVE:
                yield mods_root / mod_name


    def mappings(self) -> list[mobase.Mapping]:
        mappings = []
        game_path = Path(self.gameDirectory().absolutePath())

        for mod_path in self._active_mod_paths():
            if not mod_path.exists():
                continue
            for child in mod_path.iterdir():
                if child.name.casefold() in KPM_CONFIG_DIRS and child.is_dir():
                    mappings.append(mobase.Mapping(source=str(child), destination=str(game_path / child.name),
                                                   is_directory=True, create_target=False))
                    continue
                if child.name.lower() != "dialog.tlk" and child.suffix.lower() != ".kpatch":
                    continue
                mappings.append(
                    mobase.Mapping(
                        source=str(child),
                        destination=str(game_path / (child.name if child.suffix.lower() == ".kpatch" else "dialog.tlk")),
                        is_directory=False,
                        create_target=False,
                    )
                )

        return mappings


    def _before_run(self, _app) -> bool:
        self._log_platform_once()
        return self._confirm_texture_major_errors()


    def _log_platform_once(self, force: bool = False) -> bool:
        if self._platform_logged and not force:
            return True
        try:
            game_dir = self.gameDirectory()
            steam_root = self._detect_steam_root(Path(game_dir.absolutePath()))
            self._warn_if_workshop_present(steam_root)
            self._logger.info(
                f"[{self._log_prefix}] Steam detected:{self.is_steam()} "
                f"path:{game_dir.absolutePath()} steam_root:{steam_root}"
            )
            self._platform_logged = True
        except Exception as exc:
            self._logger.info(f"[{self._log_prefix}] Platform logging failed: {exc}")
        return True


    def _detect_steam_root(self, game_path: Path) -> str:
        try:
            parts = [part.lower() for part in game_path.parts]
            if "steamapps" in parts:
                idx = parts.index("steamapps")
                return str(Path(*game_path.parts[:idx]))
        except Exception:
            pass

        reg_paths = [
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        ]
        for hive, key, value in reg_paths:
            try:
                with winreg.OpenKeyEx(hive, key, 0, winreg.KEY_READ) as reg_key:
                    data, _ = winreg.QueryValueEx(reg_key, value)
                    if data:
                        return str(Path(str(data)))
            except FileNotFoundError:
                continue
            except Exception:
                continue

        return "unknown"


    def _warn_if_workshop_present(self, steam_root: str):
        if steam_root.lower() == "unknown":
            return

        workshop_path = Path(steam_root) / "steamapps" / "workshop" / "content" / self._workshop_app_id
        try:
            if workshop_path.exists() and any(workshop_path.iterdir()):
                self._logger.warning(f"[{self._log_prefix}] Steam Workshop content detected")
                try:
                    QTimer.singleShot(
                        2000,
                        lambda: QMessageBox.warning(
                            None,
                            self._workshop_game_name,
                            self._workshop_warning_text,
                        ),
                    )
                except Exception:
                    pass
        except Exception as exc:
            self._logger.debug(f"[{self._log_prefix}] Workshop check failed: {exc}")


    def _confirm_texture_major_errors(self) -> bool:
        try:
            if self._texture_tab is not None:
                major_errors = self._texture_tab.major_error_count()
            else:
                major_errors = KotorTextureTab.count_major_errors_for_game(self)
        except Exception as exc:
            self._logger.info(f"[{self._log_prefix}] Texture warning check failed: {exc}")
            return True

        if major_errors <= 0:
            return True

        self._logger.warning(f"[{self._log_prefix}] Major texture conflicts detected: {major_errors}")
        try:
            result = QMessageBox.warning(
                None,
                self._workshop_game_name,
                (
                    f"{major_errors} major texture conflict(s) are active.\n\n"
                    "Major texture conflicts usually mean a visible TPC texture and TXI file share the same base name. "
                    "These conflicts can cause the game to crash. "
                    "Review the Textures tab before launching if you want to fix them.\n\n"
                    "Launch anyway?"
                ),
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            return result != QMessageBox.StandardButton.Cancel
        except Exception as exc:
            self._logger.debug(f"[{self._log_prefix}] Texture warning dialog failed: {exc}")
            return True


    def _init_custom_tabs_common(self, main_window: QMainWindow):
        if self._organizer.managedGame() != self:
            return

        if not self._organizer.persistent(self.name(), "notesColumnInitialized", False):
            mod_list = main_window.findChild(QTreeView, "modList")
            if mod_list is not None and mod_list.model() is not None:
                model = mod_list.model()
                notes_label = QCoreApplication.translate("ModList", "Notes")
                for column in range(model.columnCount()):
                    if model.headerData(column, Qt.Orientation.Horizontal) == notes_label:
                        mod_list.showColumn(column)
                        self._organizer.setPersistent(self.name(), "notesColumnInitialized", True)
                        break

        manager = self._organizer.instanceManager()
        if manager.currentInstance().isPortable():
            instance_dir = Path(QCoreApplication.applicationDirPath())
        else:
            instance_dir = next((Path(d.absolutePath()) for d in manager.globalInstancePaths()
                                 if d.dirName().casefold() == self._organizer.instanceName().casefold()), None)
        ini = instance_dir / "ModOrganizer.ini" if instance_dir else None
        if ini and ini.is_file():
            settings = QSettings(str(ini), QSettings.Format.IniFormat)
            key = "Settings/skip_file_suffixes"
            suffixes = settings.value(key, [".mohidden"])
            if isinstance(suffixes, str):
                suffixes = [suffixes] if suffixes else []
            required = [".patchdata", LEGACY_OUTPUT_MARKER, ".json.mohidden"]
            additions = [s for s in required if not any(s.endswith(v.casefold()) for v in suffixes if v)]
            if additions:
                settings.setValue(key, suffixes + additions)
                settings.sync()
                if settings.status() == QSettings.Status.AccessError:
                    self._logger.warning("Could not save KOTOR patch file exclusions in %s", ini)
        else:
            self._logger.warning("Could not locate the MO2 instance INI for KOTOR patch file exclusions")

        tab_widget: QTabWidget | None = main_window.findChild(QTabWidget, "tabWidget")
        if not tab_widget:
            return

        data_index = None
        saves_index = None
        textures_index = None
        for i in range(tab_widget.count()):
            text = tab_widget.tabText(i).lower()
            if text == "data":
                data_index = i
            if text == "saves":
                saves_index = i
            if text == "textures":
                textures_index = i

        insert_index = tab_widget.count()
        if data_index is not None:
            insert_index = data_index + 1
        elif saves_index is not None:
            insert_index = saves_index

        if textures_index is None:
            self._texture_tab = KotorTextureTab(main_window, self._organizer, self)
            tab_widget.insertTab(insert_index, self._texture_tab, "Textures")
            textures_index = insert_index

        if self._patcher_controller is None:
            self._patcher_controller = PatcherController(main_window, self._organizer, self)
            self._patcher_controller.hide()

        package_index = next((i for i in range(tab_widget.count())
                              if tab_widget.tabText(i) == "Patch Data"), None)
        if package_index is None:
            self._patchdata_tab = PatchDataTab(main_window, self._organizer, self._patcher_controller)
            package_index = tab_widget.insertTab(textures_index + 1, self._patchdata_tab, "Patch Data")

        sync_index = None
        for i in range(tab_widget.count()):
            if tab_widget.tabText(i).lower() == "sync":
                sync_index = i
                break
        if sync_index is None:
            self._sync_tab = KotorSyncTab(main_window, self._organizer, self)
            tab_widget.insertTab(package_index + 1, self._sync_tab, "Sync")
            sync_index = package_index + 1

        info_index = None
        for i in range(tab_widget.count()):
            if tab_widget.tabText(i).lower() == "info":
                info_index = i
                break
        if info_index is None:
            self._info_tab = KotorInfoTab(main_window, self._organizer, self)
            tab_widget.insertTab(sync_index + 1, self._info_tab, "Info")
        if not any(tab_widget.tabText(i) == "KPM" for i in range(tab_widget.count())):
            self._kpm_tab = KpmTab(main_window, self._organizer, self, self._patcher_controller.highlight_mo2_mods)
            tab_widget.insertTab(package_index + 1, self._kpm_tab, "KPM")
