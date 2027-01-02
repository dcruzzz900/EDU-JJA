"""Fresh read-only copy of PostgreSQL for the outage fallback (V189).

While PostgreSQL is healthy, every FALLBACK_SNAPSHOT_MINUTES (default 60, 0 = off) the data is copied, one way, PostgreSQL -> a new SQLite file.
The new file is checked and only then swapped in for the fallback database, so an outage shows recent information, not whatever was saved once.
Rules:  * PostgreSQL is only ever read.  * An earlier fallback that received writes is never overwritten (see db_failover).
        * The current fallback database is never touched while the app is running on it.  * A failed refresh leaves the old copy as it was.
"""
import datetime as _dt
import decimal
import json
import logging
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

import db_failover

LOG = logging.getLogger("fallback_snapshot")
META_NAME = "fallback_snapshot.json"
_lock = threading.Lock()


def minutes():
    try:
        return max(0, int(os.environ.get("FALLBACK_SNAPSHOT_MINUTES", "60")))
    except ValueError:
        return 60


def to_sqlite(value):
    """PostgreSQL values SQLite cannot store directly."""
    if value is None or isinstance(value, (int, float, str, bytes)):
        return int(value) if isinstance(value, bool) else value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat(sep=" ") if isinstance(value, _dt.datetime) else value.isoformat()
    if isinstance(value, memoryview):
        return bytes(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)


class PostgresSource:
    """Read-only, one consistent snapshot of the whole database (REPEATABLE READ)."""

    def __init__(self, dsn):
        import psycopg
        self._conn = psycopg.connect(dsn, connect_timeout=10)
        self._conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        self._conn.read_only = True

    def tables(self):
        rows = self._conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'").fetchall()
        return {r[0] for r in rows}

    def rows(self, table):
        cur = self._conn.execute(f'SELECT * FROM "{table}"')
        return [d[0] for d in cur.description], cur

    def close(self):
        self._conn.rollback()
        self._conn.close()


def build_empty_sqlite(folder):
    """A brand-new database with the application's own schema and migrations, made in a separate process so no global state is touched."""
    env = dict(os.environ, DATA_DIR=folder)
    env.pop("DATABASE_URL", None)
    code = "import db; db.init_db()"
    result = subprocess.run([sys.executable, "-c", code], env=env, cwd=os.path.dirname(os.path.abspath(__file__)), capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError("could not build the fallback schema: " + (result.stderr or "")[-300:])
    path = os.path.join(folder, "school.db")
    if not os.path.isfile(path):
        raise RuntimeError("fallback schema was not created")
    return path


def copy_into(source, path):
    """Copy every table both sides have. Returns {table: rows}."""
    db = sqlite3.connect(path, timeout=60)
    counts = {}
    try:
        db.execute("PRAGMA foreign_keys=OFF")
        have = source.tables()
        targets = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        db.execute("BEGIN")
        # the freshly built file holds seed rows and append-only guards: clear it first, then put the guards back after the copy
        triggers = db.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL").fetchall()
        for name, _sql in triggers:
            db.execute(f'DROP TRIGGER IF EXISTS "{name}"')
        for table in targets:
            db.execute(f'DELETE FROM "{table}"')
        db.execute("DELETE FROM sqlite_sequence") if db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone() else None
        for table in targets:
            if table not in have:
                continue
            wanted = {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}
            names, cursor = source.rows(table)
            use = [n for n in names if n in wanted]
            if not use:
                continue
            index = [names.index(n) for n in use]
            sql = f'INSERT INTO "{table}" ({",".join(chr(34) + n + chr(34) for n in use)}) VALUES ({",".join("?" * len(use))})'
            total = 0
            while True:
                batch = cursor.fetchmany(1000)
                if not batch:
                    break
                db.executemany(sql, [[to_sqlite(row[i]) for i in index] for row in batch])
                total += len(batch)
            counts[table] = total
        for _name, sql in triggers:
            db.execute(sql)
        db.commit()
        problems = db.execute("PRAGMA integrity_check").fetchall()
        if problems != [("ok",)]:
            raise RuntimeError("the new fallback copy failed its integrity check")
        for table, n in counts.items():
            if db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] != n:
                raise RuntimeError(f"row count mismatch in {table}")
    finally:
        db.close()
    return counts


def refresh(source, folder, now=None):
    """One refresh. Returns (done, message)."""
    if not _lock.acquire(blocking=False):
        return False, "a refresh is already running"
    try:
        if db_failover.in_fallback():
            return False, "running on the fallback right now: not touched"
        if db_failover.previous_fallback_had_writes():
            return False, "an earlier fallback received writes: kept as it is (see docs/postgres/SQLITE_FALLBACK.md)"
        with tempfile.TemporaryDirectory(dir=folder, prefix=".snapshot-") as scratch:
            path = build_empty_sqlite(scratch)
            counts = copy_into(source, path)
            target = os.path.join(folder, "school.db")
            if db_failover.in_fallback():
                return False, "the fallback started while copying: not replaced"
            staged = os.path.join(folder, "school.db.new")
            os.replace(path, staged)
            for suffix in ("-wal", "-shm"):
                try:
                    os.remove(target + suffix)
                except OSError:
                    pass
            os.replace(staged, target)
        taken = (now or _dt.datetime.now(_dt.timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
        with open(os.path.join(folder, META_NAME), "w", encoding="utf-8") as fh:
            json.dump({"taken_at": taken, "tables": len(counts), "rows": sum(counts.values())}, fh)
        return True, f"fallback copy refreshed: {len(counts)} tables, {sum(counts.values())} rows"
    finally:
        _lock.release()


def taken_at(folder):
    try:
        with open(os.path.join(folder, META_NAME), encoding="utf-8") as fh:
            return json.load(fh).get("taken_at")
    except (OSError, ValueError):
        return None


def refresh_from_postgres(folder):
    try:
        source = PostgresSource((os.environ.get("DATABASE_URL") or "").strip())
    except Exception as exc:
        return False, "PostgreSQL not reachable for the refresh: " + db_failover.scrub(exc)
    try:
        return refresh(source, folder)
    except Exception as exc:
        LOG.warning("fallback refresh failed: %s", db_failover.scrub(exc))
        return False, "refresh failed: " + db_failover.scrub(exc)[:200]
    finally:
        source.close()


def start(folder, use_postgres):
    """Background schedule. Never raises; off unless PostgreSQL is configured with the fallback enabled."""
    try:
        every = minutes()
        if not use_postgres() or every == 0 or not db_failover.fallback_enabled():
            return None

        def loop():
            time.sleep(120)
            import fcntl
            while True:
                try:
                    with open(os.path.join(folder, ".fallback_snapshot.lock"), "w") as guard:
                        try:
                            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)        # one worker at a time across all processes
                        except OSError:
                            guard = None
                        if guard is not None:
                            done, message = refresh_from_postgres(folder)
                            LOG.info("fallback snapshot: %s", message)
                except Exception:
                    LOG.warning("fallback snapshot cycle failed", exc_info=True)
                time.sleep(every * 60)
        t = threading.Thread(target=loop, name="sh-fallback-snapshot", daemon=True)
        t.start()
        return t
    except Exception:
        LOG.warning("fallback snapshot schedule could not start", exc_info=True)
        return None
