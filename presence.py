"""Real-time online-user monitoring (V154).

* Storage: a tiny SQLite file (presence.sqlite) beside the main database. Heartbeats are frequent, disposable and need no backup, sync or
  tenant triggers, so they stay out of school.db / PostgreSQL (no new tables there, no write contention with school data). It works the
  same whichever database the app runs on; every Gunicorn worker on the host shares the file.
* One row per PERSON: primary key (actor_type, actor_id), so several tabs or devices of one account are counted once.
* "Online" = last heartbeat within the inactivity timeout (ONLINE_TIMEOUT_SECONDS, default 120, clamped 30..3600). Time is the server's.
* Tenant isolation: every read for a school takes the school id from the SERVER-SIDE session, never from the request.
"""
import os
import sqlite3
import threading
import time

TIMEOUT_DEFAULT, TIMEOUT_MIN, TIMEOUT_MAX = 120, 30, 3600
TOUCH_THROTTLE_S = 15
GROUPS = ("admin", "staff", "student", "parent", "platform")


def timeout_seconds(env=None):
    raw = (env if env is not None else os.environ).get("ONLINE_TIMEOUT_SECONDS", "")
    try:
        v = int(str(raw).strip())
    except ValueError:
        v = TIMEOUT_DEFAULT
    return max(TIMEOUT_MIN, min(TIMEOUT_MAX, v))


