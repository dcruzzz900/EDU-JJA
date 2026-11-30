#!/usr/bin/env python3
"""Provision the PostgreSQL schema of School Result System on the database named by DATABASE_URL.

This is the tool behind the start-up error

    DATABASE_URL is set, but the PostgreSQL schema has not been provisioned
    (table app_schema_migrations not found).

The web app never builds the PostgreSQL schema itself (db.init_db only checks that it exists). This tool does it,
once per database, and again whenever a release adds migrations.

Default = READ-ONLY PLAN. Nothing is created or changed unless BOTH --apply and --confirm-provision are given.

    python tools/provision_postgres.py                                   # plan: what exists, what would run
    python tools/provision_postgres.py --apply --confirm-provision       # build / upgrade the schema
    python tools/provision_postgres.py --check-artifacts                 # no database; validate the shipped SQL/migrations

What --apply does (ONE transaction, in the connection's default schema - ``public`` on Neon, which is where the
web app looks): baseline (database/postgres/postgres_schema_base.sql + _additions.sql, empty schema only) ->
migrations 100-187 through the reviewed runner -> the generated defaults/uniqueness/trigger SQL files ->
verification (re-run is a no-op, required tables/columns present). Any failure rolls EVERYTHING back, so a failed
run never leaves a half-built schema behind. Applying again to an already provisioned database only runs pending
migrations.

Refuses (exit 2) rather than guess when the target schema already holds tables but has no ``app_schema_migrations``
ledger (unmanaged data), or when an already applied migration's checksum no longer matches the code.

Use the DIRECT Neon host (no "-pooler") with ?sslmode=require for --apply. The pooled host is for the running app.

Exit codes: 0 provisioned / up to date (or --apply succeeded) - 1 plan: work is pending - 2 refused or failed -
3 usage / connection problem.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PG_DIR = ROOT / "database" / "postgres"
for _p in (str(ROOT), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from pg_migrations.postgres_migrations import run_postgres_migrations  # noqa: E402
from pg_runtime.postgres_script import execute_script, is_pooled_dsn  # noqa: E402
from run_postgres_migrations_live import (  # noqa: E402
    BASE_ADDITIONS_FILE, DEFAULT_SQL_FILES, LiveConn, describe_error, dry_run, load_migrations,
)

BASE_FILE = "postgres_schema_base.sql"
REQUIRED_SCHEMA_FILE = "postgres_required_schema.json"
LOCK_KEY = 731_113_001          # same key as the migration runner: provisioning and app-side runs serialize

EMPTY, PROVISIONED, UPGRADABLE, UNMANAGED, DRIFT = "empty", "provisioned", "upgradable", "unmanaged", "drift"


# --------------------------------------------------------------------------- inspection (read-only)
def _first(row, key: str, index: int = 0):
    if row is None:
        return None
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return row[index]


def inspect_target(raw, migs) -> dict[str, Any]:
    """Describe the target database without changing it. ``migs`` are the PostgresMigration objects of this release."""
    cur = raw.cursor()
    version = _first(cur.execute("SHOW server_version").fetchone(), "server_version")
    schema = _first(cur.execute("SELECT current_schema()").fetchone(), "current_schema")
    tables = [_first(r, "relname") for r in cur.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = current_schema() AND c.relkind IN ('r','p') ORDER BY 1").fetchall()]
    has_ledger = "app_schema_migrations" in tables
    applied: dict[int, dict[str, str]] = {}
    if has_ledger:
        for r in cur.execute("SELECT version, name, checksum FROM app_schema_migrations ORDER BY version").fetchall():
            applied[int(_first(r, "version", 0))] = {"name": str(_first(r, "name", 1)),
                                                      "checksum": str(_first(r, "checksum", 2)).strip()}
    by_version = {m.version: m for m in migs}
    changed = sorted(v for v, a in applied.items() if v in by_version and a["checksum"] != by_version[v].checksum)
    unknown = sorted(v for v in applied if v not in by_version)
    pending = sorted(v for v in by_version if v not in applied)

    if has_ledger and changed:
        state = DRIFT
    elif has_ledger and pending:
        state = UPGRADABLE
    elif has_ledger:
        state = PROVISIONED
    elif tables:
        state = UNMANAGED
    else:
        state = EMPTY
    return {"server_version": version, "schema": schema, "tables": tables, "has_ledger": has_ledger,
            "applied": applied, "pending": pending, "changed": changed, "unknown_applied": unknown, "state": state}


def plan_lines(info: dict[str, Any], sql_files: list[str], total: int) -> list[str]:
    st, pending = info["state"], info["pending"]
    head = f"target: PostgreSQL {info['server_version']}, schema {info['schema']!r}, {len(info['tables'])} table(s)"
    if st == PROVISIONED:
        return [head, f"state: PROVISIONED - all {total} migrations applied; nothing to do."]
    if st == UPGRADABLE:
        return [head, f"state: UPGRADABLE - {len(info['applied'])}/{total} applied; pending {pending[0]}-{pending[-1]} "
                      f"({len(pending)} migration(s)).",
                "would run (one transaction): pending migrations, then the generated SQL files "
                f"({', '.join(sql_files)}), then verification."]
    if st == EMPTY:
        return [head, "state: EMPTY - schema has not been provisioned (this is what the application error means).",
                "would run (one transaction):",
                f"  1. {BASE_FILE}",
                f"  2. {BASE_ADDITIONS_FILE}",
                f"  3. migrations {pending[0]}-{pending[-1]} ({len(pending)} migrations, ledger table app_schema_migrations)",
                f"  4. {', '.join(sql_files)}",
                "  5. verification (re-run is a no-op; required tables/columns present)"]
    if st == UNMANAGED:
        return [head, "state: UNMANAGED - the schema already contains tables but no app_schema_migrations ledger.",
                "refusing to provision on top of data this tool did not create. Use an empty database/branch, or "
                "inspect the tables first:  " + ", ".join(info["tables"][:12]) + (" ..." if len(info["tables"]) > 12 else "")]
    return [head, f"state: DRIFT - applied migration(s) {info['changed']} no longer match the code (checksum changed).",
            "refusing to continue: published migrations must not be edited. Restore the original files or add a new migration."]


# --------------------------------------------------------------------------- apply (one transaction)
class _TxConn(LiveConn):
    """sqlite-style connection whose commit() is a no-op, so the migration runner cannot end the surrounding transaction."""

    def commit(self):  # noqa: D401 - intentionally does nothing; provision() commits once at the very end
        return None


def _read(name: str) -> str:
    return (PG_DIR / name).read_text(encoding="utf-8")


def provision(raw, migs, sql_files: list[str], *, skip_shape_check: bool = False) -> dict[str, Any]:
    """Build or upgrade the schema atomically. Commits only if every step and the verification pass.

    Returns a report dict; ``ok`` is False (and the transaction rolled back) on any failure."""
    report: dict[str, Any] = {"ok": False, "steps": []}
    step = "lock"
    try:
        raw.cursor().execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        info = inspect_target(raw, migs)                    # re-inspect under the lock: another run may have finished
        report["state_before"] = info["state"]
        if info["state"] in (UNMANAGED, DRIFT):
            report["error"] = "\n".join(plan_lines(info, sql_files, len(migs)))
            raw.rollback()
            return report
        conn = _TxConn(raw)

        if info["state"] == EMPTY:
            step = BASE_FILE
            execute_script(raw, _read(BASE_FILE))
            report["steps"].append(step)
            step = BASE_ADDITIONS_FILE
            execute_script(raw, _read(BASE_ADDITIONS_FILE))
            report["steps"].append(step)

        if info["state"] != PROVISIONED:
            step = "migrations"
            applied = run_postgres_migrations(conn, migs, lock_key=LOCK_KEY)
            report["applied_versions"] = applied
            report["steps"].append(f"migrations ({len(applied)} applied)")
            for name in sql_files:
                step = name
                execute_script(raw, _read(name))
                report["steps"].append(name)

        step = "verify: re-run is a no-op"
        again = run_postgres_migrations(conn, migs, lock_key=LOCK_KEY)
        if again:
            raise RuntimeError(f"verification failed: re-running applied {again}")
        report["steps"].append(step)

        if not skip_shape_check:
            step = "verify: required tables/columns"
            from pg_runtime.postgres_schema import validate_schema_shape
            manifest = json.loads(_read(REQUIRED_SCHEMA_FILE))
            shape = validate_schema_shape(conn, manifest["tables"])
            report["shape"] = {k: shape.get(k) for k in ("ok", "missing_tables", "missing_columns")}
            if not shape.get("ok"):
                raise RuntimeError("verification failed: required schema objects are missing: "
                                   + json.dumps(report["shape"], sort_keys=True)[:1500])
            report["steps"].append(step)

        raw.commit()
        report["ok"] = True
        return report
    except Exception as exc:
        try:
            raw.rollback()
        finally:
            report["failed_step"] = step
            report["error"] = describe_error(exc)
        return report


# --------------------------------------------------------------------------- CLI
def _target_label(dsn: str) -> str:
    u = urlsplit(dsn)                                        # never print the user name or password
    return f"{u.hostname or '?'}{u.path or ''}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_DSN"),
                    help="default: $DATABASE_URL")
    ap.add_argument("--apply", action="store_true", help="build / upgrade the schema (needs --confirm-provision)")
    ap.add_argument("--confirm-provision", action="store_true",
                    help="required with --apply: confirms this is the database the application will use")
    ap.add_argument("--sql-files", nargs="*", default=list(DEFAULT_SQL_FILES))
    ap.add_argument("--skip-shape-check", action="store_true",
                    help="do not fail --apply when the post-check against postgres_required_schema.json finds gaps")
    ap.add_argument("--allow-pooler", action="store_true", help="allow Neon's pooled (-pooler) host for --apply")
    ap.add_argument("--check-artifacts", action="store_true", help="validate the shipped SQL/migrations; no database")
    args = ap.parse_args(argv)

    if args.check_artifacts:
        return dry_run(args.sql_files)
    if not args.dsn:
        ap.error("set DATABASE_URL (or pass --dsn)")
    if not args.dsn.startswith(("postgresql://", "postgres://")):
        ap.error("the DSN must start with postgresql:// or postgres://")
    if args.apply and not args.confirm_provision:
        ap.error("--apply also needs --confirm-provision")
    if args.confirm_provision and not args.apply:
        ap.error("--confirm-provision only makes sense together with --apply")
    if args.apply and is_pooled_dsn(args.dsn) and not args.allow_pooler:
        print("refusing to --apply through Neon's pooled host (-pooler). Use the DIRECT host for provisioning "
              "(or pass --allow-pooler, at your own risk).", file=sys.stderr)
        return 3
    try:
        import psycopg
        from pg_runtime.postgres_dbapi import hybrid_row_factory
    except ImportError as exc:
        print(f"psycopg 3 is required: {exc}. Run: pip install -r requirements-postgres.txt", file=sys.stderr)
        return 3

    migs = load_migrations()
    try:
        raw = psycopg.connect(args.dsn, row_factory=hybrid_row_factory, prepare_threshold=0, connect_timeout=15)
    except Exception as exc:
        print(f"cannot connect to {_target_label(args.dsn)}: {describe_error(exc)}", file=sys.stderr)
        return 3

    try:
        if not args.apply:
            raw.read_only = True                              # the server itself rejects any write in plan mode
        info = inspect_target(raw, migs)
        print(f"database: {_target_label(args.dsn)}")
        print("\n".join(plan_lines(info, args.sql_files, len(migs))))
        if info["unknown_applied"]:
            print(f"note: ledger lists version(s) {info['unknown_applied']} that this release does not contain "
                  "(database is newer than the code).")
        if info["state"] in (UNMANAGED, DRIFT):
            return 2
        if not args.apply:
            raw.rollback()
            if info["state"] == PROVISIONED:
                return 0
            print("\nplan only - nothing was changed. To apply:  "
                  "python tools/provision_postgres.py --apply --confirm-provision")
            return 1
        if info["state"] == PROVISIONED:
            return 0
        raw.rollback()                                        # end the inspection transaction; provision() starts clean
        t0 = time.time()
        report = provision(raw, migs, args.sql_files, skip_shape_check=args.skip_shape_check)
        if report["ok"]:
            print(f"\nPROVISIONED in {time.time() - t0:.1f}s: " + "; ".join(report["steps"]))
            print("Restart the web service; init_db() will now find app_schema_migrations.")
            return 0
        print(f"\nFAILED at step {report.get('failed_step')!r}; the transaction was rolled back, "
              "nothing was created.", file=sys.stderr)
        print(json.dumps(report.get("error"), indent=2) if not isinstance(report.get("error"), str)
              else report["error"], file=sys.stderr)
        return 2
    finally:
        raw.close()


if __name__ == "__main__":
    raise SystemExit(main())
