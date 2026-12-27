# Hosting, storage and recovery

Only the Render setup is the one in use. The other profiles follow from the code but have **not been deployed or tested**.

## What every host needs
- Python with `requirements.txt`; Chromium for Playwright if you want browser-made PDFs.
- Start: `gunicorn app:app --workers 1 --threads 8 --timeout 120 --max-requests 2000 --max-requests-jitter 200 --bind 0.0.0.0:$PORT`
- A disk that survives deploys (`DATA_DIR`), unless both the database and the files are external.
- HTTPS in front, and `/healthz` as the health check.
- Run `python config_check.py` on a new host. The same warnings appear in the start-up log.
- **One instance only.** SQLite, the PDF queue, the screen-image cache and sign-in rate limits belong to one server.

## Essential settings
| Setting | Purpose |
|---|---|
| `SECRET_KEY` | long random text; changing it signs everyone out |
| `DATA_DIR` | folder on the persistent disk |
| `FLASK_ENV=production`, `SESSION_COOKIE_SECURE=1` | secure cookies |
| `DATABASE_URL` | only for PostgreSQL (for example Neon). Leave unset for SQLite |
| `STORAGE_BACKEND` | `local` (default), `r2` or `s3` |
| `BACKUP_ENCRYPTION_KEY` | optional, 16+ characters: encrypts off-site backups |

R2: `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`.
AWS S3 or compatible: `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_BUCKET`, `S3_REGION`, optional `S3_ENDPOINT_URL`.
Keep buckets private. Backups can use their own settings by adding `BACKUP_` in front.
PDF settings are in `PERFORMANCE_AND_PDF_WORKER.md`. PostgreSQL provisioning is in `docs/postgres/`.

## First start on a new, empty disk
On hosts with a persistent disk the app refuses to create a database by itself, so that a disk that failed to attach
is never mistaken for a new school. **For a genuinely new installation only**, set `ALLOW_DB_REINIT=1` for the first
start, then remove it. Never set it on the live site.

## Profiles
- **Render (current):** persistent disk at `/var/data`, `DATA_DIR=/var/data`, settings under Environment.
- **Railway:** attach a volume, set `DATA_DIR` to its mount path, set the start command above.
- **DigitalOcean or any VPS:** run the start command under systemd with a restart policy, bind to `127.0.0.1:8000`,
  put Nginx or Caddy in front for HTTPS, and keep `DATA_DIR` outside the code folder.
- **AWS:** an EC2 or Lightsail server is the VPS profile. Container services with temporary disks need PostgreSQL and
  S3 storage, and have not been tried.
- **Cloudflare in front:** optional. Cache only `/static/*`. Never add a rule that caches HTML, `/api/*` or `/screen-media/*`.

## Backup encryption
1. Create a key of 16 or more characters and **store it somewhere away from the host** (a password manager, or on paper
   in a safe place). Without it, encrypted backups cannot be recovered by anyone.
2. Set `BACKUP_ENCRYPTION_KEY`, redeploy, run a manual backup, and confirm it says verified.
3. Backups made earlier stay unencrypted and can still be restored.
4. If you change the key, keep the old one for as long as backups made with it are kept.

Only the off-site copy is encrypted; the copy on the server disk and uploaded photos are not encrypted by the app.

## Recovering on a new host
1. Deploy the code with the same storage settings and `BACKUP_ENCRYPTION_KEY`.
2. Easiest: download the newest `school_backup_*.sqlite` from the bucket. If it is encrypted:
   `BACKUP_ENCRYPTION_KEY=... python backup_crypto.py decrypt downloaded.sqlite restored.sqlite`
3. With the app stopped, place it at `$DATA_DIR/school.db` (remove old `school.db-wal` and `school.db-shm`).
4. Start the app and check school, student and score counts before anyone enters data.

Practise this once on a scratch machine. A backup is only proven when it has been restored.

## Rollback
Redeploy the previous commit. Before rolling back past encryption, note that older code cannot restore encrypted
backups by itself; decrypt them with `backup_crypto.py` from this version.
