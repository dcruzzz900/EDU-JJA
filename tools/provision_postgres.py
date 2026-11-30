#!/usr/bin/env python3
"""Guarded PostgreSQL provisioning for My School Hub (production path).

The application refuses to start on PostgreSQL until ``app_schema_migrations`` exists:

    DATABASE_URL is set, but the PostgreSQL schema has not been provisioned
    (table app_schema_migrations not found).

This tool creates that schema. It is the production counterpart of
``tools/run_postgres_migrations_live.py`` (which only ever builds a throw-away scratch schema) and
applies the same reviewed artifacts in the same order:

    1. database/postgres/postgres_schema_base.sql
    2. database/postgres/postgres_schema_base_additions.sql
    3. migrations 100-187 (pg_migrations/postgres_migration_registry.py) through the real runner
    4. the generated SQL files (timestamp defaults, uniqueness, tenant / immutability / sync /
       tombstone / audit / business-rule triggers)

Guards
------
* Default mode is a READ-ONLY PLAN: it connects, classifies the target, prints what it would do and
  changes nothing. Writing requires ``--apply`` AND ``--confirm-database <name>`` where <name> must equal
  ``current_database()`` of the connection (so a wrong DATABASE_URL cannot be provisioned by accident).
* Only an EMPTY target schema is built from scratch. A schema that has tables/views/sequences but no
  ``app_schema_migrations`` is refused (the baseline uses CREATE TABLE IF NOT EXISTS and would silently
  merge into unknown state). Nothing is ever dropped, truncated or overwritten.
* An already-provisioned target is a no-op. A target that is behind the code (pending versions) is
  upgraded with the pending migrations only. A target whose recorded checksums differ from the code, or
  that records versions this code does not know (database ahead of code), is refused.
* Neon's pooled host (``-pooler``) is refused: use the DIRECT host.
* Everything runs in ONE transaction under a transaction-scoped advisory lock (the same key the
  migration runner uses). The runner's own commit is deferred, so ``app_schema_migrations`` becomes visible
  only when every stage and the final verification have passed. Any failure rolls back completely: the
  database is left exactly as it was found, never half-provisioned.
* The target is re-classified after the lock is taken, so two operators running this at once cannot both
  build the schema.
* Verification before COMMIT: recorded versions and checksums equal the registry, a second runner pass
  applies nothing, and the required tables/columns from postgres_required_schema.json exist.

Usage (repository root; needs ``pip install -r requirements-postgres.txt``):

    export DATABASE_URL='postgresql://USER:PW@ep-xxxx.region.aws.neon.tech/neondb?sslmode=require'  # DIRECT host
    python tools/provision_postgres.py                       # plan only (read-only)
    python tools/provision_postgres.py --check               # exit 0 provisioned, 1 needs provisioning
    python tools/provision_postgres.py --apply --confirm-database neondb

Exit codes: 0 ok / nothing to do, 1 (--check only) provisioning needed, 2 provisioning failed (rolled back),
3 configuration or connection problem, 4 refused by a guard.

The report (``--report PATH``) and all output are free of credentials.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
PG_DIR = ROOT / "database" / "postgres"
for _p in (str(ROOT), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pg_migrations.postgres_migrations import PostgresMigration, run_postgres_migrations  # noqa: E402
from pg_runtime.postgres_schema import validate_schema_shape  # noqa: E402
from pg_runtime.postgres_script import assert_isolated, execute_script, is_pooled_dsn, quote_schema  # noqa: E402
from run_postgres_migrations_live import (  # noqa: E402
    BASE_ADDITIONS_FILE,
    DEFAULT_SQL_FILES,
    LiveConn,
    describe_error,
    load_migrations,
)

EXIT_OK, EXIT_NEEDS_PROVISIONING, EXIT_FAILED, EXIT_CONFIG, EXIT_REFUSED = 0, 1, 2, 3, 4

BASE_FILE = "postgres_schema_base.sql"
MANIFEST_FILE = "postgres_required_schema.json"
MARKER_TABLE = "app_schema_migrations"          # the table db._check_postgres_ready() looks for
DEFAULT_LOCK_KEY = 731_113_001                   # same key as run_postgres_migrations(): serialises with it
SQLITE_ONLY_TABLES = frozenset({"schema_steps"})  # in the SQLite-derived manifest, never created on PostgreSQL

# target classifications
EMPTY, PROVISIONED, UPGRADABLE = "empty", "provisioned", "upgradable"
FOREIGN, CHECKSUM_MISMATCH, AHEAD = "foreign", "checksum_mismatch", "ahead"
REFUSED_STATES = {FOREIGN, CHECKSUM_MISMATCH, AHEAD}


class Refused(Exception):
    """A guard stopped the run before anything was changed."""


class StageError(Exception):
    """A provisioning stage failed; ``original`` keeps the underlying database error."""

    def __init__(self, stage: str, original: BaseException):
        super().__init__(f"{stage}: {original}")
        self.stage, self.original = stage, original


class DeferredCommitConn(LiveConn):
    """sqlite-style connection whose ``commit()`` is deferred.

    ``run_postgres_migrations`` commits when it succeeds. Provisioning must stay one transaction until the
    SQL files and the verification have also passed, so the runner's commit is swallowed here and the tool
    commits exactly once at the end. ``rollback()`` stays real.
    """

    def commit(self):  # noqa: D401 - intentionally a no-op
        self.deferred_commits = getattr(self, "deferred_commits", 0) + 1


# --------------------------------------------------------------------------- helpers
def scrub(text: str, dsn: str | None) -> str:
    """Remove the DSN password from any text before it is printed or written to a report."""
    if not dsn or not text:
        return text
    try:
        password = urlsplit(dsn).password
    except ValueError:
        password = None
    for secret in {password, unquote(password) if password else None}:
        if secret:
            text = text.replace(secret, "***")
    return text


def _plain(values) -> list:
    return [row[0] for row in values]


def target_info(raw) -> dict[str, str]:
    row = raw.cursor().execute("SELECT current_database()::text, current_user::text, current_setting('server_version')").fetchone()
    return {"database": row[0], "user": row[1], "server_version": row[2]}


def inspect_target(raw, schema: str, migs: list[PostgresMigration]) -> dict[str, Any]:
    """Classify the target schema without changing it. Reads only.

    Returns a dict with ``state`` (one of EMPTY, PROVISIONED, UPGRADABLE, FOREIGN, CHECKSUM_MISMATCH, AHEAD),
    the relation names found, and the applied / pending / mismatched / unknown migration versions.
    """
    out: dict[str, Any] = {"schema": schema, "schema_exists": False, "relations": [],
                           "applied": [], "pending": [], "mismatched": [], "unknown": []}
    exists = raw.cursor().execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,)).fetchone()
    if not exists:
        out["state"] = EMPTY
        out["pending"] = sorted(m.version for m in migs)
        return out
    out["schema_exists"] = True
    # tables, partitioned tables, views, materialized views, sequences, foreign tables
    out["relations"] = sorted(_plain(raw.cursor().execute(
        "SELECT c.relname::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relkind IN ('r','p','v','m','S','f')", (schema,)).fetchall()))
    if MARKER_TABLE not in out["relations"]:
        out["state"] = FOREIGN if out["relations"] else EMPTY
        out["pending"] = sorted(m.version for m in migs)
        return out

    rows = raw.cursor().execute(
        f"SELECT version, name, checksum FROM {quote_schema(schema)}.{MARKER_TABLE} ORDER BY version").fetchall()
    recorded = {int(r[0]): str(r[2]).strip() for r in rows}
    want = {m.version: m.checksum for m in migs}
    out["applied"] = sorted(v for v in recorded if v in want)
    out["unknown"] = sorted(v for v in recorded if v not in want)
    out["mismatched"] = sorted(v for v, c in recorded.items() if v in want and c != want[v])
    out["pending"] = sorted(v for v in want if v not in recorded)
    if out["mismatched"]:
        out["state"] = CHECKSUM_MISMATCH
    elif out["unknown"]:
        out["state"] = AHEAD
    else:
        out["state"] = UPGRADABLE if out["pending"] else PROVISIONED
    return out


def refusal_reason(state: dict[str, Any]) -> str:
    s = state["state"]
    if s == FOREIGN:
        sample = ", ".join(state["relations"][:6]) + (" ..." if len(state["relations"]) > 6 else "")
        return (f"schema {state['schema']!r} already contains {len(state['relations'])} relation(s) ({sample}) but no "
                f"{MARKER_TABLE}. It is not an empty database, so it will not be built over. Point DATABASE_URL at an "
                f"empty database (e.g. a fresh Neon branch/database), or inspect and resolve what is there first.")
    if s == CHECKSUM_MISMATCH:
        return (f"recorded checksum differs from this code for migration version(s) {state['mismatched']}. An applied "
                f"migration must never change; deploy the code that matches this database or add a new migration.")
    if s == AHEAD:
        return (f"database records migration version(s) {state['unknown']} that this code does not contain. The "
                f"database is ahead of this checkout; deploy the newer code instead of provisioning from this one.")
    return ""


def required_artifacts(sql_files: list[str]) -> list[str]:
    names = [BASE_FILE, BASE_ADDITIONS_FILE, MANIFEST_FILE, *sql_files]
    return [n for n in names if not (PG_DIR / n).is_file()]


# --------------------------------------------------------------------------- verification
def verify(raw, conn: LiveConn, migs: list[PostgresMigration], manifest: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Checks run BEFORE commit. Returns a list of problems (empty means verified)."""
    problems: list[dict[str, Any]] = []
    rows = raw.cursor().execute(f"SELECT version, checksum FROM {MARKER_TABLE} ORDER BY version").fetchall()
    got = {int(r[0]): str(r[1]).strip() for r in rows}
    want = {m.version: m.checksum for m in migs}
    if got != want:
        problems.append({"check": "recorded_migrations",
                         "missing": sorted(set(want) - set(got)), "unexpected": sorted(set(got) - set(want)),
                         "checksum_mismatch": sorted(v for v in want if v in got and got[v] != want[v])})
    again = run_postgres_migrations(conn, migs)
    if again:
        problems.append({"check": "second_runner_pass_is_noop", "applied_on_second_pass": again})
    if manifest is not None:
        required = {t: c for t, c in manifest["tables"].items() if t not in SQLITE_ONLY_TABLES}
        shape = validate_schema_shape(conn, required)
        if not shape["ok"]:
            problems.append({"check": "required_schema_shape", "missing_tables": shape["missing_tables"][:25],
                             "missing_columns": dict(list(shape["missing_columns"].items())[:25])})
    return problems