def heartbeat_interval(timeout=None):
    """How often the browser pings: a quarter of the timeout, 10..60 s, so one missed ping never shows someone offline."""
    t = timeout or timeout_seconds()
    return max(10, min(60, t // 4))


def group_for(role):
    return "admin" if role in ("admin", "sub_admin") else "staff"


class PresenceStore:
    def __init__(self, path):
        self.path = path
        self._ready = False
        self._lock = threading.Lock()
        self._last_touch = {}

    def _connect(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        c = sqlite3.connect(self.path, timeout=5)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=5000")
        if not self._ready:
            with self._lock:
                try:
                    c.execute("PRAGMA journal_mode=WAL")
                except sqlite3.DatabaseError:
                    pass
                c.execute("CREATE TABLE IF NOT EXISTS presence (actor_type TEXT NOT NULL, actor_id INTEGER NOT NULL, school_id INTEGER NOT NULL DEFAULT 0, "
                          "grp TEXT NOT NULL, display TEXT, last_seen INTEGER NOT NULL, PRIMARY KEY (actor_type, actor_id))")
                c.execute("CREATE INDEX IF NOT EXISTS idx_presence_school_seen ON presence(school_id, last_seen)")
                c.commit()
                self._ready = True
        return c

    def touch(self, actor_type, actor_id, school_id, grp, display="", now=None, throttle=0):
        now = int(now if now is not None else time.time())
        key = (actor_type, int(actor_id))
        if throttle and now - self._last_touch.get(key, 0) < throttle:
            return False
        c = self._connect()
        try:
            c.execute("INSERT INTO presence(actor_type,actor_id,school_id,grp,display,last_seen) VALUES (?,?,?,?,?,?) "
                      "ON CONFLICT(actor_type,actor_id) DO UPDATE SET school_id=excluded.school_id, grp=excluded.grp, "
                      "display=excluded.display, last_seen=excluded.last_seen",
                      (actor_type, int(actor_id), int(school_id or 0), grp, (display or "")[:80], now))
            if now % 20 == 0:                      # opportunistic clean-up of rows idle for over a day
                c.execute("DELETE FROM presence WHERE last_seen < ?", (now - 86400,))
            c.commit()
        finally:
            c.close()
        self._last_touch[key] = now
        return True

    def remove(self, actor_type, actor_id):
        self._last_touch.pop((actor_type, int(actor_id)), None)
        c = self._connect()
        try:
            c.execute("DELETE FROM presence WHERE actor_type=? AND actor_id=?", (actor_type, int(actor_id)))
            c.commit()
        finally:
            c.close()

    def online(self, now=None, timeout=None, school_id=None):
        now = int(now if now is not None else time.time())
        cutoff = now - (timeout or timeout_seconds())
        c = self._connect()
        try:
            if school_id is None:
                rows = c.execute("SELECT * FROM presence WHERE last_seen >= ?", (cutoff,)).fetchall()
            else:
                rows = c.execute("SELECT * FROM presence WHERE last_seen >= ? AND school_id = ?", (cutoff, int(school_id))).fetchall()
        finally:
            c.close()
        return [dict(r) for r in rows]


def _empty():
    return {g: 0 for g in GROUPS}


GROUP_LABELS = {"admin": "Admin", "staff": "Staff", "student": "Student", "parent": "Parent", "platform": "Super Admin"}
GROUP_ORDER = {"platform": 0, "admin": 1, "staff": 2, "student": 3, "parent": 4}
PEOPLE_LIMIT = 300                      # the list is a glance, not a report: never ship thousands of rows to a phone


def _people(rows, school_names=None):
    """V155: the individual people behind the counter, sorted Admin -> Staff -> Student -> Parent, then by name. ``school_names``
    ({id: name}) is passed ONLY for the Super Admin's platform-wide list; a School Admin's list never carries other schools."""
    out = []
    for r in rows:
        item = {"name": r["display"] or GROUP_LABELS.get(r["grp"], "User"), "group": r["grp"], "label": GROUP_LABELS.get(r["grp"], "User")}
        if school_names is not None:
            item["school"] = "Platform" if r["grp"] == "platform" else school_names.get(int(r["school_id"]), "")
        out.append(item)
    out.sort(key=lambda u: (GROUP_ORDER.get(u["group"], 9), (u.get("school") or "").lower(), u["name"].lower()))
    return out[:PEOPLE_LIMIT]


def school_summary(store, school_id, now=None, timeout=None, names=True):
    """Online users of ONE school (staff names listed for the School Admin; students and parents are counted only)."""
    rows = store.online(now, timeout, school_id=school_id)
    counts = _empty()
    for r in rows:
        counts[r["grp"]] = counts.get(r["grp"], 0) + 1
    users = sorted(({"name": r["display"] or "Staff", "group": r["grp"]} for r in rows if r["grp"] in ("admin", "staff")),
                   key=lambda u: (u["group"], u["name"].lower())) if names else []
    return {"scope": "school", "school_id": int(school_id), "total": len(rows), "admins": counts["admin"], "staff": counts["staff"],
            "students": counts["student"], "parents": counts["parent"], "users": users,
            "people": _people(rows) if names else [],
            "timeout": timeout or timeout_seconds(), "as_of": int(now if now is not None else time.time())}


def platform_summary(store, schools, now=None, timeout=None):
    """Every school (zero-filled) plus platform admins. ``schools`` = [(id, name), ...] supplied by the caller."""
    rows = store.online(now, timeout)
    per = {int(sid): _empty() for sid, _ in schools}
    platform_admins = 0
    for r in rows:
        if r["grp"] == "platform":
            platform_admins += 1
        elif r["school_id"] in per:
            per[r["school_id"]][r["grp"]] += 1
    out = []
    for sid, name in schools:
        c = per[int(sid)]
        out.append({"id": int(sid), "name": name, "total": sum(c.values()), "admins": c["admin"], "staff": c["staff"],
                    "students": c["student"], "parents": c["parent"]})
    out.sort(key=lambda s: (-s["total"], (s["name"] or "").lower()))
    names = {int(sid): name for sid, name in schools}
    return {"scope": "platform", "total": sum(s["total"] for s in out) + platform_admins, "platform_admins": platform_admins,
            "schools": out, "people": _people([r for r in rows if r["grp"] == "platform" or r["school_id"] in per], names), "timeout": timeout or timeout_seconds(), "as_of": int(now if now is not None else time.time())}
