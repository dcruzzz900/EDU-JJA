"""Offline tests for tools/provision_postgres.py.

No PostgreSQL server is used. ``FakeRaw`` is a small TRANSACTIONAL fake: statements change a working copy of the
state, ``commit()`` publishes it, ``rollback()`` discards it. That is enough to prove the properties this tool
exists for (nothing is written without --apply + a matching database name, foreign databases are refused, and a
failure at ANY stage leaves no ``app_schema_migrations`` behind). It is NOT evidence of how Neon behaves: the
real evidence is a run against an empty Neon database.
"""
import copy
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import provision_postgres as prov  # noqa: E402
from pg_migrations.postgres_migrations import PostgresMigration  # noqa: E402

PASSWORD = "s3cr3t-pw"
DSN = f"postgresql://app_user:{PASSWORD}@ep-cool-1234.eu-central-1.aws.neon.tech/neondb?sslmode=require"
POOLED_DSN = DSN.replace("ep-cool-1234", "ep-cool-1234-pooler")
DB = "neondb"


# --------------------------------------------------------------------------- fakes
class FakeRaw:
    def __init__(self, *, rels=None, marker=None, schemas=("public",), fail_on=None, ignore_search_path=False):
        self.committed = {"schemas": set(schemas), "rels": {s: set() for s in schemas},
                          "marker": list(marker or []), "path": "public"}
        for schema, names in (rels or {}).items():
            self.committed["schemas"].add(schema)
            self.committed["rels"][schema] = set(names)
        if marker:
            self.committed["rels"].setdefault("public", set()).add("app_schema_migrations")
        self.working = None
        self.commits = self.rollbacks = 0
        self.log, self.locks, self.scripts = [], [], []
        self.fail_on = fail_on          # substring of a script / statement that must fail
        self.ignore_search_path = ignore_search_path
        self.closed = False

    # transaction model
    def _w(self):
        if self.working is None:
            self.working = copy.deepcopy(self.committed)
        return self.working

    def commit(self):
        self.commits += 1
        if self.working is not None:
            self.committed = self.working
            self.committed["path"] = "public"      # SET LOCAL ends with the transaction
        self.working = None

    def rollback(self):
        self.rollbacks += 1
        self.working = None

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed = True

    def snapshot(self):
        return copy.deepcopy(self.committed)


class FakeCursor:
    def __init__(self, raw):
        self.raw, self._rows = raw, []

    def close(self):
        pass

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def execute(self, sql, params=None, **_):
        raw, w = self.raw, self.raw._w()
        sql1 = " ".join(sql.split())
        raw.log.append(sql1)
        if raw.fail_on and raw.fail_on in sql1:
            raise RuntimeError(f"simulated failure in: {raw.fail_on}")
        path = w["path"]
        self._rows = []
        if "current_database()" in sql1:
            self._rows = [(DB, "app_user", "18.7")]
        elif "FROM pg_namespace" in sql1:
            self._rows = [(1,)] if params[0] in w["schemas"] else []
        elif "FROM pg_class c" in sql1:
            self._rows = [(n,) for n in sorted(w["rels"].get(params[0], ()))]
        elif sql1.startswith("SET LOCAL lock_timeout"):
            pass
        elif "pg_advisory_xact_lock" in sql1:
            raw.locks.append(params[0])
        elif sql1.startswith("CREATE SCHEMA"):
            name = re.search(r'CREATE SCHEMA "?(\w+)"?', sql1).group(1)
            w["schemas"].add(name)
            w["rels"].setdefault(name, set())
        elif sql1.startswith("SET LOCAL search_path TO"):
            if not raw.ignore_search_path:
                w["path"] = re.search(r'TO "?(\w+)"?', sql1).group(1)
        elif "current_schemas(false)" in sql1:
            self._rows = [(w["path"], [w["path"]] if not raw.ignore_search_path else ["public", "other"])]
        elif sql1.startswith("CREATE TABLE"):
            name = re.search(r"CREATE TABLE (?:IF NOT EXISTS )?\"?(\w+)", sql1).group(1)
            w["rels"].setdefault(path, set()).add(name)
        elif "FROM" in sql1 and "app_schema_migrations ORDER BY" in sql1 and sql1.startswith("SELECT version"):
            cols = 3 if "name" in sql1.split("FROM")[0] else 2
            rows = sorted(w["marker"])
            self._rows = [(r[0], r[1], r[2]) if cols == 3 else (r[0], r[2]) for r in rows]
        elif sql1.startswith("INSERT INTO app_schema_migrations"):
            w["marker"].append(tuple(params))
        elif "information_schema.tables" in sql1:
            table = params[-1]
            self._rows = [(table in w["rels"].get(path, ()),)]
        elif "information_schema.columns" in sql1:
            table = params[-1]
            self._rows = [("id",)] if table in w["rels"].get(path, ()) else []
        elif sql1.startswith("SELECT to_regclass"):
            schema, table = re.match(r'"?(\w+)"?\.(\w+)', params[0]).groups()
            self._rows = [(params[0] if table in w["rels"].get(schema, ()) else None,)]
        else:
            raise AssertionError(f"unexpected SQL in fake: {sql1}")
        return self