# --------------------------------------------------------------------------- the transaction
def provision(raw, *, schema: str, planned_state: str, migs: list[PostgresMigration], sql_files: list[str],
              manifest: dict[str, Any] | None, lock_key: int = DEFAULT_LOCK_KEY, lock_timeout_s: int = 30,
              stages: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Run the whole provisioning as ONE transaction; commit only after verification.

    Raises ``Refused`` (a guard tripped after the lock was taken) or ``StageError``; in both cases the
    transaction has been rolled back and the database is unchanged.
    """
    stages = stages if stages is not None else []
    quoted = quote_schema(schema)
    result: dict[str, Any] = {"applied_versions": []}

    def run_stage(name: str, fn):
        t0 = time.time()
        try:
            value = fn()
        except Refused:
            raise
        except Exception as exc:
            stages.append({"stage": name, "ok": False, "seconds": round(time.time() - t0, 3)})
            raise StageError(name, exc) from exc
        stages.append({"stage": name, "ok": True, "seconds": round(time.time() - t0, 3)})
        return value

    try:
        def lock_and_recheck():
            raw.cursor().execute(f"SET LOCAL lock_timeout = '{int(lock_timeout_s)}s'")
            raw.cursor().execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))
            current = inspect_target(raw, schema, migs)
            if current["state"] != planned_state:
                raise Refused(f"target changed while waiting for the lock (was {planned_state!r}, now "
                              f"{current['state']!r}); another provisioning run may have finished. Re-run to re-plan.")
            return current
        current = run_stage("lock_and_recheck", lock_and_recheck)

        def isolate():
            if not current["schema_exists"]:
                raw.cursor().execute(f"CREATE SCHEMA {quoted}")
            raw.cursor().execute(f"SET LOCAL search_path TO {quoted}")   # only this schema, no public fallback
            assert_isolated(raw, schema)
        run_stage("isolate_schema", isolate)

        if planned_state == EMPTY:
            run_stage("base", lambda: execute_script(raw, (PG_DIR / BASE_FILE).read_text(encoding="utf-8")))
            run_stage("base_additions",
                      lambda: execute_script(raw, (PG_DIR / BASE_ADDITIONS_FILE).read_text(encoding="utf-8")))

        conn = DeferredCommitConn(raw)
        result["applied_versions"] = run_stage(
            "migrations", lambda: run_postgres_migrations(conn, migs, lock_key=lock_key))

        for name in sql_files:
            def run_sql(n=name):
                assert_isolated(raw, schema)
                execute_script(raw, (PG_DIR / n).read_text(encoding="utf-8"))
            run_stage(f"sql:{name}", run_sql)

        problems = run_stage("verify", lambda: verify(raw, conn, migs, manifest))
        if problems:
            stages[-1]["ok"] = False
            result["problems"] = problems
            raise StageError("verify", RuntimeError("post-provisioning verification failed: "
                                                    + json.dumps(problems, default=str)[:1500]))
        raw.commit()
        stages.append({"stage": "commit", "ok": True, "seconds": 0.0})
    except BaseException:
        try:
            raw.rollback()
        except Exception:
            pass
        raise

    # What the application itself will check, from a fresh transaction with the default search_path.
    ready = raw.cursor().execute("SELECT to_regclass(%s)", (f"{quoted}.{MARKER_TABLE}",)).fetchone()
    raw.rollback()
    result["ready"] = bool(ready and ready[0] is not None)
    return result


# --------------------------------------------------------------------------- CLI
def _print_state(info: dict[str, str], state: dict[str, Any], migs: list[PostgresMigration]) -> None:
    print(f"target   : database {info['database']!r} (user {info['user']!r}, PostgreSQL {info['server_version']}), "
          f"schema {state['schema']!r}")
    print(f"state    : {state['state'].upper()}"
          + (f"  ({len(state['relations'])} relation(s) present)" if state["relations"] else ""))
    print(f"code     : {len(migs)} reviewed migrations ({migs[0].version}-{migs[-1].version})")
    if state["state"] in (UPGRADABLE, PROVISIONED):
        print(f"recorded : {len(state['applied'])} applied, {len(state['pending'])} pending")


def _plan_lines(state: dict[str, Any], migs: list[PostgresMigration], sql_files: list[str]) -> list[str]:
    steps = []
    if state["state"] == EMPTY:
        if not state["schema_exists"]:
            steps.append(f"create schema {state['schema']!r}")
        steps += [f"apply {BASE_FILE}", f"apply {BASE_ADDITIONS_FILE}"]
    steps.append(f"apply {len(state['pending'])} migration(s) through the migration runner")
    steps += [f"apply {n}" for n in sql_files]
    steps += ["verify (versions + checksums, runner no-op, required tables/columns)", "COMMIT once; any failure rolls back everything"]
    return steps


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_DSN"),
                    help="defaults to DATABASE_URL (or POSTGRES_DSN); must be the DIRECT host")
    ap.add_argument("--schema", default="public",
                    help="target schema (default: public, which is where the application looks)")
    ap.add_argument("--apply", action="store_true", help="actually provision; without it the run is a read-only plan")
    ap.add_argument("--confirm-database", metavar="NAME",
                    help="required with --apply: must equal the connected database's name")
    ap.add_argument("--check", action="store_true",
                    help="read-only; exit 0 if already provisioned, 1 if provisioning is needed (for deploy scripts)")
    ap.add_argument("--sql-files", nargs="*", default=list(DEFAULT_SQL_FILES),
                    help="generated SQL files applied after the migrations (default: the reviewed set, in order)")
    ap.add_argument("--lock-timeout", type=int, default=30, metavar="SECONDS",
                    help="fail instead of waiting longer than this for a table lock (default 30)")
    ap.add_argument("--skip-shape-check", action="store_true",
                    help="skip only the required-tables/columns comparison; for a diagnosed false positive")
    ap.add_argument("--report", metavar="PATH", help="write a JSON report (contains no credentials)")
    return ap


def main(argv: list[str] | None = None, *, connect=None) -> int:
    args = build_parser().parse_args(argv)
    dsn = args.dsn
    report: dict[str, Any] = {"tool": "provision_postgres", "started_at": datetime.now(timezone.utc).isoformat(),
                              "mode": "apply" if args.apply else "plan", "schema": args.schema, "stages": []}

    def finish(code: int) -> int:
        report["exit_code"] = code
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        if args.report:
            Path(args.report).write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
        return code

    def fail(message: str, code: int) -> int:
        report["error"] = scrub(message, dsn)
        print(scrub(message, dsn), file=sys.stderr)
        return finish(code)

    # ---- guards that need no database
    if not dsn:
        return fail("set DATABASE_URL (or pass --dsn) to the PostgreSQL DIRECT host", EXIT_CONFIG)
    if not dsn.startswith(("postgresql://", "postgres://")):
        return fail("DATABASE_URL must use postgresql:// or postgres://", EXIT_CONFIG)
    if is_pooled_dsn(dsn):
        return fail("refusing to run: the DSN uses Neon's pooled host (-pooler). Provisioning relies on session "
                    "settings and one long transaction that a transaction pooler does not guarantee. Use the DIRECT "
                    "host (the same hostname without '-pooler').", EXIT_REFUSED)
    try:
        quote_schema(args.schema)
    except ValueError as exc:
        return fail(str(exc), EXIT_CONFIG)
    if args.apply and not args.confirm_database:
        return fail("--apply requires --confirm-database <name> (run without --apply first to see the database name)",
                    EXIT_REFUSED)
    if args.apply and args.check:
        return fail("--check is read-only and cannot be combined with --apply", EXIT_CONFIG)
    if args.lock_timeout < 1:
        return fail("--lock-timeout must be at least 1 second", EXIT_CONFIG)
    missing = required_artifacts(args.sql_files)
    if missing:
        return fail("missing provisioning artifact(s) under database/postgres/: " + ", ".join(missing), EXIT_CONFIG)

    migs = load_migrations()
    manifest = None if args.skip_shape_check else json.loads((PG_DIR / MANIFEST_FILE).read_text(encoding="utf-8"))

    if connect is None:
        try:
            import psycopg
            from pg_runtime.postgres_dbapi import hybrid_row_factory
        except ImportError as exc:
            return fail(f"psycopg 3 is required: {exc}. Run: pip install -r requirements-postgres.txt", EXIT_CONFIG)

        def connect(target):
            return psycopg.connect(target, row_factory=hybrid_row_factory, prepare_threshold=0, connect_timeout=10)

    try:
        raw = connect(dsn)
    except Exception as exc:
        return fail(f"cannot connect: {describe_error(exc)}", EXIT_CONFIG)

    try:
        try:
            info = target_info(raw)
            state = inspect_target(raw, args.schema, migs)
            raw.rollback()                      # end the read transaction; take no locks into the write phase
        except Exception as exc:
            return fail(f"cannot inspect the target: {describe_error(exc)}", EXIT_CONFIG)
        report.update({"target": {**info, "schema": args.schema}, "state_before": state})
        _print_state(info, state, migs)

        if state["state"] in REFUSED_STATES:
            return fail("REFUSED: " + refusal_reason(state), EXIT_REFUSED)
        if state["state"] == PROVISIONED:
            print("nothing to do: the schema is already provisioned and matches this code.")
            return finish(EXIT_OK)
        if args.check:
            print("provisioning needed.")
            return finish(EXIT_NEEDS_PROVISIONING)

        print("plan     :")
        for step in _plan_lines(state, migs, args.sql_files):
            print(f"  - {step}")
        if not args.apply:
            print(f"\nnothing was changed (plan only). To provision:\n"
                  f"  python tools/provision_postgres.py --apply --confirm-database {info['database']}")
            return finish(EXIT_OK)
        if args.confirm_database != info["database"]:
            return fail(f"REFUSED: --confirm-database {args.confirm_database!r} does not match the connected database "
                        f"{info['database']!r}. Nothing was changed.", EXIT_REFUSED)

        print("\napplying (one transaction)...", flush=True)
        try:
            outcome = provision(raw, schema=args.schema, planned_state=state["state"], migs=migs,
                                sql_files=args.sql_files, manifest=manifest, lock_timeout_s=args.lock_timeout,
                                stages=report["stages"])
        except Refused as exc:
            return fail(f"REFUSED: {exc}. Nothing was changed.", EXIT_REFUSED)
        except StageError as exc:
            detail = describe_error(exc.original)
            report["failure"] = {"stage": exc.stage, "error": detail}
            return fail(f"FAILED at stage {exc.stage!r}: "
                        f"{detail.get('sqlstate', '')} {detail.get('primary') or detail.get('message')}\n"
                        f"The transaction was rolled back; the database is unchanged and "
                        f"{MARKER_TABLE} was NOT created.", EXIT_FAILED)
        except Exception as exc:  # unexpected: still rolled back by provision()
            return fail(f"FAILED: {describe_error(exc)}\nThe transaction was rolled back; the database is unchanged.",
                        EXIT_FAILED)

        report["applied_versions"] = outcome["applied_versions"]
        report["ready"] = outcome["ready"]
        print(f"provisioned: applied {len(outcome['applied_versions'])} migration(s); "
              f"{MARKER_TABLE} present: {outcome['ready']}")
        print("next: start the app with DATABASE_URL set (the pooled host is fine for the running app).")
        return finish(EXIT_OK if outcome["ready"] else EXIT_FAILED)
    finally:
        try:
            raw.rollback()
        except Exception:
            pass
        try:
            raw.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
