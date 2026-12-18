"""KBuild instructions for reconstructing the members of a repacked TSLPatcher ZIP."""
import base64
import difflib
import json
import shutil
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from hash_utils import file_hash, xxh3_bytes
from vogga_packer.repacker import MANIFEST, relative_name


def _ini_edits(archive_files, target):
    target_lines = target.splitlines(keepends=True)
    matcher = difflib.SequenceMatcher(None, [], target_lines)
    candidates = []
    for item in archive_files:
        path = Path(item["path"])
        if path.suffix.casefold() != ".ini" or path.name.casefold() == "namespaces.ini":
            continue
        lines = item["data"].splitlines(keepends=True)
        matcher.set_seq1(lines)
        candidates.append((matcher.quick_ratio(), item, lines))
    if not candidates:
        raise ValueError("No source INI found for changes.ini")
    # Rank using shared lines before computing the more expensive ordered diff.
    candidates.sort(key=lambda c: c[0], reverse=True)
    # split_recipe preserves original line bytes and normally only removes rows.
    # A subsequence scan avoids inserting duplicate lines in repetitive INIs.
    for _, source, lines in candidates:
        cursor = 0
        first_removed = None
        edits = []
        for index, line in enumerate(lines):
            if cursor < len(target_lines) and line == target_lines[cursor]:
                cursor += 1
                if first_removed is not None:
                    edits.append({"line": first_removed, "delete": index - first_removed})
                    first_removed = None
            elif first_removed is None:
                first_removed = index
        if cursor == len(target_lines):
            if first_removed is not None:
                edits.append({"line": first_removed, "delete": len(lines) - first_removed})
            return {"source": source["path"], "base_xxh3": source["xxh3"], "line_edits": edits}
    _, source, lines = candidates[0]
    matcher.set_seq1(lines)
    edits = []
    for tag, start, end, first, last in matcher.get_opcodes():
        if tag == "equal":
            continue
        edit = {"line": start, "delete": end - start}
        if last > first:
            edit["insert_base64"] = base64.b64encode(b"".join(target_lines[first:last])).decode("ascii")
        edits.append(edit)
    return {"source": source["path"], "base_xxh3": source["xxh3"], "line_edits": edits}


def package_recipe(package, archive_files, by_hash):
    members = []
    seen = set()
    with ZipFile(package) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            path = relative_name(info.filename)
            if path.casefold() in seen:
                raise ValueError(f"Duplicate package member: {path}")
            seen.add(path.casefold())
            data = archive.read(info)
            member = {"path": path, "xxh3": xxh3_bytes(data)}
            matches = by_hash.get(member["xxh3"], [])
            if path.casefold() == MANIFEST:
                text = data.decode("utf-8")
                fields = json.loads(text.lstrip("\ufeff"))
                # Preserve original whitespace for hand-formatted manifests.
                member["metadata"] = fields if json.dumps(fields, indent=2) == text else text
            elif matches:
                member["source"] = matches[0]["path"]
            elif path.casefold() == "changes.ini":
                member.update(_ini_edits(archive_files, data))
            else:
                raise ValueError(f"{package.name}: no matching archive member for {path}")
            members.append(member)
    return {"filename": package.name, "members": members}


def restore_package(mod_path, sources, recipe):
    name = relative_name(recipe["filename"])
    if "/" in name or not name.casefold().endswith(".patchdata"):
        raise ValueError(f"Expected a root .patchdata filename: {name}")
    destination = mod_path / name
    if "source" in recipe:
        source = sources / relative_name(recipe["source"])
        if file_hash(source) != recipe["xxh3"]:
            raise ValueError(f"Package hash mismatch: {name}")
        shutil.copyfile(source, destination)
    else:
        rebuild_package(destination, sources, recipe["members"])


def rebuild_package(destination, sources, members):
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        package = Path(work) / "package.zip"
        seen = set()
        with ZipFile(package, "w", ZIP_DEFLATED) as archive:
            for member in members:
                name = relative_name(member["path"])
                if name.casefold() in seen:
                    raise ValueError(f"Duplicate package member: {name}")
                seen.add(name.casefold())
                if name.casefold() == MANIFEST and "metadata" in member:
                    metadata = member["metadata"]
                    text = metadata if isinstance(metadata, str) else json.dumps(metadata, indent=2)
                    data = text.encode("utf-8")
                elif name.casefold() == MANIFEST and "payload_base64" in member:
                    data = base64.b64decode(member["payload_base64"], validate=True)
                else:
                    data = (sources / relative_name(member["source"])).read_bytes()
                    if "line_edits" in member:
                        if xxh3_bytes(data) != member["base_xxh3"]:
                            raise ValueError(f"Source INI hash mismatch: {member['source']}")
                        lines = data.splitlines(keepends=True)
                        result = bytearray()
                        cursor = 0
                        for edit in member["line_edits"]:
                            start, count = edit["line"], edit["delete"]
                            if not cursor <= start <= start + count <= len(lines):
                                raise ValueError(f"Invalid line edit in {name}")
                            result.extend(b"".join(lines[cursor:start]))
                            result.extend(base64.b64decode(edit.get("insert_base64", ""), validate=True))
                            cursor = start + count
                        data = bytes(result) + b"".join(lines[cursor:])
                if xxh3_bytes(data) != member["xxh3"]:
                    raise ValueError(f"Package member hash mismatch: {name}")
                archive.writestr(name, data)
        package.replace(destination)
