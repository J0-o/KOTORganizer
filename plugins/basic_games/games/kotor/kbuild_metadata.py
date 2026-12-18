"""Keep MO2 mod metadata intact while translating instance-local category IDs."""
import base64
import re


def category_catalog(path):
    result = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            fields = line.split("|")
            if len(fields) in (3, 4):
                result[int(fields[0])] = fields[1]
    return result


def _category_value(data):
    general = re.search(rb"(?im)^(?:\xef\xbb\xbf)?\[general\][^\r\n]*\r?\n", data)
    if not general:
        return None
    next_section = re.compile(rb"(?m)^\[").search(data, general.end())
    return re.compile(rb"(?im)^category=([^\r\n]*)").search(
        data, general.end(), next_section.start() if next_section else len(data))


def export_metadata(mod_path, catalog):
    data = (mod_path / "meta.ini").read_bytes()
    value = _category_value(data)
    categories = {}
    if value:
        for token in value[1].strip(b'"').split(b","):
            if token.strip() and int(token) > 0:
                identifier = int(token)
                if identifier not in catalog:
                    raise ValueError(f"Unknown MO2 category ID {identifier} in meta.ini")
                categories[str(identifier)] = catalog[identifier]
    try:
        content = {"ini_text": data.decode("utf-8")}
    except UnicodeDecodeError:
        content = {"ini_base64": base64.b64encode(data).decode("ascii")}
    return {**content, "categories": categories}


def restore_metadata(metadata, mod_path, catalog):
    if "ini_text" in metadata:
        data = metadata["ini_text"].encode("utf-8")
    else:
        data = base64.b64decode(metadata["ini_base64"], validate=True)
    value = _category_value(data)
    deferred = []
    if value:
        by_name = {name.casefold(): identifier for identifier, name in catalog.items()}
        names = metadata["categories"]
        tokens = value[1].strip(b'"').split(b",")
        assigned = [names[str(int(t))] for t in tokens if t.strip() and int(t) > 0]
        if any(name.casefold() not in by_name for name in assigned):
            # MO2 creates missing categories via addCategory on its GUI thread.
            deferred = assigned
            replacement = b'"-1,"'
        else:
            def local_id(match):
                identifier = int(match[0])
                if identifier <= 0:
                    return match[0]
                return str(by_name[names[str(identifier)].casefold()]).encode()
            replacement = re.sub(rb"-?\d+", local_id, value[1])
        data = data[:value.start(1)] + replacement + data[value.end(1):]
    (mod_path / "meta.ini").write_bytes(data)
    return deferred
