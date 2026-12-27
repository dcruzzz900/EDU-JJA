"""Stage 2: dashboard/alert statistics are identical to the previous one-query-per-score code, with a bounded query count."""
import os, random, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(DATA_DIR=tempfile.mkdtemp(prefix="stage2_"), SECRET_KEY="stage2", BACKUP_SCHEDULER="0",
                  DB_HEALTH_INTERVAL_HOURS="0", PERF_LOG="off")
os.environ.pop("DATABASE_URL", None)

import app as A, db                                        # noqa: E402

PASS, FAIL = 0, []


def check(name, ok, extra=""):
    global PASS
    if ok:
        PASS += 1
    else:
        FAIL.append(name)
        print("FAIL:", name, extra)


def legacy_class_stats(conn, school_id, class_id, term_id):
    """Per-class, per-term academic performance summary for dashboard analytics. Reuses the
    same subject-score totalling (compute_total) and the same "Overall Grade" classification
    (grade_for on the student's average, exactly as build_broadsheet_data/the result sheet
    already do) rather than inventing a separate pass-mark concept. A student with no subject
    scores recorded this term is counted in `not_assessed`, never silently as a fail; only
    students who have at least one score contribute to passed/failed/avg_score."""
    subject_ids = [r["id"] for r in conn.execute(
        "SELECT s.id FROM subjects s JOIN class_subjects cs ON cs.subject_id=s.id WHERE cs.class_id=?",
        (class_id,)
    ).fetchall()]
    term_row = conn.execute("SELECT session_id FROM terms WHERE id=?", (term_id,)).fetchone()
    session_id = term_row["session_id"] if term_row else None
    students = conn.execute(
        "SELECT s.id FROM students s LEFT JOIN enrollments e ON e.student_id=s.id AND e.session_id=? "
        "WHERE COALESCE(e.class_id, s.class_id)=? AND s.is_active=1", (session_id, class_id)
    ).fetchall()
    fail_grade = A._fail_grade(conn, school_id)

    assessed = passed = failed = 0
    score_sum = 0.0
    for st in students:
        total = 0.0
        count = 0
        for subj_id in subject_ids:
            sc = conn.execute(
                "SELECT ca1,ca2,ca3,exam FROM scores WHERE student_id=? AND subject_id=? AND term_id=?",
                (st["id"], subj_id, term_id)
            ).fetchone()
            if sc:
                total += A.compute_total(sc["ca1"], sc["ca2"], sc["exam"], sc["ca3"])
                count += 1
        if count == 0:
            continue
        assessed += 1
        average = total / count
        score_sum += average
        grade, _ = A.grade_for(average, conn, school_id)
        if fail_grade is not None and grade == fail_grade:
            failed += 1
        else:
            passed += 1

    pub = conn.execute(
        "SELECT status FROM result_publication WHERE class_id=? AND term_id=?", (class_id, term_id)
    ).fetchone()
    return {
        "total_students": len(students), "assessed": assessed, "not_assessed": len(students) - assessed,
        "passed": passed, "failed": failed,
        "pass_rate": round(passed / assessed * 100, 1) if assessed else None,
        "fail_rate": round(failed / assessed * 100, 1) if assessed else None,
        "avg_score": round(score_sum / assessed, 1) if assessed else None,
        "published": bool(pub and pub["status"] == "published"),
        "publication_status": pub["status"] if pub else "not_started",
    }


rnd = random.Random(11)
c = db.get_db()
u = c.execute("SELECT id, school_id FROM users WHERE role='admin' LIMIT 1").fetchone()
school = u["school_id"]
c.execute("UPDATE schools SET activation_status='active' WHERE id=?", (school,))
tenant = c.execute("SELECT tenant_id FROM schools WHERE id=?", (school,)).fetchone()[0]
session_id = c.execute("SELECT id FROM sessions WHERE school_id=? ORDER BY is_active DESC LIMIT 1", (school,)).fetchone()[0]
for name in ("Extra Term A", "Extra Term B"):
    c.execute("INSERT INTO terms (session_id,name,is_active) VALUES (?,?,0)", (session_id, name))
