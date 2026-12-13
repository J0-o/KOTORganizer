"""Collect the first DeadlyStream gallery image for each mod in a build."""
import hashlib
import json
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from PyQt6.QtCore import QStandardPaths, Qt
from PyQt6.QtGui import QImage, QPainter


def _download(url, limit):
    if urlsplit(url).hostname not in {"deadlystream.com", "www.deadlystream.com"}:
        raise ValueError("Unexpected DeadlyStream URL")
    request = Request(url, headers={"User-Agent": "KOTORganizer/1.0"})
    with urlopen(request, timeout=10) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Preview download exceeded size limit")
    return data


def _collect_one(page_id, url, version, cache):
    key = hashlib.sha256(f"{page_id}/{version}".encode()).hexdigest()
    photo = cache / (key + ".webp")
    record = cache / (key + ".json")
    if photo.is_file() and record.is_file():
        return photo, json.loads(record.read_text(encoding="utf-8"))
    try:
        page = _download(url, 4 << 20).decode("utf-8", errors="replace")
    except OSError:
        legacy_photo = photo.with_suffix(".jpg")
        if legacy_photo.is_file() and record.is_file():
            return legacy_photo, json.loads(record.read_text(encoding="utf-8"))
        raise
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
    image = QImage.fromData(_download(image_url, 16 << 20))
    if image.isNull():
        raise ValueError("Could not decode gallery image")
    image = image.scaled(960, 540, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    canvas = QImage(960, 540, QImage.Format.Format_RGB32)
    canvas.fill(Qt.GlobalColor.black)
    painter = QPainter(canvas)
    painter.drawImage((960 - image.width()) // 2, (540 - image.height()) // 2, image)
    painter.end()
    author = item.get("author") or {}
    metadata = {"author": author.get("name", "") if isinstance(author, dict) else "",
                "version": item.get("softwareVersion") or ""}
    with tempfile.TemporaryDirectory(dir=cache) as work:
        temp_image = Path(work) / photo.name
        if not canvas.save(str(temp_image), "WEBP", 80):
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
