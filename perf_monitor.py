"""Lightweight timing for the slow-prone pages: one JSON log line per monitored request.

Logged: endpoint NAME (never the URL, which carries record ids), method, status, total ms, database ms and query count,
PDF rendering ms, and the exception TYPE (never its message).  No users, students, sessions or scores.

PERF_LOG       "all" (default) every monitored request | "slow" only slow or failed ones | "off"
PERF_SLOW_MS   warning threshold for pages (default 1500); PDF endpoints use PERF_SLOW_PDF_MS (default 15000)

Database time is the time spent in execute() on connections from get_db(); it does not include row fetching.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import shutil
import sqlite3
import time
from collections import deque

from flask import flash, g, redirect, render_template, request, url_for

import restore_drill

MONITORED = frozenset({
    "result", "broadsheet", "result_display_settings", "result_display_settings_preview", "score_overview",
    "student_profile", "student_self_profile", "staff_profile", "my_profile",
    "result_pdf", "result_print", "broadsheet_pdf", "broadsheet_print", "class_results_pdf", "class_results_print", "cumulative_result_pdf",
    "student_result_pdf", "parent_result_pdf", "pdf_job_page", "pdf_job_status", "pdf_job_download", "pdf_job_retry",
})
QUIET = frozenset({"pdf_job_status"})          # polled every few seconds: only logged when slow or failed
_stats = contextvars.ContextVar("perf_stats", default=None)

log = logging.getLogger("perf")
if not log.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s [perf] %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


@contextlib.contextmanager
def timed(field: str, counter: str | None = None):
    stats = _stats.get()
    if stats is None:
        yield
        return
    start = time.perf_counter()
    try:
        yield
    finally:
        stats[field] += (time.perf_counter() - start) * 1000
        if counter:
            stats[counter] += 1


class TimedConnection(sqlite3.Connection):
    def execute(self, *args, **kwargs):
        with timed("db_ms", "queries"):
            return super().execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        with timed("db_ms", "queries"):
            return super().executemany(*args, **kwargs)


def instrument(conn):
    """For PostgreSQL adapter connections (SQLite ones use TimedConnection as their factory)."""
    original = getattr(conn, "execute", None)
    if original is None:
        return conn

    def execute(*args, **kwargs):
        with timed("db_ms", "queries"):
            return original(*args, **kwargs)
    with contextlib.suppress(AttributeError):
        conn.execute = execute
    return conn


def _int(name, default):
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


def init(app) -> None:
    from flask import g, got_request_exception, request

    def start():
        g.perf_start = time.perf_counter()
        g.perf_token = _stats.set({"db_ms": 0.0, "queries": 0, "pdf_ms": 0.0} if request.endpoint in MONITORED else None)

    def finish(response):
        stats, begun = _stats.get(), g.get("perf_start")
        mode = (os.environ.get("PERF_LOG") or "all").lower()
        if stats is None or begun is None or mode == "off":
            return response
        ms = (time.perf_counter() - begun) * 1000
        pdf = "pdf" in request.endpoint and not request.endpoint.startswith("pdf_job")
        slow = ms >= (_int("PERF_SLOW_PDF_MS", 15000) if pdf else _int("PERF_SLOW_MS", 1500))
        failed = response.status_code >= 500
        if slow or failed or (mode == "all" and request.endpoint not in QUIET):
            line = {"event": "request", "endpoint": request.endpoint, "method": request.method, "status": response.status_code,
                    "ms": round(ms), "db_ms": round(stats["db_ms"]), "queries": stats["queries"], "pdf_ms": round(stats["pdf_ms"])}
            if slow:
                line["slow"] = True
            log.log(logging.WARNING if slow or failed else logging.INFO, json.dumps(line))
        return response

    def done(_exc):
        token = g.pop("perf_token", None)
        if token is not None:
            with contextlib.suppress(ValueError):
                _stats.reset(token)

    def failed(_sender, exception, **_extra):
        log.error(json.dumps({"event": "exception", "endpoint": request.endpoint, "type": type(exception).__name__}))

    app.before_request(start)
    app.after_request(finish)
    app.teardown_request(done)
    got_request_exception.connect(failed, app, weak=False)


# ---------- request figures and the platform Performance page (V179) ----------
SLOW_MS = 1500
_recent = deque(maxlen=2000)          # (rule, milliseconds, status); rules only, never ids, names or query strings
_started = time.time()


def summary(rows):
    times = sorted(r[1] for r in rows)
    pick = lambda q: round(times[min(len(times) - 1, int(q * len(times)))]) if times else 0
    by_rule = {}
    for rule, ms, _status in rows:
        by_rule.setdefault(rule, []).append(ms)
    slowest = sorted(((r, len(v), round(sum(v) / len(v)), round(max(v))) for r, v in by_rule.items()), key=lambda x: -x[2])[:10]
    return {"count": len(rows), "errors": sum(1 for r in rows if r[2] >= 500), "p50": pick(0.5), "p95": pick(0.95), "slowest": slowest,
            "up_minutes": round((time.time() - _started) / 60)}


def register(app, get_db, platform_admin_required, use_postgres, data_path):
    @app.before_request
    def _timer():
        g.sh_started = time.perf_counter()

    @app.after_request
    def _measure(response):
        if request.endpoint == "static":
            if response.status_code in (200, 304):       # short and safe: file names are not versioned
                response.headers["Cache-Control"] = "public, max-age=600, stale-while-revalidate=86400"
            return response
        started = g.pop("sh_started", None)
        if started is not None:
            ms = (time.perf_counter() - started) * 1000
            rule = request.url_rule.rule if request.url_rule else "(not found)"
            _recent.append((rule, ms, response.status_code))
            if ms >= SLOW_MS:
                app.logger.warning("slow request %s %s %sms status=%s", request.method, rule, round(ms), response.status_code)
        return response

    @app.route("/platform/performance/restore-drill", methods=["POST"])
    @platform_admin_required
    def platform_restore_drill():
        if use_postgres():
            flash("The restore test covers SQLite backups. Test PostgreSQL restores with your database provider.", "error")
        else:
            result = restore_drill.run(data_path, os.path.dirname(data_path))
            app.logger.warning("restore drill: %s", result["message"])
            flash(result["message"], "success" if result["ok"] else "error")
        return redirect(url_for("platform_performance"))

    @app.route("/platform/performance/refresh-fallback", methods=["POST"])
    @platform_admin_required
    def platform_refresh_fallback():
        import fallback_snapshot
        if not use_postgres():
            flash("There is no PostgreSQL to copy from: this site runs on SQLite.", "error")
        else:
            done, message = fallback_snapshot.refresh_from_postgres(os.path.dirname(data_path))
            flash(message, "success" if done else "error")
        return redirect(url_for("platform_performance"))

    @app.route("/platform/performance")
    @platform_admin_required
    def platform_performance():
        db = {"kind": "PostgreSQL" if use_postgres() else "SQLite", "ms": None, "size_mb": None, "conflicts": None}
        began = time.perf_counter()
        try:
            conn = get_db()
            try:
                conn.execute("SELECT 1").fetchone()
                db["ms"] = round((time.perf_counter() - began) * 1000)
                if use_postgres():
                    db["size_mb"] = round(conn.execute("SELECT pg_database_size(current_database()) AS n").fetchone()["n"] / 1048576, 1)
                elif os.path.isfile(data_path):
                    db["size_mb"] = round(os.path.getsize(data_path) / 1048576, 1)
                db["conflicts"] = conn.execute("SELECT COUNT(*) AS n FROM sync_conflicts").fetchone()["n"]
            finally:
                conn.close()
        except Exception:
            app.logger.warning("performance page: database check failed", exc_info=True)
        folder = os.path.dirname(data_path) or "."
        disk = shutil.disk_usage(folder) if os.path.isdir(folder) else None
        import fallback_snapshot
        return render_template("platform_performance.html", web=summary(list(_recent)), db=db, fallback_time=fallback_snapshot.taken_at(os.path.dirname(data_path)),
                               disk_pct=round(100 * disk.used / disk.total) if disk else None,
                               disk_free_mb=round(disk.free / 1048576) if disk else None)