def make_migs(n=3):
    def mk(v):
        def apply(conn, v=v):
            conn.execute(f"CREATE TABLE IF NOT EXISTS feature_{v} (id integer)")
        return PostgresMigration(version=100 + v, name=f"m{v}", apply=apply, source=f"source-{v}")
    return [mk(v) for v in range(n)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Fake artifacts directory + fake script executor + fake migration list."""
    for name in (prov.BASE_FILE, prov.BASE_ADDITIONS_FILE, *prov.DEFAULT_SQL_FILES):
        (tmp_path / name).write_text(f"-- {name}\nCREATE TABLE IF NOT EXISTS t_{name.split('.')[0][-12:]} (id int);\n",
                                     encoding="utf-8")
    (tmp_path / prov.BASE_FILE).write_text("CREATE TABLE schools (id int);\n", encoding="utf-8")
    (tmp_path / prov.MANIFEST_FILE).write_text(json.dumps(
        {"tables": {"schools": ["id"], "schema_steps": ["id"], "feature_0": ["id"]}}), encoding="utf-8")
    monkeypatch.setattr(prov, "PG_DIR", tmp_path)
    monkeypatch.setattr(prov, "load_migrations", lambda: make_migs())

    def fake_execute_script(raw, text):
        raw.scripts.append(text.splitlines()[0])
        if raw.fail_on and raw.fail_on in text:
            raise RuntimeError(f"simulated failure in script: {raw.fail_on}")
        w, path = raw._w(), raw._w()["path"]
        for name in re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)", text):
            w["rels"].setdefault(path, set()).add(name)
    monkeypatch.setattr(prov, "execute_script", fake_execute_script)
    return tmp_path


def run(raw, *argv, dsn=DSN):
    return prov.main(["--dsn", dsn, *argv], connect=lambda _dsn: raw)


# --------------------------------------------------------------------------- guards before any connection
def test_pooled_host_is_refused_without_connecting(env, capsys):
    called = []
    rc = prov.main(["--dsn", POOLED_DSN, "--apply", "--confirm-database", DB],
                   connect=lambda d: called.append(d) or FakeRaw())
    assert rc == prov.EXIT_REFUSED and not called
    assert "DIRECT" in capsys.readouterr().err


def test_missing_dsn_and_bad_scheme_and_bad_schema(env, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_DSN", raising=False)
    assert prov.main([], connect=lambda d: FakeRaw()) == prov.EXIT_CONFIG
    assert prov.main(["--dsn", "mysql://x"], connect=lambda d: FakeRaw()) == prov.EXIT_CONFIG
    assert run(FakeRaw(), "--schema", 'bad"; DROP') == prov.EXIT_CONFIG


def test_apply_requires_confirm_database_flag(env):
    raw = FakeRaw()
    assert run(raw, "--apply") == prov.EXIT_REFUSED
    assert raw.commits == 0 and raw.log == []


def test_check_cannot_be_combined_with_apply(env):
    assert run(FakeRaw(), "--apply", "--check", "--confirm-database", DB) == prov.EXIT_CONFIG


def test_missing_artifact_is_a_config_error(env):
    (env / prov.BASE_ADDITIONS_FILE).unlink()
    assert run(FakeRaw()) == prov.EXIT_CONFIG


# --------------------------------------------------------------------------- plan / check are read-only
def test_plan_mode_changes_nothing_and_names_the_database(env, capsys):
    raw = FakeRaw()
    before = raw.snapshot()
    assert run(raw) == prov.EXIT_OK
    out = capsys.readouterr().out
    assert "plan only" in out and f"--confirm-database {DB}" in out and "EMPTY" in out
    assert raw.snapshot() == before and raw.commits == 0 and raw.scripts == [] and raw.locks == []
    assert not any(s.startswith(("CREATE", "INSERT")) for s in raw.log)


def test_check_exit_codes(env):
    assert run(FakeRaw(), "--check") == prov.EXIT_NEEDS_PROVISIONING
    ok = FakeRaw()
    assert run(ok, "--apply", "--confirm-database", DB) == prov.EXIT_OK
    assert run(ok, "--check") == prov.EXIT_OK
    assert run(FakeRaw(rels={"public": {"schools"}}), "--check") == prov.EXIT_REFUSED


def test_wrong_confirm_database_writes_nothing(env, capsys):
    raw = FakeRaw()
    before = raw.snapshot()
    assert run(raw, "--apply", "--confirm-database", "some_other_db") == prov.EXIT_REFUSED
    assert raw.snapshot() == before and raw.commits == 0 and raw.scripts == []
    assert "does not match" in capsys.readouterr().err


# --------------------------------------------------------------------------- refusals
def test_non_empty_database_without_marker_is_refused_even_with_confirmation(env, capsys):
    raw = FakeRaw(rels={"public": {"schools", "students"}})
    before = raw.snapshot()
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_REFUSED
    assert raw.snapshot() == before and raw.commits == 0 and raw.scripts == []
    err = capsys.readouterr().err
    assert "not an empty database" in err and "schools" in err


def test_checksum_mismatch_is_refused(env):
    migs = make_migs()
    marker = [(m.version, m.name, m.checksum) for m in migs]
    marker[1] = (marker[1][0], marker[1][1], "0" * 64)
    raw = FakeRaw(marker=marker)
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_REFUSED
    assert raw.commits == 0


def test_database_ahead_of_code_is_refused(env):
    migs = make_migs()
    marker = [(m.version, m.name, m.checksum) for m in migs] + [(999, "future", "f" * 64)]
    raw = FakeRaw(marker=marker)
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_REFUSED
    assert raw.commits == 0


# --------------------------------------------------------------------------- successful provisioning
def test_apply_on_empty_database_provisions_everything_in_one_commit(env, capsys, tmp_path):
    raw = FakeRaw()
    report = tmp_path / "report.json"
    assert run(raw, "--apply", "--confirm-database", DB, "--report", str(report)) == prov.EXIT_OK
    state = raw.snapshot()
    migs = make_migs()
    assert {r[0] for r in state["marker"]} == {m.version for m in migs}
    assert {r[2] for r in state["marker"]} == {m.checksum for m in migs}
    assert {"schools", "app_schema_migrations", "feature_0", "feature_2"} <= state["rels"]["public"]
    # exactly one commit, taken after everything else; the runner's own commit was deferred
    assert raw.commits == 1
    # base first, then additions, then the SQL files in the reviewed order
    assert raw.scripts[0].startswith("CREATE TABLE schools") or raw.scripts[0] == "CREATE TABLE schools (id int);"
    assert len(raw.scripts) == 2 + len(prov.DEFAULT_SQL_FILES)
    assert raw.locks and set(raw.locks) == {prov.DEFAULT_LOCK_KEY}
    data = json.loads(report.read_text())
    assert data["exit_code"] == 0 and data["ready"] is True and data["applied_versions"] == [100, 101, 102]
    names = [s["stage"] for s in data["stages"]]
    assert names[:3] == ["lock_and_recheck", "isolate_schema", "base"] and names[-2:] == ["verify", "commit"]
    assert PASSWORD not in capsys.readouterr().out + report.read_text()


def test_second_run_is_a_noop(env, capsys):
    raw = FakeRaw()
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_OK
    commits, scripts = raw.commits, list(raw.scripts)
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_OK
    assert raw.commits == commits and raw.scripts == scripts
    assert "already provisioned" in capsys.readouterr().out


def test_pending_migrations_are_applied_without_rebuilding_the_base(env):
    migs = make_migs()
    marker = [(m.version, m.name, m.checksum) for m in migs[:2]]
    raw = FakeRaw(rels={"public": {"schools", "feature_0", "feature_1"}}, marker=marker)
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_OK
    assert {r[0] for r in raw.snapshot()["marker"]} == {100, 101, 102}
    assert "feature_2" in raw.snapshot()["rels"]["public"]
    assert not any("CREATE TABLE schools" in s for s in raw.scripts)      # base was not re-applied
    assert len(raw.scripts) == len(prov.DEFAULT_SQL_FILES)


def test_custom_schema_is_created_and_isolated(env):
    raw = FakeRaw()
    assert run(raw, "--apply", "--confirm-database", DB, "--schema", "myschool") == prov.EXIT_OK
    state = raw.snapshot()
    assert "myschool" in state["schemas"]
    assert {"schools", "app_schema_migrations"} <= state["rels"]["myschool"]
    assert state["rels"]["public"] == set()                               # public untouched


# --------------------------------------------------------------------------- atomicity: failure leaves nothing behind
@pytest.mark.parametrize("fail_on", [
    "CREATE TABLE schools",                 # base
    "CREATE TABLE IF NOT EXISTS feature_1",  # a migration
    "postgres_tombstone_triggers",           # a late SQL file (after the migrations have all been recorded)
])
def test_failure_in_any_stage_rolls_back_completely(env, capsys, fail_on):
    if fail_on == "postgres_tombstone_triggers":
        (env / "postgres_tombstone_triggers.sql").write_text(
            "-- postgres_tombstone_triggers\nCREATE TABLE IF NOT EXISTS boom (id int);\n", encoding="utf-8")
    raw = FakeRaw(fail_on=fail_on)
    before = raw.snapshot()
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_FAILED
    assert raw.snapshot() == before, "partial provisioning leaked into the committed state"
    assert raw.commits == 0
    assert "app_schema_migrations" not in raw.snapshot()["rels"]["public"]
    assert "rolled back" in capsys.readouterr().err
    # and the application's readiness check still reports "not provisioned", which is the honest state
    assert run(raw, "--check") == prov.EXIT_NEEDS_PROVISIONING


def test_verification_failure_rolls_back(env, capsys):
    (env / prov.MANIFEST_FILE).write_text(json.dumps({"tables": {"ghost_table": ["id"]}}), encoding="utf-8")
    raw = FakeRaw()
    before = raw.snapshot()
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_FAILED
    assert raw.snapshot() == before and raw.commits == 0
    assert "required_schema_shape" in capsys.readouterr().err


def test_skip_shape_check_only_skips_the_shape_comparison(env):
    (env / prov.MANIFEST_FILE).write_text(json.dumps({"tables": {"ghost_table": ["id"]}}), encoding="utf-8")
    raw = FakeRaw()
    assert run(raw, "--apply", "--confirm-database", DB, "--skip-shape-check") == prov.EXIT_OK
    assert {r[0] for r in raw.snapshot()["marker"]} == {100, 101, 102}


def test_lost_schema_isolation_aborts_before_any_script(env):
    raw = FakeRaw(ignore_search_path=True)
    before = raw.snapshot()
    assert run(raw, "--apply", "--confirm-database", DB) == prov.EXIT_FAILED
    assert raw.snapshot() == before and raw.scripts == []


def test_state_change_while_waiting_for_the_lock_is_refused(env):
    """Two operators: the target stopped being EMPTY between the plan and taking the lock."""
    raw = FakeRaw(rels={"public": {"schools"}})
    with pytest.raises(prov.Refused):
        prov.provision(raw, schema="public", planned_state=prov.EMPTY, migs=make_migs(),
                       sql_files=list(prov.DEFAULT_SQL_FILES), manifest=None)
    assert raw.commits == 0 and raw.scripts == [] and raw.rollbacks >= 1


# --------------------------------------------------------------------------- secrets
def test_connection_errors_never_print_the_password(env, capsys):
    def boom(dsn):
        raise RuntimeError(f"could not connect using {dsn}")
    assert prov.main(["--dsn", DSN], connect=boom) == prov.EXIT_CONFIG
    captured = capsys.readouterr()
    assert PASSWORD not in captured.out + captured.err


def test_scrub_handles_percent_encoded_passwords():
    dsn = "postgresql://u:p%40ss%2Fword@host/db"
    assert "p@ss/word" not in prov.scrub("failed for p@ss/word and p%40ss%2Fword", dsn)


# --------------------------------------------------------------------------- deferred commit
def test_runner_commit_is_deferred_but_rollback_is_real():
    raw = FakeRaw()
    conn = prov.DeferredCommitConn(raw)
    conn.commit()
    assert raw.commits == 0 and conn.deferred_commits == 1
    conn.rollback()
    assert raw.rollbacks == 1


# --------------------------------------------------------------------------- real repository artifacts
def test_real_artifacts_and_registry_are_consistent():
    """Uses the REAL files (not the fixture): everything the tool applies exists and the registry is sane."""
    # PG_DIR may have been monkeypatched in other tests; resolve it from the module's own location.
    real_dir = ROOT / "database" / "postgres"
    for name in (prov.BASE_FILE, prov.BASE_ADDITIONS_FILE, prov.MANIFEST_FILE, *prov.DEFAULT_SQL_FILES):
        assert (real_dir / name).is_file(), name
    migs = prov.load_migrations()
    versions = [m.version for m in migs]
    assert versions == sorted(set(versions)) and versions[0] == 100 and versions[-1] == 187
    assert all(len(m.checksum) == 64 for m in migs)


def test_every_manifest_table_is_created_by_the_sql_or_is_listed_as_sqlite_only():
    """Guards SQLITE_ONLY_TABLES: a manifest table nothing creates would make verification fail forever."""
    real_dir = ROOT / "database" / "postgres"
    manifest = json.loads((real_dir / prov.MANIFEST_FILE).read_text(encoding="utf-8"))["tables"]
    text = (real_dir / prov.BASE_FILE).read_text(encoding="utf-8")
    text += (real_dir / prov.BASE_ADDITIONS_FILE).read_text(encoding="utf-8")
    for path in (ROOT / "pg_migrations").glob("postgres_migration_1*.py"):
        text += path.read_text(encoding="utf-8")
    created = set(re.findall(r'CREATE TABLE(?: IF NOT EXISTS)?\s+"?(\w+)', text, re.I))
    never_created = {t for t in manifest if t not in created}
    assert never_created == set(prov.SQLITE_ONLY_TABLES), never_created
