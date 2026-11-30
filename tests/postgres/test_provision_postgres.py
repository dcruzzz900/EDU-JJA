"""Offline tests for tools/provision_postgres.py (no PostgreSQL server, no psycopg needed).

The fakes model only what the tool relies on: catalog lookups for inspection, and the order / atomicity of the
provisioning steps. They are NOT evidence of how Neon behaves; the real proof is running the tool against Neon.
"""
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import provision_postgres as prov  # noqa: E402

MIGS = prov.load_migrations()


class FakeCursor:
    def __init__(self, raw):
        self.raw, self.rows = raw, []

    def execute(self, sql, params=None, **kw):
        self.raw.log.append(sql)
        if "SHOW server_version" in sql:
            self.rows = [{"server_version": "18.7"}]
        elif "current_schema()" in sql and "pg_class" not in sql:
            self.rows = [{"current_schema": "public"}]
        elif "FROM pg_class" in sql:
            self.rows = [{"relname": t} for t in self.raw.tables]
        elif "FROM app_schema_migrations" in sql:
            self.rows = [{"version": v, "name": n, "checksum": c} for v, n, c in self.raw.ledger]
        else:
            self.rows = []
        return self

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class FakeRaw:
    def __init__(self, tables=(), ledger=()):
        self.tables, self.ledger = list(tables), list(ledger)
        self.log, self.commits, self.rollbacks = [], 0, 0

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def ledger_for(migs):
    return [(m.version, m.name, m.checksum) for m in migs]


# ------------------------------------------------------------------ classification
def test_empty_schema_is_empty():
    info = prov.inspect_target(FakeRaw(), MIGS)
    assert info["state"] == prov.EMPTY and info["pending"] == [m.version for m in MIGS]


def test_fully_applied_is_provisioned():
    info = prov.inspect_target(FakeRaw(["schools", "app_schema_migrations"], ledger_for(MIGS)), MIGS)
    assert info["state"] == prov.PROVISIONED and info["pending"] == []


def test_partially_applied_is_upgradable():
    info = prov.inspect_target(FakeRaw(["app_schema_migrations"], ledger_for(MIGS[:-3])), MIGS)
    assert info["state"] == prov.UPGRADABLE and info["pending"] == [m.version for m in MIGS[-3:]]


def test_tables_without_ledger_are_unmanaged():
    info = prov.inspect_target(FakeRaw(["some_other_app_table"]), MIGS)
    assert info["state"] == prov.UNMANAGED


def test_changed_checksum_is_drift():
    led = ledger_for(MIGS)
    led[5] = (led[5][0], led[5][1], "0" * 64)
    info = prov.inspect_target(FakeRaw(["app_schema_migrations"], led), MIGS)
    assert info["state"] == prov.DRIFT and info["changed"] == [led[5][0]]


def test_plan_text_for_empty_names_the_steps_and_the_error_meaning():
    info = prov.inspect_target(FakeRaw(), MIGS)
    text = "\n".join(prov.plan_lines(info, list(prov.DEFAULT_SQL_FILES), len(MIGS)))
    assert "has not been provisioned" in text and prov.BASE_FILE in text and prov.BASE_ADDITIONS_FILE in text
    assert "100-187" in text


# ------------------------------------------------------------------ provisioning order and atomicity
class Patch:
    """Tiny stand-in for monkeypatch (no pytest fixtures needed)."""

    def __init__(self, **attrs):
        self.attrs, self.old = attrs, {}

    def __enter__(self):
        for k, v in self.attrs.items():
            self.old[k] = getattr(prov, k)
            setattr(prov, k, v)

    def __exit__(self, *exc):
        for k, v in self.old.items():
            setattr(prov, k, v)


