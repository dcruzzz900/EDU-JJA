# Provisioning the PostgreSQL schema (production)

When `DATABASE_URL` is set the app selects PostgreSQL and refuses to start until the schema exists:

> DATABASE_URL is set, but the PostgreSQL schema has not been provisioned (table app_schema_migrations not found).

`tools/provision_postgres.py` creates that schema. It applies the same reviewed artifacts, in the same order, as
`tools/run_postgres_migrations_live.py` (which only builds a throw-away scratch schema):

1. `postgres_schema_base.sql`, then `postgres_schema_base_additions.sql`
2. migrations 100-187 through `pg_migrations/postgres_migrations.py`
3. the generated SQL files: timestamp defaults, uniqueness, tenant / immutability / sync / tombstone / audit /
   business-rule triggers

## Use

```bash
pip install -r requirements-postgres.txt
export DATABASE_URL='postgresql://USER:PW@ep-xxxx.region.aws.neon.tech/neondb?sslmode=require'   # DIRECT host, no "-pooler"

python tools/provision_postgres.py                                    # 1. read-only plan; prints the database name
python tools/provision_postgres.py --apply --confirm-database neondb  # 2. provision
python tools/provision_postgres.py --check                            # exit 0 provisioned / 1 needed (deploy scripts)
```

Run it from a shell or a one-off job, not from the web start command. After it succeeds, run the app with the
POOLED host if you like; the app only checks that `app_schema_migrations` exists.

## Guards

| Guard | Behaviour |
|---|---|
| Default is a plan | No flag = connect, classify, print the plan, change nothing. |
| `--apply` needs `--confirm-database NAME` | `NAME` must equal `current_database()`, so a wrong `DATABASE_URL` cannot be provisioned by accident. |
| Only an empty schema is built | Any table/view/sequence present without `app_schema_migrations` is **refused** (exit 4). The baseline uses `CREATE TABLE IF NOT EXISTS` and would otherwise merge into unknown state. Nothing is ever dropped or truncated. |
| Already provisioned | No-op, exit 0. |
| Behind the code | Only the pending migrations and the SQL files are applied. |
| Checksum mismatch / database ahead of code | Refused (exit 4). Applied migrations must never change. |
| Pooled host (`-pooler`) | Refused (exit 4). |
| One transaction | Everything runs under the migration advisory lock in a single transaction. The runner's own commit is deferred, so `app_schema_migrations` appears only if every stage **and** the verification pass. Any failure rolls back completely; the app's readiness check keeps reporting "not provisioned", which is the true state. |
| Re-check under the lock | The target is classified again after the lock is taken, so two operators cannot both build it. |
| Verification before COMMIT | Recorded versions/checksums equal the registry; a second runner pass applies nothing; every table/column in `postgres_required_schema.json` exists (`schema_steps` is SQLite-only and excluded). |

Other options: `--schema NAME` (default `public`, which is where the app looks; a different schema is created and
isolated, but the app would then need a matching `search_path`), `--lock-timeout SECONDS`, `--report PATH`
(JSON, no credentials), `--skip-shape-check` (only for a diagnosed false positive in the shape comparison).

Exit codes: `0` ok / nothing to do, `1` (`--check`) needed, `2` failed and rolled back, `3` configuration or connection
problem, `4` refused by a guard.

## Recovering from a refusal on a non-empty database
If an earlier attempt left tables behind (for example the baseline was applied by hand), do **not** force it. Create a
fresh empty Neon branch/database and provision that, or inspect the existing objects and decide deliberately.

## What is and is not verified
`tests/postgres/test_provision_postgres.py` runs offline against a transactional fake. It proves the tool's own
logic (guards, ordering, deferred commit, full rollback on failure in any stage, no credentials in output). It does
**not** prove how Neon executes the SQL: that evidence is the first run against an empty Neon database, whose
`--report` output should be kept.
