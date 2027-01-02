"""Restore drill (V181): restore the newest local backup into a throw-away file and check it. The live database is never touched."""
import glob
import json
import os
import tempfile

import backup_restore
import backup_service as bs


def run(db_path, instance_dir):
    cfg = bs.BackupConfig.from_env(db_path, instance_dir)
    names = sorted((n for n in (os.path.basename(p) for p in glob.glob(os.path.join(cfg.backup_dir, "*"))) if bs.NAME_RE.match(n)),
                   key=lambda n: os.path.getmtime(os.path.join(cfg.backup_dir, n)))
    if not names:
        return {"ok": False, "message": "There is no local backup to test yet. Run a backup first."}
    source = os.path.join(cfg.backup_dir, names[-1])
    manager = bs.BackupManager(cfg)
    try:
        with open(manager.manifest_path(names[-1]), encoding="utf-8") as fh:
            counts = json.load(fh).get("counts") or None
    except (OSError, ValueError):
        counts = None
    with tempfile.TemporaryDirectory() as scratch:
        restored = os.path.join(scratch, "drill.db")
        try:
            backup_restore.apply_in_place(source, restored)
            problems = backup_restore.verify_live(restored, counts, cfg.required_tables)
        except Exception as exc:                                  # a failed drill is a result, not a crash
            problems = [bs.redact(exc)]
    message = (f"Backup {names[-1]} restored and checked successfully." if not problems
               else f"Backup {names[-1]} FAILED the restore test: " + "; ".join(str(p) for p in problems)[:400])
    return {"ok": not problems, "message": message, "name": names[-1]}