def run_provision(raw, fail_on=None, shape_ok=True):
    events = []

    def fake_script(r, text, **kw):
        events.append(("sql", text[:40]))
        if fail_on is not None and fail_on in text:
            raise RuntimeError("boom")

    calls = {"n": 0}

    def fake_runner(conn, migs, lock_key=None):
        calls["n"] += 1
        events.append(("migrations", calls["n"]))
        return [m.version for m in migs] if calls["n"] == 1 else []

    def fake_shape(conn, tables, schema=None):
        events.append(("shape",))
        return {"ok": shape_ok, "missing_tables": [] if shape_ok else ["x"], "missing_columns": {}}

    import pg_runtime.postgres_schema as ps
    old_shape = ps.validate_schema_shape
    ps.validate_schema_shape = fake_shape
    try:
        with Patch(execute_script=fake_script, run_postgres_migrations=fake_runner):
            rep = prov.provision(raw, MIGS, list(prov.DEFAULT_SQL_FILES))
    finally:
        ps.validate_schema_shape = old_shape
    return rep, events


def test_provision_on_empty_runs_base_then_migrations_then_sql_and_commits_once():
    raw = FakeRaw()
    rep, events = run_provision(raw)
    assert rep["ok"] is True
    kinds = [e[0] for e in events]
    assert kinds[:2] == ["sql", "sql"]                       # baseline + additions
    assert kinds[2] == "migrations" and events[2][1] == 1
    assert kinds[3:3 + len(prov.DEFAULT_SQL_FILES)] == ["sql"] * len(prov.DEFAULT_SQL_FILES)
    assert ("migrations", 2) in events and ("shape",) in events
    assert raw.commits == 1 and raw.rollbacks == 0
    assert any("pg_advisory_xact_lock" in s for s in raw.log)


def test_failure_in_any_step_rolls_back_and_never_commits():
    raw = FakeRaw()
    rep, _ = run_provision(raw, fail_on="CREATE TABLE IF NOT EXISTS schools")   # first script fails
    assert rep["ok"] is False and raw.commits == 0 and raw.rollbacks >= 1
    assert rep["failed_step"] == prov.BASE_FILE


def test_failed_shape_check_rolls_back():
    raw = FakeRaw()
    rep, _ = run_provision(raw, shape_ok=False)
    assert rep["ok"] is False and raw.commits == 0 and rep["failed_step"] == "verify: required tables/columns"


def test_unmanaged_target_is_refused_without_running_anything():
    raw = FakeRaw(["foreign_table"])
    rep, events = run_provision(raw)
    assert rep["ok"] is False and events == [] and raw.commits == 0


def test_upgrade_skips_baseline():
    raw = FakeRaw(["app_schema_migrations"], ledger_for(MIGS[:-2]))
    rep, events = run_provision(raw)
    assert rep["ok"] is True and events[0] == ("migrations", 1)


# ------------------------------------------------------------------ CLI guards
def raises_exit(argv):
    try:
        prov.main(argv)
    except SystemExit as exc:
        return exc.code
    return None


def test_apply_requires_confirmation_and_confirmation_requires_apply():
    dsn = "postgresql://u:p@ep-x.neon.tech/db"
    assert raises_exit(["--dsn", dsn, "--apply"]) == 2
    assert raises_exit(["--dsn", dsn, "--confirm-provision"]) == 2


def test_apply_refuses_pooled_host():
    assert prov.main(["--dsn", "postgresql://u:p@ep-x-pooler.neon.tech/db", "--apply", "--confirm-provision"]) == 3


def test_bad_scheme_rejected():
    assert raises_exit(["--dsn", "mysql://u:p@h/db"]) == 2


def test_target_label_hides_credentials():
    label = prov._target_label("postgresql://user:secret@ep-x.neon.tech/neondb?sslmode=require")
    assert "secret" not in label and "user" not in label and label == "ep-x.neon.tech/neondb"


def test_check_artifacts_needs_no_database():
    assert prov.main(["--check-artifacts"]) == 0


# ------------------------------------------------------------------ the application error points at the tool
def test_db_error_message_points_at_tool_and_doc():
    text = (ROOT / "db.py").read_text(encoding="utf-8")
    assert "tools/provision_postgres.py" in text and "docs/postgres/PROVISIONING.md" in text
    assert (ROOT / "docs" / "postgres" / "PROVISIONING.md").exists()
