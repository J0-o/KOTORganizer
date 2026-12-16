from pathlib import PureWindowsPath

from vogga_packer.repacker import parse_recipe_text


def patch_changes(text):
    """Yield each destination, its action, and lazily resolved in-file edits."""
    yield from recipe_targets(*parse_recipe_text(text))


def recipe_targets(sections, indexes, lines):
    actions = {"2dalist": "Edit table", "gfflist": "Edit fields", "ssflist": "Edit soundset",
               "compilelist": "Compile script", "hacklist": "Patch compiled script"}

    def destination(folder, filename, options):
        folder = options.get("!destination", folder)
        filename = options.get("!filename", options.get("!saveas", filename))
        return PureWindowsPath(folder, filename).parts

    def entries_for(section):
        for key, value in sections.get(section, {}).items():
            if not key.startswith("!"):
                original = lines[indexes[section, key][-1]].split("=", 1)[0].strip()
                yield original, key, value

    def gff_fields(section, prefix=(), parents=()):
        for original, key, value in entries_for(section):
            if key.startswith("addfield"):
                ref = value.casefold()
                if ref not in sections or ref in (*parents, section):
                    yield (*prefix, original), f"See [{value}] in changes.ini"
                    continue
                field = sections[ref]
                label = field.get("label") or f"New {field.get('fieldtype', 'field')} ({original})"
                path = (*prefix, *PureWindowsPath(field.get("path", "")).parts, label)
                yield path, f"Add {field.get('fieldtype', 'field')}"
                yield from gff_fields(ref, path, (*parents, section))
            elif parents and key in {"fieldtype", "path", "label"}:
                continue
            elif parents and key == "value":
                yield prefix, value
            elif key.startswith("2damemory"):
                yield (*prefix, "Patch memory", original), value
            else:
                yield (*prefix, *PureWindowsPath(original).parts), value

    def file_edits(kind, section):
        if kind == "gfflist":
            yield from gff_fields(section)
            return
        for original, key, value in entries_for(section):
            ref = value.casefold()
            if kind == "2dalist" and key.startswith(("addrow", "changerow", "copyrow", "addcolumn", "modifyrow")):
                if ref not in sections:
                    yield (original,), f"See [{value}] in changes.ini"
                    continue
                row = sections[ref]
                selectors = ("rowindex", "rowlabel", "labelindex")
                selector = next((f"{label} {row[k]}" for k, label in zip(selectors, ("row index", "row label", "label index"))
                                 if k in row), value)
                group = f"{original} ({selector})"
                for column, column_key, setting in entries_for(ref):
                    if column_key.startswith("2damemory"):
                        yield (group, "Patch memory", column), setting
                    elif column_key not in selectors:
                        yield (group, column), setting
            elif kind == "tlklist":
                if key.startswith(("append", "replace")) and ref in sections:
                    for slot, _, source in entries_for(ref):
                        label = f"String {slot}" if key.startswith("replace") else f"Append ({slot})"
                        yield (label,), f"{value} entry {source}"
                elif key.startswith("strref"):
                    source = sections[section].get("!sourcefile", "append.tlk")
                    yield (f"Append ({original})",), f"{source} entry {value}"
                else:
                    yield (original,), value
            elif kind == "hacklist":
                yield (f"Byte offset {original}",), value
            else:
                yield (original,), value

    field_sections = {value.casefold() for section in sections.values()
                      for key, value in section.items() if key.startswith("addfield")}
    for kind, entries in sections.items():
        instructions = [(k, v) for k, v in entries.items() if not k.startswith("!") and v]
        if kind == "installlist":
            for group, folder in instructions:
                for key, filename in sections[group].items():
                    if key.startswith(("file", "replace", "install_folder")):
                        options = sections.get(filename.casefold(), {})
                        replace = options.get("!replacefile", "1" if key.startswith("replace") else "0")
                        yield destination(folder, filename, options), "Replace or add" if replace == "1" else "Add if missing", ()
        elif kind == "tlklist" and instructions:
            yield destination(entries.get("!defaultdestination", "."), "dialog.tlk", entries), "Edit talk table", file_edits(kind, kind)
        elif kind in actions:
            for _, filename in instructions:
                options = sections.get(filename.casefold(), {})
                details = file_edits(kind, filename.casefold()) if kind != "compilelist" and options else ()
                if kind == "compilelist":
                    filename = str(PureWindowsPath(filename).with_suffix(".ncs"))
                yield destination(entries.get("!defaultdestination", "Override"), filename, options), actions[kind], details
        elif kind.endswith("list") and kind not in field_sections and instructions:
            yield (f"[{kind}]",), "See changes.ini for targets", ()
