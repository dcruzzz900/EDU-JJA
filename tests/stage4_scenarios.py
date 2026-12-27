"""Stage 4: encrypted off-site backups and their restore, AWS S3 style settings, start-up configuration report."""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
DATA = tempfile.mkdtemp(prefix="stage4_")
os.environ.update(DATA_DIR=DATA, SECRET_KEY="stage4", BACKUP_SCHEDULER="0", DB_HEALTH_INTERVAL_HOURS="0", PERF_LOG="off")
os.environ.pop("DATABASE_URL", None)

import app as A, db as D                                              # noqa: E402
import backup_crypto, backup_restore as br, backup_service as bs, config_check       # noqa: E402
from fake_r2_backup import FakeR2                                     # noqa: E402
from file_storage import config as sc                                 # noqa: E402

PASS, FAIL = 0, []
PHRASE = "correct horse battery staple 2026"


def check(name, ok, extra=""):
    global PASS
    if ok:
        PASS += 1
    else:
        FAIL.append(name)
        print("FAIL:", name, str(extra)[:300])


def scalar(sql, args=()):
    c = D.get_db()
    try:
        row = c.execute(sql, args).fetchone()
        c.commit()
        return row[0] if row else None
    finally:
        c.close()


def manager_for(fake, key):
    env = {"BACKUP_R2_ACCOUNT_ID": "a", "BACKUP_R2_ACCESS_KEY_ID": "k" * 12, "BACKUP_R2_SECRET_ACCESS_KEY": "s" * 20,
           "BACKUP_R2_BUCKET": "b", **({"BACKUP_ENCRYPTION_KEY": key} if key else {})}
    cfg = bs.BackupConfig.from_env(D.DB_PATH, D.INSTANCE_DIR, env)
    cfg.min_free_bytes, cfg.verify_download = 0, True
    return bs.BackupManager(cfg, store=bs.R2BackupStore(fake, "b", cfg.r2.prefix, cfg.r2.encryption_key), sleep=lambda _s: None)


def drop_local(m, name):
    os.remove(m.path(name))


# file format: sizes around the chunk edges, then damage
for size in (0, 1, backup_crypto.CHUNK - 1, backup_crypto.CHUNK, backup_crypto.CHUNK + 1, 2 * backup_crypto.CHUNK + 7):
    src, enc, out = (os.path.join(DATA, n) for n in ("p", "e", "o"))
    open(src, "wb").write(os.urandom(size))
    backup_crypto.encrypt_file(src, enc, PHRASE)
    backup_crypto.decrypt_file(enc, out, PHRASE)
    check(f"round trip of {size} bytes", open(out, "rb").read() == open(src, "rb").read()
          and os.path.getsize(enc) == backup_crypto.encrypted_size(size))
whole = open(enc, "rb").read()
step = backup_crypto.CHUNK + backup_crypto.TAG
for label, data in (("a flipped bit", whole[:40] + bytes([whole[40] ^ 1]) + whole[41:]),
                    ("a file cut at a chunk edge", whole[:backup_crypto.HEADER + step]),
                    ("swapped chunks", whole[:22] + whole[22 + step:22 + 2 * step] + whole[22:22 + step] + whole[22 + 2 * step:])):
    open(enc, "wb").write(data)
    try:
        backup_crypto.decrypt_file(enc, out + "x", PHRASE)
        check(f"{label} is rejected", False)
    except backup_crypto.CryptoError:
        check(f"{label} is rejected and leaves nothing behind", not os.path.exists(out + "x"))

# a plain backup made before encryption was switched on
fake = FakeR2()
plain = manager_for(fake, "")
old = plain.run_backup("manual")
check("unencrypted backup still works", old["ok"], old)
check("and is stored as before", next(v for (b, k), v in fake.objects.items() if k.endswith(old["name"]))["Body"][:6] == b"SQLite")

m = manager_for(fake, PHRASE)
scalar("UPDATE schools SET name='Before backup'")
new = m.run_backup("manual")
check("encrypted backup is uploaded and verified", new["ok"], new)
stored = next(v for (b, k), v in fake.objects.items() if k.endswith(new["name"]))
check("the stored object is unreadable", stored["Body"][:6] == backup_crypto.MAGIC and b"Before backup" not in stored["Body"]
      and b"SQLite format" not in stored["Body"])
check("no temporary files are left", not [f for f in os.listdir(m.cfg.backup_dir) if f.endswith((".enc.partial", ".dec.partial"))])
check("the local copy stays a normal database", open(m.path(new["name"]), "rb").read(6) == b"SQLite")

