# Testing the PostgreSQL migration on Neon

Goal of this first test: prove that the reviewed schema (base tables + migrations 100-187 + triggers)
builds on a real PostgreSQL server, and send back the report. The app itself still runs on SQLite
until the runtime switch (next stage) is done.

## 1. Use a throw-away Neon branch
In the Neon console create a branch (e.g. `pg-test`) of your project. Never point this test at production data.

## 2. Two connection strings
Neon gives each branch two hosts:
* **Direct** host (no `-pooler` in the name): use this for migrations and the live-run tool.
  The tool sets `search_path` through the connection `options` parameter, which, as far as I know,
  Neon's pooled (PgBouncer) endpoint does not accept.
* **Pooled** host (`-pooler` in the name): use this later for the running web app (many Gunicorn workers).
  The pool already sets `prepare_threshold=0`, which is what PgBouncer transaction mode needs.

Both strings need `?sslmode=require` (Neon's copied string already has it).

## 3. Run
```bash
pip install -r requirements-postgres.txt
export DATABASE_URL='postgresql://USER:PASSWORD@ep-xxxx.region.aws.neon.tech/neondb?sslmode=require'   # direct host

# validate inputs only (no database needed)
python tools/run_postgres_migrations_live.py --dry-run

# real run in a brand-new scratch schema; nothing existing is touched
python tools/run_postgres_migrations_live.py --confirm-scratch --mode each --out-dir live_run_output
```
`--mode each` lists every failing migration instead of stopping at the first. Add `--drop-schema` to remove
the scratch schema afterwards.

## 4. Send back
`live_run_output/live_run_report.txt` and `live_run_report.json` (plus the parity files). They contain no
credentials. Do not paste your connection string anywhere.

## 5. Next stages (after the live run is clean)
1. Wire `db.get_db()` to PostgreSQL when `DATABASE_URL` is set (SQLite stays the default).
2. Convert app SQL in batches (`python tools/pg_compat_audit.py --list`), starting with `app.py`.
3. Rehearse the data copy: `python tools/migrate_sqlite_to_postgres.py --sqlite instance/school.db` (dry run first).
