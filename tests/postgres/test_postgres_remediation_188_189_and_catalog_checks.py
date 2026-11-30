"""Regression tests for the Neon migration remediation (v100/v101 fixes, PG18-safe constraint checks,
immutable-row function ordering, baseline completion migrations 188/189)."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pg_migrations.postgres_catalog_checks import IMMUTABLE_ROW_FUNCTION_SQL, TABLE_CONSTRAINTS_SQL
from pg_migrations.postgres_migration_100_security_events import MIGRATION_STATEMENTS as V100
from pg_migrations.postgres_migration_188_complete_baseline_columns import BASELINE_COLUMNS, MIGRATION_STATEMENTS as V188
from pg_migrations.postgres_migration_189_complete_baseline_indexes import MIGRATION_STATEMENTS as V189
from pg_migrations.postgres_migration_registry import POSTGRES_MIGRATIONS
import static_schema_precheck as precheck


def _balanced(sql):
    depth = 0
    for ch in re.sub(r"'[^']*'", "''", sql):
        depth += (ch == "(") - (ch == ")")
        assert depth >= 0
    return depth == 0


def test_v100_create_table_is_syntactically_balanced():
    assert _balanced(V100[0])
    assert V100[0].rstrip().endswith(")")


def test_every_migration_statement_has_balanced_parentheses():
    import importlib
    for m in POSTGRES_MIGRATIONS:
        mod = importlib.import_module(m.apply.__module__)
        for st in mod.MIGRATION_STATEMENTS:
            if "$$" in st:
                continue
            assert _balanced(st), (m.version, st[:80])


def test_constraint_query_excludes_not_null_rows_and_keeps_real_constraints():
    assert "c.contype <> 'n'" in TABLE_CONSTRAINTS_SQL
    for kind in ("PRIMARY KEY", "UNIQUE", "FOREIGN KEY", "CHECK"):
        assert kind in TABLE_CONSTRAINTS_SQL
    assert TABLE_CONSTRAINTS_SQL.count("?") == 1


def test_immutable_function_defined_before_triggers_in_every_dependent_migration():
    import importlib
    for n, name in ((100, "security_events"), (142, "rbac_audit_log"), (143, "role_assignment_audit"),
                    (147, "score_audit"), (148, "subscription_history"), (150, "result_publication_audit")):
        mod = importlib.import_module(f"pg_migrations.postgres_migration_{n}_{name}")
        stmts = mod.MIGRATION_STATEMENTS
        fn = next(i for i, s in enumerate(stmts) if "FUNCTION app_reject_immutable_row" in s)
        trig = [i for i, s in enumerate(stmts) if s.lstrip().upper().startswith("CREATE TRIGGER")]
        assert all(fn < i for i in trig), n
    assert "RAISE EXCEPTION" in IMMUTABLE_ROW_FUNCTION_SQL and "TG_ARGV[0]" in IMMUTABLE_ROW_FUNCTION_SQL


def test_188_adds_only_additive_literal_default_columns():
    assert len(BASELINE_COLUMNS) == 226
    for table, column, pg_type, not_null, default in BASELINE_COLUMNS:
        assert pg_type in ("INTEGER", "TEXT", "DOUBLE PRECISION")
        if not_null:
            assert default is not None, (table, column)
    assert not any(re.search(r"\bDROP\s+(COLUMN|TABLE)\b", s, re.I) for s in V188)


def test_189_indexes_are_idempotent_and_follow_188():
    assert len(V189) == 30
    assert all("IF NOT EXISTS" in s for s in V189)
    versions = [m.version for m in POSTGRES_MIGRATIONS]
    assert versions.index(188) < versions.index(189)


def test_static_precheck_predicts_zero_parity_errors():
    actual, problems, _ = precheck.build_predicted_catalog()
    expected = precheck.parity.load_expected(precheck.PG_DIR / "postgres_effective_schema_snapshot.json")
    report = precheck.parity.build_report(expected, actual)
    assert problems == []
    assert report["summary"]["ERROR"] == 0, [f for f in report["findings"] if f["severity"] == "ERROR"][:5]