# the server disk is lost: restore from the encrypted off-site copy
drop_local(m, new["name"])
scalar("UPDATE schools SET name='After backup'")
res = br.restore_backup(manager_for(fake, "a completely different passphrase"), new["name"], "r2", actor="t")
check("the wrong key cannot restore, and the live data is untouched", not res["ok"] and scalar("SELECT name FROM schools") == "After backup", res)
res = br.restore_backup(manager_for(fake, ""), new["name"], "r2", actor="t")
check("a missing key gives a clear message", not res["ok"] and "BACKUP_ENCRYPTION_KEY" in res["message"], res)
res = br.restore_backup(m, new["name"], "r2", actor="t")
check("the right key restores the data", res["ok"] and scalar("SELECT name FROM schools") == "Before backup", res)
drop_local(m, old["name"]) if os.path.exists(m.path(old["name"])) else None
res = br.restore_backup(m, old["name"], "r2", actor="t")
check("an old unencrypted backup still restores", res["ok"], res)

# recovery without the app
src = os.path.join(DATA, "fromcloud")
open(src, "wb").write(stored["Body"])
p = subprocess.run([sys.executable, os.path.join(ROOT, "backup_crypto.py"), "decrypt", src, src + ".db"],
                   env={**os.environ, "BACKUP_ENCRYPTION_KEY": PHRASE}, capture_output=True, text=True)
check("command-line recovery works", p.returncode == 0 and open(src + ".db", "rb").read(6) == b"SQLite", p.stderr)

# a key that is too short must never lead to a readable upload
short = FakeR2()
env = {"R2_ACCOUNT_ID": "a", "R2_ACCESS_KEY_ID": "k" * 12, "R2_SECRET_ACCESS_KEY": "s" * 20, "R2_BUCKET": "b", "BACKUP_ENCRYPTION_KEY": "short"}
try:
    bs.R2BackupStore.from_settings(bs.BackupConfig.from_env(D.DB_PATH, D.INSTANCE_DIR, env).r2)
    check("a short key is refused", False)
except bs.BackupError:
    check("a short key is refused", True)

# AWS S3 style settings
s3 = {"S3_ACCESS_KEY_ID": "k", "S3_SECRET_ACCESS_KEY": "s", "S3_BUCKET": "bk", "S3_REGION": "eu-west-1"}
st = sc.s3_settings(s3)
check("S3 file storage uses the region's endpoint", st["endpoint_url"] == "https://s3.eu-west-1.amazonaws.com" and st["region"] == "eu-west-1")
import types                                                           # noqa: E402
made = []                                                              # stand-in for boto3 (no network in tests)
boto, botocore, conf = types.ModuleType("boto3"), types.ModuleType("botocore"), types.ModuleType("botocore.config")
boto.client = lambda *a, **k: made.append(k) or object()
conf.Config = lambda **k: k
real = {n: sys.modules.get(n) for n in ("boto3", "botocore", "botocore.config")}
sys.modules.update({"boto3": boto, "botocore": botocore, "botocore.config": conf})
sc.build_storage(sc.default_roots(DATA), {**s3, "STORAGE_BACKEND": "s3"})
sc.build_storage(sc.default_roots(DATA), {"STORAGE_BACKEND": "r2", "R2_ACCOUNT_ID": "a", "R2_ACCESS_KEY_ID": "k",
                                          "R2_SECRET_ACCESS_KEY": "s", "R2_BUCKET": "b"})
check("file storage passes the S3 region, and keeps 'auto' for R2", [k["region_name"] for k in made] == ["eu-west-1", "auto"], made)
for name, module in real.items():
    sys.modules.pop(name, None) if module is None else sys.modules.__setitem__(name, module)
r2 = bs.BackupConfig.from_env(D.DB_PATH, D.INSTANCE_DIR, s3).r2
check("backups can go to S3", r2 and r2.region == "eu-west-1" and r2.endpoint_url == "https://s3.eu-west-1.amazonaws.com")
same = bs.BackupConfig.from_env(D.DB_PATH, D.INSTANCE_DIR, {"R2_ACCOUNT_ID": "acct", "R2_ACCESS_KEY_ID": "k", "R2_SECRET_ACCESS_KEY": "s", "R2_BUCKET": "b"}).r2
check("existing R2 settings are unchanged", same.endpoint_url == "https://acct.r2.cloudflarestorage.com" and same.region == "auto")

# configuration report
found = config_check.problems({"FLASK_ENV": "production", "PDF_CLASS_ENGINE": "fast", "BACKUP_ENCRYPTION_KEY": "short", "DATABASE_URL": "mysql://u:pw@h/d"})
check("problems are reported", len(found) == 5, found)
check("values are never printed", not any("short\"" in t or "pw@" in t or "mysql" in t for t in found))
check("a good configuration is quiet", config_check.problems({"FLASK_ENV": "production", "SECRET_KEY": "x", "DATA_DIR": "/var/data",
      "R2_BUCKET": "b", "BACKUP_ENCRYPTION_KEY": PHRASE}) == [])

print(f"{PASS} checks passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