terms = [r[0] for r in c.execute("SELECT id FROM terms WHERE session_id=? ORDER BY id", (session_id,))]
subjects = [c.execute("INSERT INTO subjects (school_id,name) VALUES (?,?)", (school, f"T{i}")).lastrowid for i in range(6)]
classes = [c.execute("INSERT INTO classes (school_id,name) VALUES (?,?)", (school, f"ST{i}")).lastrowid for i in range(3)]
for k in classes:
    for s in subjects:
        c.execute("INSERT INTO class_subjects (class_id,subject_id) VALUES (?,?)", (k, s))
    for i in range(25):
        st = c.execute("INSERT INTO students (school_id,class_id,first_name,last_name,admission_no,is_active) VALUES (?,?,?,?,?,1)",
                       (school, k, "F", f"L{i}", f"S{k}-{i}")).lastrowid
        low = i % 5 == 0
        for t in terms:
            for s in subjects:
                if i != 7 and rnd.random() > 0.1:
                    c.execute("INSERT INTO scores (student_id,subject_id,term_id,ca1,ca2,exam) VALUES (?,?,?,?,?,?)",
                              (st, s, t, rnd.randint(0, 6 if low else 20), rnd.randint(0, 6 if low else 20), rnd.randint(0, 15 if low else 60)))
c.commit()

fails = 0
for k in classes:
    for t in terms:
        new, old = A.class_term_result_stats(c, school, k, t), legacy_class_stats(c, school, k, t)
        fails += old["failed"]
        check(f"class {k} term {t} statistics unchanged", new == old, (new, old))
check("the data really contains failing students", fails > 0, fails)
seen = []
c.set_trace_callback(seen.append)
with A.reuse_calculations({}):
    A.class_term_result_stats(c, school, classes[0], terms[0])
    first = len(seen)
    A.class_term_result_stats(c, school, classes[0], terms[0])
check("a class needs few queries, and none the second time", first <= 10 and len(seen) == first, (first, len(seen)))
c.set_trace_callback(None)
c.close()

count, original = [0], db._sqlite_connect


def counted(*a, **k):
    conn = original(*a, **k)
    conn.set_trace_callback(lambda _s: count.__setitem__(0, count[0] + 1))
    return conn


db._sqlite_connect = counted
client = A.app.test_client()
for page, limit in (("/dashboard", 300), ("/admin/analytics", 250), ("/api/dashboard/analytics", 200), ("/ai/alerts", 60)):
    with client.session_transaction() as s:
        s.update(user_id=u["id"], role="admin", school_id=school, tenant_id=tenant, name="a")
    count[0] = 0
    r = client.get(page)
    check(f"{page} loads within {limit} queries", r.status_code == 200 and count[0] <= limit, (r.status_code, count[0]))

db._sqlite_connect = original
c = db.get_db()
term = c.execute("SELECT t.id FROM terms t JOIN sessions s ON s.id=t.session_id WHERE s.school_id=? AND t.is_active=1", (school,)).fetchone()[0]
st = c.execute("INSERT INTO students (school_id,class_id,first_name,last_name,admission_no,is_active) VALUES (?,?,?,?,?,1)",
               (school, classes[0], "Ca", "Threecheck", "CA3-1")).lastrowid
c.execute("INSERT INTO scores (student_id,subject_id,term_id,ca1,ca2,ca3,exam) VALUES (?,?,?,5,5,30,10)", (st, subjects[0], term))
c.commit()
c.close()
with client.session_transaction() as s:
    s.update(user_id=u["id"], role="admin", school_id=school, tenant_id=tenant, name="a")
check("CA3 counts in alerts: a 50 average is not flagged as below 40", "Threecheck" not in client.get("/ai/alerts").get_data(as_text=True))
c = db.get_db()
c.execute("UPDATE scores SET ca3=0 WHERE student_id=?", (st,))
c.commit()
c.close()
check("without the CA3 marks the same student is flagged", "Threecheck" in client.get("/ai/alerts").get_data(as_text=True))

print(f"{PASS} checks passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
