"""Collect the first DeadlyStream gallery image for each mod in a build."""
import hashlib
import io
import json
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from PyQt6.QtCore import QStandardPaths, Qt
from PyQt6.QtGui import QImage, QPainter


_WEBP_QUALITY = 50
_PREVIEW_WIDTH, _PREVIEW_HEIGHT = 768, 432


class _DownloadTooLarge(ValueError):
    pass


def _first_gif_frame(stream, header, limit):
    data = bytearray(header)

    def take(count):
        if len(data) + count > limit:
            raise _DownloadTooLarge("First GIF frame exceeded size limit")
        chunk = stream.read(count)
        if len(chunk) != count:
            raise ValueError("Incomplete GIF preview")
        data.extend(chunk)
        return chunk

    def color_table(flags):
        if flags & 0x80:
            take(3 * (2 << (flags & 7)))

    color_table(take(7)[4])
    while True:
        marker = take(1)
        if marker == b"!":
            take(1)  # Extension label
        elif marker == b",":
            color_table(take(9)[8])
            take(1)  # LZW minimum code size
        else:
            raise ValueError("Expected a GIF image or extension block")
        while size := take(1)[0]:
            take(size)
        if marker == b",":
            return bytes(data) + b";"


def _download(url, limit, *, first_frame=False):
    if urlsplit(url).hostname not in {"deadlystream.com", "www.deadlystream.com"}:
        raise ValueError("Unexpected DeadlyStream URL")
    request = Request(url, headers={"User-Agent": "KOTORganizer/1.0"})
    with urlopen(request, timeout=10) as response:
        header = response.read(6) if first_frame else b""
        if header in (b"GIF87a", b"GIF89a"):
            with io.BufferedReader(response) as stream:
                return _first_gif_frame(stream, header, limit)
        size = response.headers.get("Content-Length", "")
        if size.isdecimal() and int(size) > limit:
            raise _DownloadTooLarge("Preview download exceeded size limit")
        data = header + response.read(limit + 1 - len(header))
    if len(data) > limit:
        raise _DownloadTooLarge("Preview download exceeded size limit")
    return data


def _save_preview(image, path):
    if image.isNull():
        return False
    image = image.scaled(_PREVIEW_WIDTH, _PREVIEW_HEIGHT, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    canvas = QImage(_PREVIEW_WIDTH, _PREVIEW_HEIGHT, QImage.Format.Format_RGB32)
    canvas.fill(Qt.GlobalColor.black)
    painter = QPainter(canvas)
    painter.drawImage((canvas.width() - image.width()) // 2, (canvas.height() - image.height()) // 2, image)
    painter.end()
    return canvas.save(str(path), "WEBP", _WEBP_QUALITY)


def _collect_one(page_id, url, version, cache):
    key = hashlib.sha256(f"{page_id}/{version}".encode()).hexdigest()
    photo = cache / f"{key}.{_PREVIEW_WIDTH}x{_PREVIEW_HEIGHT}.q{_WEBP_QUALITY}.webp"
    record = cache / (key + ".json")
    if photo.is_file() and record.is_file():
        return photo, json.loads(record.read_text(encoding="utf-8"))
    if record.is_file():
        with tempfile.TemporaryDirectory(dir=cache) as work:
            converted = Path(work) / photo.name
            for suffix in (".webp", ".q50.webp", ".jpg"):
                previous = cache / (key + suffix)
                if previous.is_file() and _save_preview(QImage(str(previous)), converted):
                    converted.replace(photo)
                    return photo, json.loads(record.read_text(encoding="utf-8"))
    page = _download(url, 4 << 20).decode("utf-8", errors="replace")
    for block in re.findall(r"""<script\b[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""", page, re.I | re.S):
        try:
            item = json.loads(block)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("@type") in {"WebApplication", "SoftwareApplication"}:
            break
    else:
        return None
    shots = item.get("screenshot") or []
    first = shots[0] if isinstance(shots, list) and shots else shots
    image_url = first.get("url") if isinstance(first, dict) else first
    if not isinstance(image_url, str) or not image_url:
        return None
    try:
        data = _download(image_url, 16 << 20, first_frame=True)
    except _DownloadTooLarge:
        thumbnail = first.get("thumbnail") if isinstance(first, dict) else None
        thumbnail_url = thumbnail.get("url") if isinstance(thumbnail, dict) else thumbnail
        if not isinstance(thumbnail_url, str) or not thumbnail_url or thumbnail_url == image_url:
            raise
        data = _download(thumbnail_url, 16 << 20, first_frame=True)
    image = QImage.fromData(data)
    if image.isNull():
        raise ValueError("Could not decode gallery image")
    author = item.get("author") or {}
    metadata = {"author": author.get("name", "") if isinstance(author, dict) else "",
                "version": item.get("softwareVersion") or ""}
    with tempfile.TemporaryDirectory(dir=cache) as work:
        temp_image = Path(work) / photo.name
        if not _save_preview(image, temp_image):
            raise OSError("Could not save WebP preview")
        temp_record = Path(work) / record.name
        temp_record.write_text(json.dumps(metadata), encoding="utf-8")
        temp_image.replace(photo)
        temp_record.replace(record)
    return photo, metadata


def collect_screenshots(mods, warnings, progress=None, cache=None):
    groups = {}
    for mod in mods:
        try:
            url = urlsplit(mod.get("url") or "")
        except ValueError:
            continue
        match = re.search(r"/files/file/(\d+)(?:[-/]|$)", url.path, re.I)
        if url.hostname in {"deadlystream.com", "www.deadlystream.com"} and match:
            groups.setdefault(match[1], []).append(mod)
    images = {}
    if not groups:
        return images
    cache = cache or Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)) / "build-previews"
    cache.mkdir(parents=True, exist_ok=True)
    def fetch(group):
        page_id, choices = group
        try:
            return _collect_one(page_id, choices[0]["url"], choices[0].get("version", ""), cache), ""
        except Exception as exc:
            return None, str(exc)
    if progress:
        progress(0, len(groups), "Screenshots", "Collecting DeadlyStream previews")
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, ((page_id, choices), (result, error)) in enumerate(zip(groups.items(), pool.map(fetch, groups.items())), 1):
            if progress:
                progress(i, len(groups), choices[0]["mod_name"], "Collecting DeadlyStream previews")
            if error:
                warnings.append(f"{choices[0]['mod_name']}: screenshot unavailable: {error}")
            if result:
                path, info = result
                member = f"previews/{page_id}{path.suffix}"
                images[member] = path
                for mod in choices:
                    mod["preview"] = member
                    for field in ("author", "version"):
                        if not mod.get(field) and info[field]:
                            mod[field] = info[field]
    return images
