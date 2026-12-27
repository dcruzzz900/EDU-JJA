"""Cache rules.  Static files are addressed by content hash and kept for a year; signed-in responses are private."""
from __future__ import annotations

import hashlib
import os

from flask import request, session

IDENTITY = ("user_id", "student_id", "parent_id", "platform_admin_id")
YEAR = "public, max-age=31536000, immutable"


def init(app) -> None:
    seen: dict[str, tuple] = {}

    def version(filename: str) -> str | None:
        path = os.path.join(app.static_folder, filename)
        try:
            stat = os.stat(path)
            key = (stat.st_mtime_ns, stat.st_size)
            if seen.get(filename, (None,))[0] != key:
                with open(path, "rb") as fh:
                    seen[filename] = (key, hashlib.sha256(fh.read()).hexdigest()[:10])
        except OSError:
            return None
        return seen[filename][1]

    @app.url_defaults
    def add_version(endpoint, values):
        if endpoint == "static" and "v" not in values and values.get("filename"):
            digest = version(values["filename"])
            if digest:
                values["v"] = digest

    @app.after_request
    def cache_rules(response):
        if request.endpoint == "static":
            # only the exact current content is kept for good; an old or missing version is revalidated as before
            filename = (request.view_args or {}).get("filename", "")
            if response.status_code == 200 and request.args.get("v") and request.args.get("v") == version(filename):
                response.headers["Cache-Control"] = YEAR
            return response
        if any(session.get(key) for key in IDENTITY):
            current = response.headers.get("Cache-Control", "")
            if not any(word in current for word in ("private", "no-store", "public")):
                response.headers["Cache-Control"] = "private, no-cache"
            response.vary.add("Cookie")
        return response
