"""A published result keeps the grading scale it was published with, on every screen; reopening uses the new one."""
import csv, io, json, os, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(DATA_DIR=tempfile.mkdtemp(prefix="freeze_"), SECRET_KEY="freeze", BACKUP_SCHEDULER="0", DB_HEALTH_INTERVAL_HOURS="0", PERF_LOG="off")
os.environ.pop("DATABASE_URL", None)

import logging                                            # noqa: E402
logging.disable(logging.CRITICAL)
import app as A, db                                       # noqa: E402
from flask import session                                 # noqa: E402
from werkzeug.security import generate_password_hash      # noqa: E402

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
term = q("SELECT t.id, t.session_id FROM terms t JOIN sessions s ON s.id=t.session_id WHERE s.school_id=? AND t.is_active=1", (sid,)).fetchone()
admin = q("INSERT INTO users (school_id,tenant_id,username,password_hash,name,role,is_active) VALUES (?,?,?,?,?,'admin',1)",
          (sid, tenant, "f_admin", generate_password_hash("Pass1234!"), "Admin")).lastrowid


def scale(rows):
    q("DELETE FROM grade_scale WHERE school_id=?", (sid,))
    for grade, lo, hi, remark in rows:
        q("INSERT INTO grade_scale (school_id,grade,min_score,max_score,remark) VALUES (?,?,?,?,?)", (sid, grade, lo, hi, remark))
    c.commit()


OLD = [("A", 70, 100, "Excellent"), ("B", 60, 69.99, "Very Good"), ("C", 50, 59.99, "Good"), ("F", 0, 49.99, "Fail")]
NEW = [("A", 80, 100, "Excellent"), ("B", 70, 79.99, "Very Good"), ("C", 50, 69.99, "Good"), ("F", 0, 49.99, "Fail")]
scale(OLD)
subject = q("INSERT INTO subjects (school_id,name) VALUES (?, 'Freeze Maths')", (sid,)).lastrowid


def make_class(name):
    klass = q("INSERT INTO classes (school_id,name) VALUES (?,?)", (sid, name)).lastrowid
    q("INSERT INTO class_subjects (class_id,subject_id) VALUES (?,?)", (klass, subject))
    st = q("INSERT INTO students (school_id,tenant_id,class_id,first_name,last_name,admission_no,is_active) VALUES (?,?,?,?,?,?,1)",
           (sid, tenant, klass, "S", name, name)).lastrowid
    q("INSERT INTO scores (student_id,subject_id,term_id,ca1,ca2,exam) VALUES (?,?,?,15,15,38)", (st, subject, term["id"]))    # 68
    return klass, st


published, student = make_class("FROZEN")
open_class, open_student = make_class("OPEN")
teacher = q("INSERT INTO users (school_id,tenant_id,username,password_hash,name,role,is_active) VALUES (?,?,?,?,?,'teacher',1)",
            (sid, tenant, "f_teacher", generate_password_hash("Pass1234!"), "Teacher")).lastrowid
q("UPDATE classes SET form_teacher_id=? WHERE id=?", (teacher, published))
for permission in ("result.review", "result.approve", "result.publish", "result.reopen"):     # explicit grants, as the school would
    q("INSERT INTO result_workflow_permissions (school_id,tenant_id,user_id,permission,granted) VALUES (?,?,?,?,1)", (sid, tenant, admin, permission))
c.commit()

cl = A.app.test_client()
with cl.session_transaction() as s:
    s.update(user_id=admin, role="admin", school_id=sid, tenant_id=tenant, name="Admin", _csrf_token="tok")


tc = A.app.test_client()                      # the class teacher submits; the admin reviews, approves and publishes
with tc.session_transaction() as s:
    s.update(user_id=teacher, role="teacher", school_id=sid, tenant_id=tenant, name="Teacher", _csrf_token="tok")


def act(action, **data):
    return (tc if action == "submit" else cl).post(f"/results/workflow/{published}/{term['id']}/{action}", data={"csrf_token": "tok", **data})


for step in ("submit", "start_review", "approve", "publish"):
    act(step)
pub = lambda: q("SELECT status, sheet_snapshot FROM result_publication WHERE class_id=? AND term_id=?", (published, term["id"])).fetchone()
row = pub()
c.commit()
check("the workflow published it", row and row["status"] == "published", dict(row) if row else None)
check("the scale was saved with it", row and json.loads(row["sheet_snapshot"]).get("grade_bands"))


def grades(klass, st):
    """the grade this student gets on each kind of screen"""
    with A.app.test_request_context("/"):
        session["school_id"] = sid
        con = db.get_db()
        sheet = A.build_result_data(con, st, term["id"])
        broad = A.build_broadsheet_data(con, klass, term["id"])[1][0]["scores"][subject]["grade"]
        cum = A.build_cumulative_broadsheet_data(con, klass, term["session_id"])[2][0]["subjects"][subject]["grade"]
        trend = A.student_term_scores(con, sid, st, klass, term["id"])["subjects"]
        con.close()
    return (sheet["subjects"][0]["grade"], sheet["subjects"][0]["remark"], broad, cum, trend[0]["grade"],
            [b["min_score"] for b in sheet["rs"]["grading_scale"] if b["grade"] == "B"][0])


check("before the change both show B", grades(published, student)[0] == "B" and grades(open_class, open_student)[0] == "B")
scale(NEW)
check("published: sheet, remark, broadsheet, cumulative, history and printed key keep the old scale",
      grades(published, student) == ("B", "Very Good", "B", "B", "B", 60), grades(published, student))
check("unpublished results follow the new scale", grades(open_class, open_student) == ("C", "Good", "C", "C", "C", 70), grades(open_class, open_student))
page = cl.get(f"/api/profile/student/{student}/academic").get_json()
cells = [s for s in page["sections"] if s["type"] == "table"][0]["rows"][0]
check("the student profile agrees", "B" in cells, cells)
sheet_page = cl.get(f"/broadsheet/{published}?term_id={term['id']}")
check("broadsheet page opens", sheet_page.status_code == 200)

# start-up backfill: a result published before this change gets today's scale once, keeping its saved design
old_snapshot = {k: v for k, v in json.loads(pub()["sheet_snapshot"]).items() if k != "grade_bands"}
old_snapshot["marker"] = "keep me"
q("UPDATE result_publication SET sheet_snapshot=? WHERE class_id=? AND term_id=?", (json.dumps(old_snapshot), published, term["id"]))
c.commit()
A.freeze_legacy_published_sheets()
snap = json.loads(pub()["sheet_snapshot"])
check("backfill adds the scale and keeps the design", snap.get("marker") == "keep me" and len(snap["grade_bands"]) == 4)
c.commit()
scale(OLD)
A.freeze_legacy_published_sheets()
check("and never overwrites a saved scale", grades(published, student)[0] == "C", grades(published, student)[0])

# reopening drops the frozen scale; publishing again saves the one in force then
scale(NEW)
act("reopen", reason="Scale correction")
scale(OLD)
check("a reopened result follows today's scale", pub()["status"] != "published" and grades(published, student)[0] == "B", pub()["status"])
c.commit()
for step in ("submit", "start_review", "approve", "publish"):
    act(step)
scale(NEW)
check("publishing again freezes the new choice", pub()["status"] == "published" and grades(published, student)[0] == "B", pub()["status"])
c.close()

print(f"{PASS} checks passed, {len(FAIL)} failed")
sys.stdout.flush()
os._exit(1 if FAIL else 0)
