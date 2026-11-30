# Provisioning the PostgreSQL schema

## The error this fixes

```
Error: DATABASE_URL is set, but the PostgreSQL schema has not been provisioned
(table app_schema_migrations not found). Provision it first with
`python tools/provision_postgres.py` (read-only plan by default); see docs/postgres/PROVISIONING.md.
```

**Meaning.** `DATABASE_URL` points at a PostgreSQL database (for example a new Neon branch) that is still empty.
In PostgreSQL mode the web app never builds the schema itself: `db.init_db()` only checks that the ledger table
`app_schema_migrations` exists and stops with this message if it does not. The schema is built once, separately,
by `tools/provision_postgres.py`.

## Steps

1. Use the **direct** Neon host (no `-pooler` in the name) with `?sslmode=require`:
   ```bash
   pip install -r requirements-postgres.txt
   export DATABASE_URL='postgresql://USER:PASSWORD@ep-xxxx.region.aws.neon.tech/neondb?sslmode=require'
   ```
2. **Plan** (read-only; the session is opened read-only, the server rejects any write):
   ```bash
   python tools/provision_postgres.py
   ```
   For an empty database it prints `state: EMPTY` and the steps it would run.
3. **Apply** (needs both flags):
   ```bash
   python tools/provision_postgres.py --apply --confirm-provision
   ```
4. Restart the web service. It may now use the **pooled** host (`-pooler`) in its `DATABASE_URL`.

Tool-only check with no database: `python tools/provision_postgres.py --check-artifacts`.

## What `--apply` does

Everything happens in **one transaction** in the connection's default schema (`public`, where the app looks):

1. `database/postgres/postgres_schema_base.sql`, then `postgres_schema_base_additions.sql` (empty schema only)
2. migrations 100-187 through `pg_migrations/postgres_migrations.py` (ledger: `app_schema_migrations`)
3. the generated SQL files: timestamp defaults, uniqueness, tenant / immutability / sync-timestamp / tombstone /
   audit-history / business-rule triggers
4. verification: a second runner pass applies nothing, and every table/column in
   `postgres_required_schema.json` exists

If any step fails the whole transaction is rolled back, so there is never a half-built schema to clean up.
A concurrent run waits on the same advisory lock the migration runner uses.

## States and exit codes

| State | Meaning | Plan | `--apply` |
|---|---|---|---|
| `EMPTY` | no tables | exit 1 | builds everything |
| `UPGRADABLE` | ledger exists, newer migrations pending | exit 1 | runs only pending migrations + SQL files |
| `PROVISIONED` | all migrations applied | exit 0 | nothing to do (exit 0) |
| `UNMANAGED` | tables exist but no ledger | exit 2 | **refuses**: not created by this tool |
| `DRIFT` | an applied migration's checksum changed | exit 2 | **refuses**: add a new migration instead |

Exit 3 = usage or connection problem (also: `--apply` through a `-pooler` host without `--allow-pooler`).

## Troubleshooting

* **`UNMANAGED`** - the database already has other tables. Provision an empty database or branch; do not point
  this at production data.
* **`FAILED at step ...`** - the error block shows SQLSTATE, message and hint. Nothing was created. Fix and re-run.
* **Shape check fails but you know why** - `--skip-shape-check` disables only that last verification.
* **Existing data in SQLite** - provisioning creates empty tables only. Copy data afterwards with
  `python tools/migrate_sqlite_to_postgres.py --sqlite instance/school.db` (dry run first).
* To rehearse without touching the real database use a scratch branch, or the scratch-schema runner
  `tools/run_postgres_migrations_live.py` (see `NEON_TESTING.md`).

Never commit a real `DATABASE_URL`; keep it in the host's environment settings.
