"""Teaching menus show only what the signed-in teacher can open, and change as soon as assignments change."""
import os, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(DATA_DIR=tempfile.mkdtemp(prefix="menu_"), SECRET_KEY="menu", BACKUP_SCHEDULER="0", DB_HEALTH_INTERVAL_HOURS="0", PERF_LOG="off")
os.environ.pop("DATABASE_URL", None)

import logging                                            # noqa: E402
logging.disable(logging.CRITICAL)
import app as A, db                                       # noqa: E402

PASS, FAIL = 0, []


def check(name, ok, extra=""):
    global PASS
    if ok:
        PASS += 1
    else:
        FAIL.append(name)
        print("FAIL:", name, str(extra)[:300])


c = db.get_db()
q = c.execute
school = q("SELECT id, tenant_id FROM schools ORDER BY id LIMIT 1").fetchone()
sid, tenant = school["id"], school["tenant_id"]
q("UPDATE schools SET activation_status='active'")
teacher = q("INSERT INTO users (school_id,tenant_id,username,password_hash,name,role,is_active) VALUES (?,?,'m_teacher','!','T','teacher',1)", (sid, tenant)).lastrowid
klass = q("INSERT INTO classes (school_id,name) VALUES (?, 'MENU 1')", (sid,)).lastrowid
subject = q("INSERT INTO subjects (school_id,name) VALUES (?, 'Menu subject')", (sid,)).lastrowid
c.commit()

cl = A.app.test_client()
with cl.session_transaction() as s:
    s.update(user_id=teacher, role="teacher", school_id=sid, tenant_id=tenant, name="T", _csrf_token="tok")
LINKS = {"classes": 'href="/my-class"', "attendance": 'href="/my-class/attendance"', "approval": 'href="/results/workflow"'}
OPENS = {"classes": "/my-class", "attendance": "/my-class/attendance", "approval": "/results/workflow"}


def expect(label, shown):
    html = cl.get("/dashboard").get_data(as_text=True)
    for name, link in LINKS.items():
        check(f"{label}: {name} link {'shown' if name in shown else 'hidden'}", (link in html) == (name in shown))
        r = cl.get(OPENS[name])
        sent_back = r.status_code == 302 and r.headers["Location"].endswith("/dashboard")
        check(f"{label}: {name} page agrees with the menu", sent_back != (name in shown), (r.status_code, r.headers.get("Location")))


expect("no assignment", set())
q("INSERT INTO class_subjects (class_id,subject_id,teacher_id) VALUES (?,?,?)", (klass, subject, teacher)); c.commit()
expect("subject teacher only", {"classes"})
q("UPDATE classes SET form_teacher_id=? WHERE id=?", (teacher, klass)); c.commit()
expect("class teacher", {"classes", "attendance", "approval"})
q("UPDATE classes SET form_teacher_id=NULL WHERE id=?", (klass,)); q("DELETE FROM class_subjects WHERE class_id=?", (klass,)); c.commit()
q("INSERT INTO result_workflow_permissions (school_id,tenant_id,user_id,permission,granted) VALUES (?,?,?,'result.review',1)", (sid, tenant, teacher)); c.commit()
expect("reviewer with no class", {"approval"})
c.close()

print(f"{PASS} checks passed, {len(FAIL)} failed")
sys.stdout.flush()
os._exit(1 if FAIL else 0)
