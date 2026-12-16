"""Archive part selection for installation and loose-file repair."""
from collections import Counter
from pathlib import Path, PureWindowsPath

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QPainter, QPixmap
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QLabel,
                             QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                             QHBoxLayout, QPushButton, QSplitter, QVBoxLayout, QWidget)

from mod_data_checker import KPM_CONFIG_DIRS
from patch_targets import recipe_targets
from repacker import authored_text, read_ini, relative_name


def choice_details(folder, option, inis, loose):
    if option is None:
        return "\n".join(["Loose files", *sorted(loose[folder], key=str.casefold)])
    lines = []
    if option.description:
        lines.extend(["Option description", option.description, ""])
    recipe_path = f"TSLPatcher recipe: {folder}/{option.ini}"
    if not option.available:
        return "\n".join([*lines, recipe_path, "This recipe is missing from the archive."])
    sections, indexes, source_lines, _ = read_ini(inis[folder][option.ini])
    message = authored_text(indexes, source_lines, "settings", "confirmmessage")
    if message and message.casefold() != "n/a":
        lines.extend(["Install message", message, ""])
    lines.append(recipe_path)
    loose_files, edits = [], []
    for parts, action, _ in recipe_targets(sections, indexes, source_lines):
        target = "/".join(parts)
        is_copy = action in {"Replace or add", "Add if missing"}
        in_module = PureWindowsPath(*parts[:-1]).suffix.lower() in {".mod", ".rim", ".erf", ".sav"}
        group = loose_files if is_copy and not in_module else edits
        group.append(f"{target}  ({action})")
    for title, rows in [("Loose files", loose_files), (".patchdata instructions", edits)]:
        if rows:
            lines.extend(["", title, *rows])
    return "\n".join(lines).strip()


