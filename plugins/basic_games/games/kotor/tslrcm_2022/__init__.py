"""Convert the supported TSLRCM 2022 installer to the ZIP expected by Sync."""
import csv
import hashlib
import lzma
import tempfile
import zipfile
from pathlib import Path


_INSTALLER_SHA256 = "94c99c4807da4b304de6e0efed1be55e0f43d13cc5a274582ed3323ac0e2f1a6"
_CHUNK_OFFSET = 58368
_COMPRESSED_SIZE = 137577599
_EXPANDED_SIZE = 870740057
_BUFFER_SIZE = 1024 * 1024


def _expand_installer(source, expanded):
    if hashlib.file_digest(source, "sha256").hexdigest() != _INSTALLER_SHA256:
        raise ValueError(f"Unexpected installer hash for {source.name}")
    source.seek(_CHUNK_OFFSET)
    if source.read(4) != b"zlb\x1a":
        raise ValueError("Missing TSLRCM compressed data marker")

    # This raw LZMA1 stream ends at a known size, without an end marker.
    properties = source.read(5)
    prop = properties[0]
    filters = [{"id": lzma.FILTER_LZMA1, "lc": prop % 9, "lp": prop // 9 % 5,
                "pb": prop // 45, "dict_size": int.from_bytes(properties[1:], "little")}]
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters)
    remaining = _COMPRESSED_SIZE - len(properties)
    while not decoder.eof and expanded.tell() < _EXPANDED_SIZE:
        block = source.read(min(remaining, _BUFFER_SIZE)) if decoder.needs_input else b""
        if not block and decoder.needs_input:
            break
        remaining -= len(block)
        expanded.write(decoder.decompress(block, max_length=min(_BUFFER_SIZE, _EXPANDED_SIZE - expanded.tell())))
    if expanded.tell() != _EXPANDED_SIZE:
        raise ValueError("Incomplete TSLRCM installer data")


def convert_installer(installer_path: Path, archive_path: Path) -> Path:
    with tempfile.TemporaryFile() as expanded:
        with installer_path.open("rb") as source:
            _expand_installer(source, expanded)
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=archive_path.parent) as staging:
            staged = Path(staging) / "tslrcm.zip"
            manifest = Path(__file__).with_name("files.tsv")
            with manifest.open(encoding="utf-8", newline="") as table, zipfile.ZipFile(staged, "w") as archive:
                # Row order, path casing and ZIP metadata are part of the build hash.
                for row in csv.DictReader(table, delimiter="\t"):
                    expanded.seek(int(row["offset"]))
                    size = int(row["size"])
                    data = expanded.read(size)
                    if len(data) != size:
                        raise ValueError(f"Incomplete TSLRCM file: {row['path']}")
                    info = zipfile.ZipInfo(row["path"], (1980, 1, 1, 0, 0, 0))
                    info.create_system = 0
                    archive.writestr(info, data)
            staged.replace(archive_path)
    return archive_path
