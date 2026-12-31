"""Serve player photos and club badges from our own server: fetched once from the Premier League CDN, shrunk to a
small WebP, stored on disk, then sent with a far-future cache header so every later view is instant (and offline-safe)."""
from __future__ import annotations

import io
import logging
import re
import threading

import requests

from . import config

log = logging.getLogger(__name__)
DIR = config.DATA_DIR / "img"
SRC = {"p": "https://resources.premierleague.com/premierleague25/photos/players/110x140/{}.png",
       "b": "https://resources.premierleague.com/premierleague/badges/50/t{}.png"}
_lock = threading.Lock()
_ok = re.compile(r"^\d{1,9}$")


def _shrink(raw: bytes, kind: str) -> tuple[bytes, str]:
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGBA")
        im.thumbnail((110, 140) if kind == "p" else (40, 40))
        out = io.BytesIO()
        im.save(out, "WEBP", quality=82, method=6)
        return out.getvalue(), "image/webp"
    except Exception:                      # Pillow missing/unreadable: serve the original
        return raw, "image/png"


def get(kind: str, code: str):
    """(bytes, content_type) or None if the CDN has no such image."""
    if kind not in SRC or not _ok.match(code):
        return None
    DIR.mkdir(parents=True, exist_ok=True)
    f, miss = DIR / f"{kind}{code}.img", DIR / f"{kind}{code}.miss"
    if f.exists():
        raw = f.read_bytes()
        return raw[4:], raw[:4].decode().strip() == "w" and "image/webp" or "image/png"
    if miss.exists():
        return None
    with _lock:
        if f.exists() or miss.exists():
            return get(kind, code)
        try:
            r = requests.get(SRC[kind].format(code), timeout=10)
        except requests.RequestException:
            return None                    # transient: don't remember a miss
        if r.status_code != 200 or len(r.content) < 200:
            if r.status_code in (403, 404):
                miss.write_bytes(b"")
            return None
        body, ctype = _shrink(r.content, kind)
        tmp = f.with_name(f.name + ".tmp")      # a forced stop must not leave half an image cached
        tmp.write_bytes((b"w   " if ctype == "image/webp" else b"p   ") + body)
        tmp.replace(f)
        return body, ctype
