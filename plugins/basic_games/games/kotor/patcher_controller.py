import json
import logging
import os
import queue
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import mobase
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QApplication, QWidget
from patcher_entries import PatchEntry as _PatcherEntry
from patcher_entries import collect_patch_entries, write_patch_order_entries
from patcher_entries import existing_output_marker, is_output_marker, output_name, write_output_marker
from patch_workspace import PatchWorkspace
from mod_list_indicators import ModListIndicators
from patch_targets import patch_changes
from vogga_packer.repacker import expand_package
from ui_theme import refresh_mo2

logger = logging.getLogger("mobase")
PATCHER_MOD_BASE_NAME = "[ PATCHER FILES ]"
PATCHER_CATEGORY_NAME = "[ PATCHER ]"

from mod_list_delegates import _ModListContainsFileDelegate, _ModListScrollbarMarkerOverlay
from patcher_dialogs import _PatcherRunnerDialog



class PatcherController(QWidget):

    def __init__(self, parent: QWidget | None, organizer: mobase.IOrganizer, game):
        super().__init__(parent)
        self._organizer = organizer
        self._game = game
        self._stop_patcher_requested = False
        self._building = False
        self._current_patcher_process: subprocess.Popen[str] | None = None
        self._runner_dialog: _PatcherRunnerDialog | None = None
        self._runner_log_text = ""
        self._mod_highlight_warning_logged = False
        self._mod_list_highlight_delegate: _ModListContainsFileDelegate | None = None
        self._mod_list_scrollbar_marker: _ModListScrollbarMarkerOverlay | None = None
        self.mod_indicators = ModListIndicators(self, organizer, game)
        self.mod_indicators.updated.connect(self._update_mod_indicators)
        mod_list_view = self.window().findChild(QWidget, "modList")
        if mod_list_view is not None and mod_list_view.model() is not None:
            mod_list_view.model().modelReset.connect(self.mod_indicators.refresh)
        self.mod_indicators.refresh()
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self._refresh_now)

        organizer.onProfileChanged(lambda a, b: self.schedule_refresh())
        organizer.modList().onModInstalled(lambda mod: self.schedule_refresh())
        organizer.modList().onModMoved(lambda *_: self.schedule_refresh())
        organizer.modList().onModRemoved(lambda mod: self.schedule_refresh())
        organizer.modList().onModStateChanged(self._source_states_changed)

        self.schedule_refresh(immediate=True)


    def _profile_mod_order(self) -> list[str]:
        return list(self._organizer.modList().allModsByProfilePriority())


    def _current_profile_name(self) -> str:
        profile_name = Path(self._organizer.profilePath()).name.strip()
        profile_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", profile_name)
        profile_name = re.sub(r"\s+", " ", profile_name).strip(" .")
        return profile_name or "Default"


    def _patcher_mod_name(self) -> str:
        return f"{PATCHER_MOD_BASE_NAME} {self._current_profile_name()}"


    def _mo2_mod_display_name(self, mod_name: str) -> str:
        try:
            display_name = str(self._organizer.modList().displayName(mod_name) or "").strip()
            if display_name:
                return display_name
        except Exception:
            pass
        return mod_name


    def _mod_list_delegate(self, widget):
        delegate = widget.itemDelegate()
        if not isinstance(delegate, _ModListContainsFileDelegate):
            delegate = _ModListContainsFileDelegate(delegate, widget)
            widget.setItemDelegate(delegate)
        self._mod_list_highlight_delegate = delegate
        return delegate

    def _update_mod_indicators(self, indicators):
        widget = self.window().findChild(QWidget, "modList")
        if widget is not None:
            self._mod_list_delegate(widget).indicators = {
                self._mo2_mod_display_name(name): badges for name, badges in indicators.items()
            }
            widget.viewport().update()

    def highlight_mo2_mods(self, *mod_names):
        if not mod_names and self._mod_list_highlight_delegate is None:
            return
        mod_list_widget = self.window().findChild(QWidget, "modList")
        if mod_list_widget is None:
            return

        try:
            self._mod_list_delegate(mod_list_widget)

            scroll_bar = mod_list_widget.verticalScrollBar()
            if self._mod_list_scrollbar_marker is None or self._mod_list_scrollbar_marker.parent() is not scroll_bar:
                self._mod_list_scrollbar_marker = _ModListScrollbarMarkerOverlay(mod_list_widget, scroll_bar)

            names = frozenset(self._mo2_mod_display_name(name) for name in mod_names)
            self._mod_list_highlight_delegate.set_highlighted_mods(names)
            self._mod_list_scrollbar_marker.set_highlighted_mods(names)
        except Exception as ex:
            if not self._mod_highlight_warning_logged:
                self._mod_highlight_warning_logged = True
                logger.debug(f"Unable to highlight MO2 mod list entries for {mod_names}: {ex}")


    def _collect_patch_entries(self, *, require_single=False) -> list[_PatcherEntry]:
        mods_root = Path(self._organizer.modsPath())
        order = self._profile_mod_order()
        mod_list = self._organizer.modList()
        active_state = {
            mod_name: bool(mod_list.state(mod_name) & mobase.ModState.ACTIVE)
            for mod_name in order
        }
        entries = collect_patch_entries(mods_root, order, active_state, require_single=require_single)
        if self._game.gameShortName().lower() == "kotor2":
            self._ensure_patcher_category(entries)
        return entries


    def _ensure_patcher_category(self, entries: list[_PatcherEntry]) -> None:
        mod_list = self._organizer.modList()
        for mod_name in sorted({entry.mod_name for entry in entries}):
            try:
                mod = mod_list.getMod(mod_name)
                if mod is None:
                    continue
                categories = {str(category) for category in mod.categories()}
                if PATCHER_CATEGORY_NAME not in categories:
                    mod.addCategory(PATCHER_CATEGORY_NAME)
            except Exception as exc:
                logger.warning(f"[KOTOR] Failed to assign patcher category to {mod_name}: {exc}")


    @staticmethod
    def _split_semicolon_list(value: str) -> list[str]:
        return [part.strip() for part in value.split(";") if part.strip()]


    @staticmethod
    def _normalize_relpath(value: str) -> str:
        return value.strip().strip("\\/").replace("/", "\\").lower()


    def _entry_vfs_targets(self, entry: _PatcherEntry) -> set[str]:
        targets: set[str] = set()
        required_targets = {
            self._normalize_relpath(required)
            for required in self._split_semicolon_list(entry.required)
        }

        ini = expand_package(entry.package) / "changes.ini"
        try:
            text = ini.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = ini.read_text(encoding="cp1252", errors="replace")
        for parts, _, _ in patch_changes(text):
            if not parts or parts[0].startswith("["):
                continue
            for i, part in enumerate(parts):
                if Path(part).suffix.lower() in {".mod", ".rim", ".erf"}:
                    parts = parts[:i + 1]
                    break
            targets.add(self._normalize_relpath(str(Path(*parts))))
        return targets | required_targets

    def _resolve_vfs_file(self, target: str, active_mods) -> tuple[Path | None, str, str]:
        normalized = self._normalize_relpath(target)
        if not normalized:
            return None, "", "target='' -> not found"

        parts = [part for part in normalized.split("\\") if part]
        if not parts:
            return None, normalized, f"target='{normalized}' -> not found"

        trace = [f"target='{normalized}'"]
        if Path(normalized).anchor or ".." in parts:
            raise ValueError(f"Invalid patch target: {target}")
        for mod_path in active_mods:
            if len(parts) == 1:
                direct_candidate = mod_path / parts[0]
                if direct_candidate.exists() and direct_candidate.is_file():
                    trace.append(f"resolved in active mod: {direct_candidate}")
                    return direct_candidate, normalized, "\n".join(trace)

                for root_name in self._game.getModMappings().keys():
                    candidate = mod_path / root_name / parts[0]
                    if candidate.exists() and candidate.is_file():
                        resolved = self._normalize_relpath(f"{root_name}\\{parts[0]}")
                        trace.append(f"resolved in active mod root '{root_name}': {candidate}")
                        return candidate, resolved, "\n".join(trace)
            else:
                candidate = mod_path.joinpath(*parts)
                if candidate.exists() and candidate.is_file():
                    trace.append(f"resolved in active mod: {candidate}")
                    return candidate, normalized, "\n".join(trace)

        game_roots = {key.lower(): Path(path_list[0]) for key, path_list in self._game.getModMappings().items() if path_list}
        if len(parts) > 1 and parts[0].lower() in game_roots:
            game_candidate = game_roots[parts[0].lower()].joinpath(*parts[1:])
            if game_candidate.exists() and game_candidate.is_file():
                trace.append(f"resolved in mapped game root '{parts[0].lower()}': {game_candidate}")
                return game_candidate, normalized, "\n".join(trace)

        if len(parts) == 1:
            dialog_path = Path(self._game.gameDirectory().absolutePath()) / parts[0]
            if dialog_path.exists() and dialog_path.is_file():
                trace.append(f"resolved in game dir: {dialog_path}")
                return dialog_path, normalized, "\n".join(trace)

            for root_name, root_path in game_roots.items():
                game_candidate = root_path / parts[0]
                if game_candidate.exists() and game_candidate.is_file():
                    resolved = self._normalize_relpath(f"{root_name}\\{parts[0]}")
                    trace.append(f"resolved in mapped game root '{root_name}': {game_candidate}")
                    return game_candidate, resolved, "\n".join(trace)

        trace.append("not found in active mods or mapped game roots")
        return None, normalized, "\n".join(trace)


    def _clear_patcher_mod_dir(self, patcher_dir: Path):
        patcher_dir.mkdir(parents=True, exist_ok=True)
        for child in patcher_dir.iterdir():
            if child.name.lower() == "meta.ini" or is_output_marker(child.name.lower()):
                continue
            if child.is_dir():
                self._remove_tree(child)
            else:
                try:
                    os.chmod(child, stat.S_IWRITE)
                    child.unlink()
                except FileNotFoundError:
                    pass


    @staticmethod
    def _ensure_dummy_game_exes(patcher_dir: Path):
        dummy_bytes = bytes(range(256))
        for exe_name in ("swkotor2.exe", "swkotor.exe"):
            exe_path = patcher_dir / exe_name
            if exe_path.exists():
                continue
            exe_path.write_bytes(dummy_bytes)


    def _prepare_entry(self, entry, output_name, active_mods, workspace):
        targets = sorted(self._entry_vfs_targets(entry))
        copied = reused = 0
        log = []
        for target in targets:
            if self._stop_patcher_requested:
                return "Prepare stopped by user."
            source, relative, resolution = self._resolve_vfs_file(target, active_mods)
            if source is None:
                log.append(f"[MISS] {resolution}")
                module = Path(target)
                if module.parent == Path("modules") and module.suffix == ".mod":
                    companions = [module.with_suffix(".rim"), module.with_name(module.stem + "_s.rim")]
                    if self._game.gameShortName().lower() == "kotor2":
                        companions.append(module.with_name(module.stem + "_dlg.erf"))
                    targets.extend(str(path) for path in companions if str(path) not in targets)
                continue
            did_copy = workspace.seed(relative, source)
            copied += int(did_copy)
            reused += int(not did_copy)
            action = "COPY" if did_copy else "REUSE"
            log.append(f"[{action}] {resolution}\ncopy target='{relative}'")
        return "\n".join([f"Prepared {output_name}.", f"Targets processed: {len(targets)}",
                          f"Files copied: {copied}", f"Files reused: {reused}", "Resolution log:", *log])


    def _set_status_text(self, text: str):
        self._runner_log_text = text
        if self._runner_dialog is not None:
            self._runner_dialog.set_log_text(text)
        QApplication.processEvents()


    def _append_status_text(self, text: str):
        addition = f"\n\n{text}" if self._runner_log_text else text
        self._runner_log_text += addition
        if self._runner_dialog is not None:
            self._runner_dialog.append_log_text(addition)
        QApplication.processEvents()


    def _append_live_status_text(self, text: str):
        if not text:
            return
        self._runner_log_text += text
        if self._runner_dialog is not None:
            self._runner_dialog.append_log_text(text)


    def _run_holopatcher_process(self, cmd: list[str], output_callback=None) -> tuple[int, str]:
        output_queue: queue.Queue[str] = queue.Queue()
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        self._current_patcher_process = process

        def _read_output():
            if process.stdout is None:
                return
            try:
                for line in process.stdout:
                    output_queue.put(line)
            finally:
                process.stdout.close()

        reader = threading.Thread(target=_read_output, daemon=True)
        reader.start()
        output: list[str] = []

        try:
            while process.poll() is None or reader.is_alive() or not output_queue.empty():
                batch: list[str] = []
                for _ in range(500):
                    try:
                        text = output_queue.get_nowait()
                    except queue.Empty:
                        break
                    output.append(text)
                    batch.append(text)
                if batch and output_callback is not None:
                    output_callback("".join(batch))

                QApplication.processEvents()
                if self._stop_patcher_requested and process.poll() is None:
                    try:
                        process.terminate()
                    except Exception:
                        pass
                time.sleep(0.05)

            reader.join()
            return process.wait(), "".join(output)
        finally:
            self._current_patcher_process = None


    def _set_runner_busy(self, running: bool, status: str = "Running"):
        if self._runner_dialog is not None:
            self._runner_dialog.set_running(running, status)


    def _set_runner_activity(self, status: str):
        if self._runner_dialog is not None:
            self._runner_dialog.set_busy_status(status)


    def _get_runner_dialog(self):
        if self._runner_dialog is None:
            self._runner_dialog = _PatcherRunnerDialog(self, self)
            if self._runner_log_text:
                self._runner_dialog.set_log_text(self._runner_log_text)
        return self._runner_dialog


    def _open_runner_dialog(self):
        runner = self._get_runner_dialog()
        if not runner.isWindow():
            runner.window().showNormal()
            runner.window().raise_()
            return
        self._runner_dialog.show()
        self._runner_dialog.raise_()
        self._runner_dialog.activateWindow()
        runner.setFocus(Qt.FocusReason.OtherFocusReason)


    def _stop_patcher(self):
        self._stop_patcher_requested = True
        self._append_status_text("Stop requested.")
        if self._runner_dialog is not None:
            self._runner_dialog.set_running(True, "Stopping")
        process = self._current_patcher_process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except Exception:
                pass


    def _owned_outputs(self):
        root = Path(self._organizer.modsPath()).resolve()
        profile = Path(self._organizer.profilePath())
        for folder in root.glob("[[]PATCHED] *"):
            if folder.resolve().parent != root or folder.resolve() != folder:
                continue
            marker = existing_output_marker(folder)
            if marker.is_file():
                try:
                    owner = json.loads(marker.read_text(encoding="utf-8"))
                except (ValueError, OSError) as exc:
                    logger.warning("Skipping unreadable output marker %s: %s", marker, exc)
                    continue
                if (isinstance(owner, dict) and isinstance(owner.get("source"), str)
                        and isinstance(owner.get("patch"), str)
                        and (folder.name.casefold() == output_name(owner["source"], owner["patch"]).casefold()
                             or folder.name.casefold() == f"[patched] {owner['source']}".casefold()
                             or (owner.get("profile") == profile.name and folder.name.endswith(f" ({profile.name})")))):
                    yield folder, owner


    def _source_states_changed(self, changes):
        self.schedule_refresh()
        disabled = {name for name, state in changes.items()
                    if not state & mobase.ModState.ACTIVE and not name.startswith("[PATCHED] ")}
        if not disabled:
            return
        mods = self._organizer.modList()
        for folder, owner in self._owned_outputs():
            if owner.get("package") and owner["source"] in disabled and mods.state(folder.name) & mobase.ModState.ACTIVE:
                mods.setActive(folder.name, False)


    def _plan_outputs(self, entries):
        profile = Path(self._organizer.profilePath())
        root = Path(self._organizer.modsPath()).resolve()
        mods = self._organizer.modList()
        outputs = {}
        for entry in entries:
            name = output_name(entry.mod_name, entry.patch_name)
            path = root / name
            if path in outputs:
                raise ValueError(f"Two enabled recipes use the same output: {name}")
            outputs[path] = entry

        self._remove_obsolete_outputs(root, outputs)
        folders = [path for path in outputs if path.is_dir()]
        if any(mods.getMod(folder.name) is None for folder in folders):
            self._organizer.refresh()
        for folder in folders:
            mod = mods.getMod(folder.name)
            if mod is None or Path(mod.absolutePath()).resolve() != folder:
                raise RuntimeError(f"Could not identify generated mod {folder.name}")
            if mods.state(folder.name) & mobase.ModState.ACTIVE:
                mods.setActive(folder.name, False)
            self._clear_patcher_mod_dir(folder)
        for name in (self._patcher_mod_name(), PATCHER_MOD_BASE_NAME):
            if name in self._profile_mod_order() and mods.state(name) & mobase.ModState.ACTIVE:
                mods.setActive(name, False)

        placements = []
        created = False
        for path, entry in outputs.items():
            name = path.name
            owner = {"profile": profile.name, "source": entry.mod_name, "patch": entry.patch_name,
                     "package": True}
            if entry.metadata:
                owner.update(recipe_id=entry.metadata.recipe_id, short_choice=entry.metadata.short_choice)
            pending = False
            if not path.exists():
                mod = self._organizer.createMod(mobase.GuessedString(name))
                if mod is None or not path.is_dir():
                    raise RuntimeError(f"Could not create {name}")
                pending = created = True
            else:
                marker = existing_output_marker(path)
                if marker.is_file():
                    try:
                        previous = json.loads(marker.read_text(encoding="utf-8"))
                        pending = isinstance(previous, dict) and previous.get("positioned") is False
                        if (isinstance(previous, dict) and previous.get("source") == entry.mod_name
                                and previous.get("recipe_id", previous.get("patch")) == owner.get("recipe_id", owner["patch"])
                                and "last_run" in previous):
                            owner["last_run"] = previous["last_run"]
                    except (OSError, ValueError):
                        pass
            write_output_marker(path, dict(owner, positioned=not pending))
            if pending:
                placements.append((path, entry.mod_name, owner))
        # createMod writes the folder but the profile's mod indices require a refresh.
        if created or any(mods.priority(path.name) < 0 for path, _, _ in placements):
            self._organizer.refresh()
        for path in outputs:
            mod = mods.getMod(path.name)
            if mod is None:
                raise RuntimeError(f"MO2 could not find {path.name} after refresh")
            if "[PATCHED]" not in mod.categories():
                mod.addCategory("[PATCHED]")
        for path, anchor, owner in placements:
            current = mods.priority(path.name)
            anchor_priority = mods.priority(anchor)
            if min(current, anchor_priority) < 0:
                raise RuntimeError(f"MO2 could not find {path.name} or {anchor} after refresh")
            target = anchor_priority + int(current > anchor_priority)
            if current != target:
                mods.setPriority(path.name, target)
            if mods.priority(path.name) != mods.priority(anchor) + 1:
                raise RuntimeError(f"Could not position {path.name} after {anchor}")
            write_output_marker(path, dict(owner, positioned=True))
        return outputs

    def clean_up_outputs(self):
        if self._building:
            raise RuntimeError("Wait for the patch build to finish before cleaning up.")
        return self._remove_obsolete_outputs(Path(self._organizer.modsPath()).resolve(), ())

    def _remove_obsolete_outputs(self, root, keep):
        folders = [p for p in root.iterdir() if p.name.casefold().startswith("[patched]") and p.is_dir()]
        if any(folder.resolve() != folder for folder in folders):
            raise RuntimeError("Cannot clean linked [PATCHED] folders in the mods directory.")
        obsolete = [folder for folder in folders if folder not in keep]
        if obsolete:
            # Batch directory changes before refreshing MO2 so profile indices stay valid.
            try:
                for folder in obsolete:
                    self._remove_tree(folder)
            finally:
                self._organizer.refresh()
            self._append_status_text("\n".join(f"Removed {folder.name}" for folder in obsolete))
        return len(obsolete)


    @staticmethod
    def _safe_name(value: str) -> str:
        return re.sub(r"[^\w\-.]+", "_", value)


    @classmethod
    def _remove_tree_if_exists(cls, path: Path) -> None:
        if path.exists():
            cls._remove_tree(path)


    @staticmethod
    def _remove_tree(path: Path) -> None:
        def _retry_writeable(function, failed_path, exc_info):
            try:
                os.chmod(failed_path, stat.S_IWRITE)
                function(failed_path)
            except Exception:
                raise exc_info[1]

        shutil.rmtree(path, onerror=_retry_writeable)


    @staticmethod
    def _parse_install_log_summary(install_log_text: str) -> tuple[int, int, bool]:
        error_count = 0
        warning_count = 0

        match = re.search(
            r"installation is complete with\s+(\d+)\s+errors?\s+and\s+(\d+)\s+warnings?",
            install_log_text,
            flags=re.IGNORECASE,
        )
        if match:
            error_count = int(match.group(1))
            warning_count = int(match.group(2))

        counts = re.findall(r"(\d+)\s+warnings?,\s*(\d+)\s+errors?\b|warnings=(\d+)\s+errors=(\d+)",
                            install_log_text, re.IGNORECASE)
        if counts:
            warnings, errors, result_warnings, result_errors = counts[-1]
            warning_count = int(warnings or result_warnings)
            error_count = int(errors or result_errors)

        lower = install_log_text.lower()
        aborted = "installation was aborted with errors" in lower or "importerror:" in lower
        return error_count, warning_count, aborted


    def _stage_patch_for_run(self, entry, temp_root):
        source = expand_package(entry.package)
        temp_mod = temp_root / self._safe_name(f"{entry.mod_name}_{entry.patch_name}")
        temp_patch = temp_mod / "tslpatchdata"
        shutil.copytree(source, temp_patch)
        info_path = temp_patch / "info.rtf"
        if not info_path.exists():
            info_path.write_text(r"{\rtf1\ansi Patcher auto-generated info.rtf}", encoding="ascii")
        (temp_patch / "namespaces.ini").unlink(missing_ok=True)
        return temp_mod


    def _run_patcher(self):
        if self._building:
            return
        try:
            entries = self._collect_patch_entries(require_single=True)
        except ValueError as error:
            self._set_status_text(str(error))
            return str(error)
        enabled_entries = sorted(entries, key=lambda entry: entry.priority)

        exe_path = Path(__file__).resolve().parent / "HoloPatcher.exe"
        build_profile = self._organizer.profilePath()
        build_temp = None
        log_dir = Path(__file__).resolve().parent / "logs"

        if not exe_path.exists():
            self._set_status_text(f"HoloPatcher not found:\n{exe_path}")
            return f"HoloPatcher not found: {exe_path}"

        self._stop_patcher_requested = False
        self._building = True
        self._set_runner_busy(True, "Running")
        try:
            outputs = self._plan_outputs(enabled_entries)
            mods = self._organizer.modList()
            root = Path(self._organizer.modsPath())
            order = self._profile_mod_order()
            active = {name for name in order if mods.state(name) & mobase.ModState.ACTIVE}
            ordered = [root / name for name in order if root / name in outputs]
            if len(ordered) != len(outputs):
                raise RuntimeError("Generated mods missing from the current MO2 profile.")
            build_temp = tempfile.TemporaryDirectory(prefix="kotorganizer-build-")
            temp_root = Path(build_temp.name)
            log_dir.mkdir(parents=True, exist_ok=True)
            patcher_dir = temp_root / ".working-game"
            patcher_dir.mkdir()
            self._ensure_dummy_game_exes(patcher_dir)
            workspace = PatchWorkspace(patcher_dir)

            self._append_status_text("=== Patcher Run ===\n")
            failures = 0
            warning_count = 0
            error_count = 0
            warning_mods: list[str] = []
            error_mods: list[str] = []

            for index, output in enumerate(ordered, start=1):
                if self._organizer.profilePath() != build_profile:
                    raise RuntimeError("Profile changed during patch build.")
                entry = outputs[output]
                if self._stop_patcher_requested:
                    break
                label = f"{entry.mod_name} / {entry.patch_name}"
                self._set_runner_activity(f"Running {index}/{len(enabled_entries)}")
                self._append_status_text(f"[{index}/{len(enabled_entries)}] {label}")

                started = datetime.now(timezone.utc).isoformat(timespec="seconds")
                temp_mod = None
                live_output = raw_install_log = prepare_log = ""
                status_line = "STOPPED"
                try:
                    temp_mod = self._stage_patch_for_run(entry, temp_root)
                    inputs = [root / name for name in reversed(order[:order.index(output.name)]) if name in active]
                    temp_patch = temp_mod / "tslpatchdata"
                    cmd = [
                        str(exe_path),
                        "--install",
                        "--game-dir",
                        str(patcher_dir),
                        "--tslpatchdata",
                        str(temp_patch),
                        "--yes",
                        "--non-interactive",
                    ]
                    prepare_log = self._prepare_entry(entry, output.name, inputs, workspace)
                    workspace.finish_prepare()
                    self._append_status_text(prepare_log)
                    if self._stop_patcher_requested:
                        break
                    self._append_live_status_text("\n\nHoloPatcher live log:\n")
                    returncode, live_output = self._run_holopatcher_process(
                        cmd,
                        self._append_live_status_text,
                    )
                    install_log = temp_mod / "installlog.txt"
                    if install_log.exists():
                        shutil.copy2(install_log, log_dir / f"{self._safe_name(label)}.txt")
                        raw_install_log = install_log.read_text(encoding="utf-8", errors="ignore").strip()
                    patch_error_count, patch_warning_count, patch_aborted = self._parse_install_log_summary(
                        raw_install_log + "\n" + live_output)
                    if (returncode or patch_aborted) and not self._stop_patcher_requested:
                        patch_error_count = max(1, patch_error_count)
                    warning_count += patch_warning_count
                    error_count += patch_error_count
                    if patch_warning_count:
                        warning_mods.append(label)
                    if patch_error_count:
                        error_mods.append(label)
                    if raw_install_log and not live_output.strip():
                        self._append_live_status_text(f"\nHoloPatcher log:\n{raw_install_log}\n")
                    if self._stop_patcher_requested:
                        failures += 1
                        self._append_status_text("  STOPPED")
                        break
                    if patch_aborted or patch_error_count > 0:
                        failures += 1
                        status_line = "  FAILED: install log reported errors"
                    else:
                        if self._organizer.profilePath() != build_profile:
                            raise RuntimeError("Profile changed during patch build.")
                        workspace.publish(output)
                        if not mods.setActive(output.name, True):
                            raise RuntimeError(f"Could not activate {output.name}")
                        active.add(output.name)
                        status_line = "  SUCCESS"
                    self._append_status_text(status_line)
                    if failures:
                        break
                except Exception as exc:
                    status_line = f"ERROR: {exc}"
                    failures += 1
                    self._append_status_text(f"[{index}/{len(enabled_entries)}] {label}\n  ERROR: {exc}")
                    break
                finally:
                    self._current_patcher_process = None
                    if temp_mod is not None:
                        self._remove_tree_if_exists(temp_mod)
                    metadata = json.loads(existing_output_marker(output).read_text(encoding="utf-8"))
                    metadata["last_run"] = {
                        "started_at": started,
                        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "result": status_line.strip(),
                        "log": (raw_install_log or live_output or prepare_log).splitlines(),
                    }
                    write_output_marker(output, metadata)
                    output_mod = mods.getMod(output.name)
                    if output_mod is not None:
                        self._organizer.modDataChanged(output_mod)

            summary_lines = [f"Completed with {failures} failure(s).", ""]
            summary_lines.append(f"Total errors: {error_count}")
            if error_mods:
                summary_lines.append("Mods with errors:")
                summary_lines.extend(error_mods)
            else:
                summary_lines.append("Mods with errors: none")
            summary_lines.append("")
            summary_lines.append(f"Total warnings: {warning_count}")
            if warning_mods:
                summary_lines.append("Mods with warnings:")
                summary_lines.extend(warning_mods)
            else:
                summary_lines.append("Mods with warnings: none")
            self._append_status_text("\n".join(summary_lines))
            if self._stop_patcher_requested:
                logger.warning(
                    f"[KOTOR Patcher] Run stopped manually: {failures} failure(s), "
                    f"{error_count} error(s), {warning_count} warning(s)."
                )
                return "Patching stopped"
            elif failures:
                logger.warning(
                    f"[KOTOR Patcher] Run finished with {failures} failure(s), "
                    f"{error_count} error(s), and {warning_count} warning(s)."
                )
                return f"Patching finished with {failures} failure(s)"
            else:
                logger.info(
                    f"[KOTOR Patcher] Run succeeded: {len(enabled_entries)} patch(es), "
                    f"{error_count} error(s), {warning_count} warning(s)."
                )
        except Exception as exc:
            logger.exception("Patch build failed")
            self._append_status_text(f"Patch build failed: {exc}")
            return f"Patch build failed: {exc}"
        finally:
            self._building = False
            self._set_runner_busy(False)
            self._current_patcher_process = None
            if build_temp is not None:
                build_temp.cleanup()
            refresh_mo2(self._organizer, self)
            self.mod_indicators.refresh()
            self.schedule_refresh()


    def schedule_refresh(self, immediate: bool = False):
        if self._building:
            return
        self._refresh_timer.start(0 if immediate else 250)


    def refresh(self):
        self.schedule_refresh(immediate=True)


    def run_after_sync(self, progress_window):
        if self._building:
            raise RuntimeError("A patch build is already running.")
        runner = self._get_runner_dialog()
        parent, flags, size = runner.parentWidget(), runner.windowFlags(), runner.size()
        previous_log = self._runner_log_text
        runner.setParent(progress_window, Qt.WindowType.Widget)
        runner._run_patcher_btn.hide()
        progress_window.left_panel.addWidget(runner)
        progress_window.left_panel.setCurrentWidget(runner)
        runner.show()
        try:
            return self._run_patcher()
        finally:
            runner.hide()
            run_log = self._runner_log_text.removeprefix(previous_log).strip()
            if run_log:
                progress_window.log.appendPlainText(run_log)
            progress_window.left_panel.setCurrentWidget(progress_window.log)
            progress_window.left_panel.removeWidget(runner)
            runner.setParent(parent, flags)
            runner.resize(size)
            runner._run_patcher_btn.show()


    def _refresh_now(self):
        if self._building:
            return
        entries = sorted(self._collect_patch_entries(), key=lambda entry: entry.priority)
        write_patch_order_entries(Path(self._organizer.profilePath()) / "tslpatch_order.json", entries)
