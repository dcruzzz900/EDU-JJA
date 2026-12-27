"""On-screen result pages link to the logo, signatures and passport instead of repeating them as base64.

The image bytes are exactly the ones the sheet would have embedded (including a published result's frozen logo), saved
under a name made from their own SHA-256, one folder per school, so the browser can keep them for good.  The folder is a
disposable cache in the temp directory: it is rewritten whenever a result page is opened.  Print and PDF are unchanged.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import tempfile
import threading

KEYS = ("logo", "teacher_sig", "principal_sig", "passport")
_TYPES = {"png": "png", "jpeg": "jpg", "gif": "gif", "webp": "webp"}      # raster only: never SVG
_URI = re.compile(r"data:image/(png|jpeg|gif|webp);base64,(.+)", re.S)
NAME = re.compile(r"[0-9a-f]{40}\.(png|jpg|gif|webp)")


def folder(data_dir: str, school_id: int) -> str:
    install = hashlib.sha256(os.path.abspath(data_dir).encode()).hexdigest()[:12]
    return os.path.join(tempfile.gettempdir(), f"sh-screen-media-{install}", str(int(school_id)))


def read(data_dir: str, school_id: int, name: str):
    """(bytes, content type) of a cached image of this school, or None.  Only names this module writes are accepted."""
    if not NAME.fullmatch(name):
        return None
    try:
        with open(os.path.join(folder(data_dir, school_id), name), "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    extension = name.rsplit(".", 1)[1]
    return data, "image/jpeg" if extension == "jpg" else f"image/{extension}"


def externalise(rs: dict, *, data_dir: str, school_id: int, url_for_name) -> dict:
    """A copy of rs with embedded images replaced by links.  Anything that cannot be saved stays embedded."""
    out = dict(rs)
    for key in KEYS:
        match = _URI.fullmatch(out.get(key) or "")
        if not match:
            continue
        try:
            raw = base64.b64decode(match.group(2), validate=True)
            name = f"{hashlib.sha256(raw).hexdigest()[:40]}.{_TYPES[match.group(1)]}"
            target = os.path.join(folder(data_dir, school_id), name)
            if not os.path.exists(target):
                os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
                temp = f"{target}.{os.getpid()}.{threading.get_ident()}.tmp"
                with open(temp, "wb") as fh:
                    fh.write(raw)
                os.replace(temp, target)
        except (OSError, binascii.Error, ValueError):
            continue
        out[key] = url_for_name(name)
    return out
