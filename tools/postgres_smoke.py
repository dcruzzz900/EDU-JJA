#!/usr/bin/env python3
"""Does the application really work on this PostgreSQL database?  For a THROWAWAY database only: it writes test data.

    DATABASE_URL='postgresql://...'  python tools/postgres_smoke.py --disposable

Provision the database first (tools/provision_postgres.py). Refuses a database holding more than 50 students. Creates a
"SMOKE TEST" school, then opens the main pages and performs score entry, publication, documents and printing as that
school. The automatic fallback to SQLite is switched off, so a PostgreSQL error is reported instead of hidden.
``--self-check`` runs the same steps on a temporary SQLite file, to check the script itself.
"""
import argparse
import io
import os
import secrets
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--disposable", action="store_true", help="confirm this database can be thrown away")
    p.add_argument("--self-check", action="store_true")
    a = p.parse_args()
    if a.self_check:
        os.environ.pop("DATABASE_URL", None)
    elif not a.disposable or not os.environ.get("DATABASE_URL"):
        sys.exit("Set DATABASE_URL to a THROWAWAY database and add --disposable.")
    os.environ.update(DATA_DIR=tempfile.mkdtemp(prefix="pgsmoke_"), SECRET_KEY=secrets.token_hex(16), BACKUP_SCHEDULER="0",
                      DB_HEALTH_INTERVAL_HOURS="0", DB_FALLBACK_TO_SQLITE="0", PERF_LOG="off", ALLOW_DB_REINIT="1")
    import logging
    logging.disable(logging.CRITICAL)
    import app as A
    import db
    import db_compat
    import db_failover
    from flask import got_request_exception, request

    errors = []
    got_request_exception.connect(lambda _s, exception, **_k: errors.append(f"{request.path}: {type(exception).__name__}: {str(exception)[:200]}"), A.app, weak=False)
    conn = db.get_db()
    backend = "SQLite" if db_compat.is_sqlite(conn) else "PostgreSQL"
    if not a.self_check and backend != "PostgreSQL":
        sys.exit("Stopped: the application did not connect to PostgreSQL.")
    q = conn.execute
    if q("SELECT COUNT(*) FROM students").fetchone()[0] > 50:
        sys.exit("Refusing: this database has real-looking data.")
    tag = secrets.token_hex(3)

    def add(table, **values):
        cur = q(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' * len(values))})", tuple(values.values()))
        return cur.lastrowid

    tenant = f"smoke-{tag}"
    school = add("schools", name=f"SMOKE TEST {tag}", school_code=f"SMK{tag}", tenant_id=tenant, activation_status="active")
    db.seed_school_defaults(conn, school)
    ses = add("sessions", school_id=school, name=f"SMOKE {tag}", is_active=1)
    term = add("terms", session_id=ses, name="1st Term", is_active=1)
    admin = add("users", school_id=school, tenant_id=tenant, username=f"smoke_admin_{tag}", password_hash="!", name="Smoke Admin", role="admin", is_active=1)
    teacher = add("users", school_id=school, tenant_id=tenant, username=f"smoke_teacher_{tag}", password_hash="!", name="Smoke Teacher", role="teacher", is_active=1)
    klass = add("classes", school_id=school, tenant_id=tenant, name=f"SMOKE {tag}", form_teacher_id=teacher)
    subject = add("subjects", school_id=school, name=f"Smoke Maths {tag}")
    add("class_subjects", class_id=klass, subject_id=subject, teacher_id=teacher)
    students = []
    for i in range(5):
        st = add("students", school_id=school, tenant_id=tenant, class_id=klass, first_name="Smoke", last_name=f"Pupil {i}", admission_no=f"SM{tag}{i}", is_active=1)
        students.append(st)
        add("scores", student_id=st, subject_id=subject, term_id=term, ca1=10, ca2=11, exam=40)
        add("attendance_records", student_id=st, class_id=klass, term_id=term, date="2026-09-01", status="present")
    for permission in ("result.review", "result.approve", "result.publish", "result.reopen"):
        add("result_workflow_permissions", school_id=school, tenant_id=tenant, user_id=admin, permission=permission, granted=1)
    conn.commit()
    conn.close()

    def client(uid, role):
        c = A.app.test_client()
        with c.session_transaction() as s:
            s.update(user_id=uid, role=role, school_id=school, tenant_id=tenant, name="Smoke", _csrf_token="tok")
        return c

    boss, tutor, failed, done = client(admin, "admin"), client(teacher, "teacher"), [], 0

    def step(label, response, ok=(200,)):
        nonlocal done
        done += 1
        if response.status_code not in ok:
            failed.append(f"{label}: HTTP {response.status_code}")
        return response

    first = students[0]
    step("score entry page", tutor.get(f"/scores/{klass}/{subject}"))
    saved = step("save a score", tutor.post(f"/api/scores/{klass}/{subject}/row", json={"student_id": first, "ca1": "12", "ca2": "11", "exam": "45"},
                                            headers={"X-CSRF-Token": "tok"}))
    if not (saved.get_json(silent=True) or {}).get("ok"):
        failed.append("save a score: refused")
    for label, path in (("dashboard", "/dashboard"), ("alerts", "/ai/alerts"), ("analytics", "/admin/analytics"),
                        ("analytics data", "/api/dashboard/analytics"), ("reports analytics", "/reports/analytics"), ("students", "/admin/students"),
                        ("broadsheet", f"/broadsheet/{klass}"), ("result", f"/result/{first}"), ("student profile", f"/students/{first}/profile"),
                        ("staff profile", f"/staff/{teacher}"), ("result settings", "/admin/result-display-settings"), ("scores overview", "/scores/overview")):
        step(label, boss.get(path))
    step("teacher dashboard", tutor.get("/dashboard"))
    for tab in ("academic", "attendance", "documents", "history"):
        step(f"student {tab}", boss.get(f"/api/profile/student/{first}/{tab}"))
    for tab in ("employment", "performance", "documents", "history"):
        step(f"staff {tab}", boss.get(f"/api/profile/staff/{teacher}/{tab}"))
    step("upload a student document", boss.post(f"/students/{first}/documents", data={"csrf_token": "tok", "category": "Other",
         "document": (io.BytesIO(b"%PDF-1.4\n%%EOF"), "smoke.pdf")}, content_type="multipart/form-data"), ok=(302,))
    step("profile PDF", boss.get(f"/students/{first}/profile.pdf"))
    for action, who in (("submit", tutor), ("start_review", boss), ("approve", boss), ("publish", boss)):
        step(f"publication: {action}", who.post(f"/results/workflow/{klass}/{term}/{action}", data={"csrf_token": "tok"}), ok=(302,))
    conn = db.get_db()
    row = conn.execute("SELECT status, sheet_snapshot FROM result_publication WHERE class_id=? AND term_id=?", (klass, term)).fetchone()
    documents = conn.execute("SELECT COUNT(*) FROM student_documents WHERE student_id=?", (first,)).fetchone()[0]
    conn.close()
    if not row or row["status"] != "published" or "grade_bands" not in (row["sheet_snapshot"] or ""):
        failed.append("publication: the result was not published with its grading scale")
    if documents != 1:
        failed.append("upload a student document: nothing was stored")
    step("published result", boss.get(f"/result/{first}"))
    step("published result PDF", boss.get(f"/result/{first}/pdf"))
    if db_failover.in_fallback():
        failed.append("the application fell back to SQLite")
    print(f"database: {backend}\nsteps: {done}, failed: {len(failed)}")
    for line in failed + errors:
        print(" -", line)
    sys.exit(1 if failed or errors else 0)


if __name__ == "__main__":
    main()