def option_dialog(parent, choices, inis, loose, readme_for, extract_file):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Vogga Packer" if extract_file else "Select Install Sources")
    layout = QVBoxLayout(dialog)
    loose_only = not inis
    kpm_labels = {label for label, files in loose.items()
                  if label.casefold().endswith(".kpatch") and PureWindowsPath(label).name in files}
    extras = kpm_labels | {label for label in loose if PureWindowsPath(label).name.casefold() in KPM_CONFIG_DIRS}
    mixed_extras = bool(extras) and not loose_only
    message = QLabel("Check the loose-file choices to install. Drag them into order. If two choices supply the same file, "
                     "the lower choice wins." if loose_only else
                     "Check the KPM patches or configuration folders to install. You can also check one other archive part. "
                     "Select a row to preview it." if mixed_extras else
                     "This archive uses TSLPatcher. Repacking installs loose files as ordinary MO2 files "
                     "so mod priority controls conflicts. Edits that need the patcher are saved in a "
                     ".patchdata package for the Patch Data tab.\n\n"
                     "Select one part to install. Install the archive again to choose another part.")
    message.setWordWrap(True)
    layout.addWidget(message)
    panes = QSplitter(Qt.Orientation.Horizontal)
    layout.addWidget(panes, 1)
    readme = QPlainTextEdit()
    readme.setReadOnly(True)
    readme.setPlaceholderText("No readme found for this selection.")
    left = QWidget()
    left_layout = QVBoxLayout(left)
    left_layout.setContentsMargins(0, 0, 0, 0)
    left_layout.addWidget(readme)
    open_readme = QPushButton("Open readme")
    open_readme.hide()
    open_readme.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(open_readme.property("path"))))
    left_layout.addWidget(open_readme)
    panes.addWidget(left)
    left.setVisible(readme_for is not None)
    right = QWidget()
    right_layout = QVBoxLayout(right)
    right_layout.setContentsMargins(0, 0, 0, 0)
    panes.addWidget(right)
    listing = QListWidget()
    listing.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    right_layout.addWidget(listing)
    if loose_only:
        listing.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        listing.setDefaultDropAction(Qt.DropAction.MoveAction)
        controls = QHBoxLayout()
        for label, state in [("Select All", Qt.CheckState.Checked), ("Clear All", Qt.CheckState.Unchecked)]:
            button = QPushButton(label)
            def set_checks(_checked, state=state):
                for row in range(listing.count()):
                    listing.item(row).setCheckState(state)
            button.clicked.connect(set_checks)
            controls.addWidget(button)
        right_layout.addLayout(controls)
        preview = QListWidget()
        right_layout.addWidget(preview, 2)
        def open_file(item):
            try:
                entry = loose[listing.currentItem().data(Qt.ItemDataRole.UserRole)][item.text()]
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(extract_file(entry)))):
                    raise OSError("No application could open the selected file.")
            except (RuntimeError, OSError) as error:
                QMessageBox.warning(dialog, "Open file", str(error))
        if extract_file is not None:
            preview.itemDoubleClicked.connect(open_file)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setPlaceholderText("Select a part to preview its contents.")
    right_layout.addWidget(details, 2)
    details.setVisible(not loose_only)
    panes.setSizes([520, 480])
    dialog.resize(1040, 620)
    basename_counts = Counter(PureWindowsPath(label).name.casefold() for label in kpm_labels)
    for label, _, option in choices:
        basename = PureWindowsPath(label).name
        text = basename if label in kpm_labels and basename_counts[basename.casefold()] == 1 else label
        item = QListWidgetItem(text, listing)
        item.setData(Qt.ItemDataRole.UserRole, label)
        if label in kpm_labels:
            item.setToolTip(label)
        if loose_only or mixed_extras:
            item.setCheckState(Qt.CheckState.Checked if len(choices) == 1 else Qt.CheckState.Unchecked)
        if option:
            item.setToolTip(option.description)
            if not option.available:
                item.setText(f"{label} (missing {option.ini})")
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    ok = buttons.button(QDialogButtonBox.StandardButton.Ok)

    def checked_folders():
        return [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())
                if listing.item(i).checkState() == Qt.CheckState.Checked]

    def update_selection():
        selected = listing.selectedItems()
        ok.setEnabled(bool(checked_folders() if loose_only or mixed_extras else selected))
        folder, option = ("", None)
        if selected:
            folder, option = (selected[0].data(Qt.ItemDataRole.UserRole), None) if loose_only else choices[listing.row(selected[0])][1:]
        open_readme.hide()
        if readme_for is not None:
            try:
                document = readme_for(relative_name(folder, option.folder) if option else folder)
                if isinstance(document, tuple):
                    filename, path = document
                    readme.setPlainText(filename)
                    open_readme.setProperty("path", str(path))
                    open_readme.show()
                else:
                    readme.setPlainText(document)
            except (RuntimeError, ValueError, OSError) as error:
                readme.setPlainText(f"Readme unavailable: {error}")
        if loose_only:
            preview.clear()
            preview.addItems(sorted(loose.get(folder, {}), key=str.casefold))
            return
        if not selected:
            details.clear()
            return
        try:
            details.setPlainText(choice_details(folder, option, inis, loose))
        except (KeyError, ValueError, OSError) as error:
            details.setPlainText(f"Preview unavailable: {error}")

    listing.itemSelectionChanged.connect(update_selection)
    if loose_only:
        listing.itemChanged.connect(lambda _: ok.setEnabled(bool(checked_folders())))
    elif mixed_extras:
        def check_part(item):
            if item.checkState() == Qt.CheckState.Checked and item.data(Qt.ItemDataRole.UserRole) not in extras:
                for row in range(listing.count()):
                    other = listing.item(row)
                    if other is not item and other.data(Qt.ItemDataRole.UserRole) not in extras:
                        other.setCheckState(Qt.CheckState.Unchecked)
            ok.setEnabled(bool(checked_folders()))
        listing.itemChanged.connect(check_part)
    if (loose_only or len(choices) == 1) and choices and listing.item(0).flags() & Qt.ItemFlag.ItemIsEnabled:
        listing.setCurrentRow(0)
    update_selection()
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    footer = QHBoxLayout()
    if extract_file:
        logo = QLabel(dialog)
        logo.ensurePolished()
        icon = QPixmap(str(Path(__file__).with_name("vogga_packer.png")))
        painter = QPainter(icon)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(icon.rect(), logo.palette().color(logo.foregroundRole()))
        painter.end()
        icon.setDevicePixelRatio(2)
        logo.setPixmap(icon)
        footer.addWidget(logo)
    footer.addStretch()
    footer.addWidget(buttons)
    layout.addLayout(footer)
    if dialog.exec():
        if loose_only:
            return None, checked_folders()
        if mixed_extras:
            checked = checked_folders()
            part = next((choice for choice in choices if choice[0] in checked and choice[2] is not None), None)
            return part, [label for label in checked if label in loose]
        if listing.selectedItems():
            choice = choices[listing.row(listing.selectedItems()[0])]
            return (choice, []) if choice[2] is not None else (None, [choice[1]])
    return None
