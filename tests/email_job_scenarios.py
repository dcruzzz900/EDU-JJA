"""E-mailing a large class runs from the queue, reports progress, and never sends the same result twice."""
import os, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(DATA_DIR=tempfile.mkdtemp(prefix="email_"), SECRET_KEY="email", BACKUP_SCHEDULER="0",
                  DB_HEALTH_INTERVAL_HOURS="0", PERF_LOG="off", PDF_JOB_MODE="external")
os.environ.pop("DATABASE_URL", None)

import app as A, db, pdf_jobs, pdf_worker                  # noqa: E402

PASS, FAIL = 0, []


def check(name, ok, extra=""):
    global PASS
    if ok:
        PASS += 1
    else:
        FAIL.append(name)
        print("FAIL:", name, str(extra)[:300])


c = db.get_db()
u = c.execute("SELECT id, school_id FROM users WHERE role='admin' LIMIT 1").fetchone()
school = u["school_id"]
c.execute("UPDATE schools SET activation_status='active', smtp_host='smtp.example.invalid', smtp_from_email='s@example.invalid' WHERE id=?", (school,))
tenant = c.execute("SELECT tenant_id FROM schools WHERE id=?", (school,)).fetchone()[0]
term = c.execute("SELECT t.id FROM terms t JOIN sessions s ON s.id=t.session_id WHERE s.school_id=? AND t.is_active=1", (school,)).fetchone()[0]
klass = c.execute("INSERT INTO classes (school_id,name) VALUES (?, 'MAIL')", (school,)).lastrowid
subject = c.execute("INSERT INTO subjects (school_id,name) VALUES (?, 'Mail subject')", (school,)).lastrowid
c.execute("INSERT INTO class_subjects (class_id,subject_id) VALUES (?,?)", (klass, subject))
for i in range(14):
    st = c.execute("INSERT INTO students (school_id,class_id,first_name,last_name,admission_no,parent_email,is_active) VALUES (?,?,?,?,?,?,1)",
                   (school, klass, "M", f"L{i:02d}", f"ML-{i}", None if i < 2 else f"p{i}@example.invalid")).lastrowid
    c.execute("INSERT INTO scores (student_id,subject_id,term_id,ca1,ca2,exam) VALUES (?,?,?,10,10,40)", (st, subject, term))
c.execute("INSERT INTO result_publication(school_id,tenant_id,class_id,term_id,status,published_at) VALUES (?,?,?,?,'published',CURRENT_TIMESTAMP)",
          (school, tenant, klass, term))
c.commit()
c.close()

outbox, broken = [], set()


def fake_send(_school, to, *_a, **_k):
    if to in broken:
        return False, "refused"
    outbox.append(to)
    return True, "ok"


A.send_email = fake_send
admin = A.app.test_client()
with admin.session_transaction() as s:
    s.update(user_id=u["id"], role="admin", school_id=school, tenant_id=tenant, name="a", _csrf_token="tok")
store, _local = A._pdf_job_runtime()
os.makedirs(store.dir, exist_ok=True)


def press():
    open(pdf_worker.heartbeat_path(store), "w").close()          # "a worker is alive right now": the web request only queues
    return admin.post(f"/class/{klass}/email_results", data={"csrf_token": "tok"})

r = press()
check("a large class is queued, nothing is sent in the request", r.status_code == 302 and "/pdf-jobs/" in r.headers["Location"] and not outbox)
jid = r.headers["Location"].split("/pdf-jobs/")[1].split("?")[0]
check("pressing again returns the same task", jid in press().headers["Location"])
check("the progress page opens", admin.get(f"/pdf-jobs/{jid}").status_code == 200)

broken.update({"p5@example.invalid", "p9@example.invalid"})
pdf_jobs.run_job(store, store.claim_next(), A.render_pdf_job)
job = store.read(jid)
check("failures are reported in plain words", job["status"] == "failed" and job["error"].startswith("Sent 10. 2 could not be sent."), job)
check("progress reached every address", job.get("progress") == {"done": 12, "total": 12}, job.get("progress"))
broken.clear()
open(pdf_worker.heartbeat_path(store), "w").close()
admin.post(f"/pdf-jobs/{jid}/retry", data={"csrf_token": "tok"})
pdf_jobs.run_job(store, store.claim_next(), A.render_pdf_job)
job = store.read(jid)
check("retry completes", job["status"] == "completed" and job["result"] == {"sent": 12, "failed": 0, "no_email": 2}, job)
check("every parent got exactly one e-mail", sorted(outbox) == sorted(f"p{i}@example.invalid" for i in range(2, 14)), outbox)

# a server restart in the middle: the job is picked up again and the sent ones are not repeated
outbox.clear()
jid = press().headers["Location"].split("/pdf-jobs/")[1].split("?")[0]
claimed = store.claim_next()


def die_after_four(_school, to, *_a, **_k):
    if len(outbox) == 4:
        raise SystemExit("server stopped")
    outbox.append(to)
    return True, "ok"


A.send_email = die_after_four
try:
    A.render_pdf_job(claimed)
except BaseException:
    pass
A.send_email = fake_send
check("the interrupted job is still marked as running", store.read(jid)["status"] == "processing", store.read(jid))
pdf_jobs.drain(store, A.render_pdf_job)
check("it finishes after the restart", store.read(jid)["status"] == "completed", store.read(jid))
check("still exactly one e-mail each", len(outbox) == 12 and len(set(outbox)) == 12, len(outbox))

# permissions are checked again when the task runs
outbox.clear()
jid = press().headers["Location"].split("/pdf-jobs/")[1].split("?")[0]
c = db.get_db(); c.execute("UPDATE users SET is_active=0 WHERE id=?", (u["id"],)); c.commit(); c.close()
pdf_jobs.run_job(store, store.claim_next(), A.render_pdf_job)
check("a deactivated account sends nothing", store.read(jid)["status"] == "failed" and not outbox, store.read(jid))

print(f"{PASS} checks passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
