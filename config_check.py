#!/usr/bin/env python3
"""Start-up configuration report.  It only WARNS (the app's own guards still refuse unsafe states), and it never prints
a value, only the name of the setting.  Run by itself to check a new host:  python config_check.py"""
from __future__ import annotations

import logging
import os

CHOICES = {"PDF_JOB_MODE": ("external", "thread", "worker"), "PDF_CLASS_ENGINE": ("auto", "simple", "browser"),
           "PERF_LOG": ("all", "slow", "off"), "STORAGE_BACKEND": ("local", "r2", "s3")}


def problems(env=None) -> list[str]:
    env = os.environ if env is None else env
    get = lambda name: (env.get(name) or "").strip()
    found = []
    production = get("FLASK_ENV") == "production" or get("SESSION_COOKIE_SECURE") == "1"
    for name, allowed in CHOICES.items():
        if get(name) and get(name).lower() not in allowed:
            found.append(f"{name} has an unknown value; use one of: {', '.join(allowed)}")
    url = get("DATABASE_URL")
    if url and not url.startswith(("postgres://", "postgresql://")):
        found.append("DATABASE_URL must start with postgresql://")
    if production and not get("SECRET_KEY"):
        found.append("SECRET_KEY is not set: a key is generated on this disk, so sign-ins are lost if the disk is replaced")
    if production and not url and not get("DATA_DIR"):
        found.append("DATA_DIR is not set: the SQLite database may be on storage that is wiped at each deploy")
    key = get("BACKUP_ENCRYPTION_KEY")
    if key and len(key) < 16:
        found.append("BACKUP_ENCRYPTION_KEY is shorter than 16 characters: off-site backups will NOT be uploaded")
    remote = any(get(n) for n in ("BACKUP_R2_BUCKET", "BACKUP_S3_BUCKET", "R2_BUCKET", "S3_BUCKET"))
    if production and not remote:
        found.append("no off-site backup bucket is configured: backups stay on the same disk as the database")
    elif remote and not key:
        found.append("off-site backups are not encrypted by the app (set BACKUP_ENCRYPTION_KEY to encrypt them)")
    return found


def log_at_startup(logger=None) -> None:
    logger = logger or logging.getLogger("config")
    for text in problems():
        logger.warning("configuration: %s", text)


if __name__ == "__main__":
    report = problems()
    print("\n".join(f"- {t}" for t in report) if report else "No configuration problems found.")
