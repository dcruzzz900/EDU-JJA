#!/usr/bin/env python3
"""Made-up data for a load test, on a STAGING copy only.

    LOADTEST_PASSWORD='a-long-password' python tools/load_test_seed.py --yes [--classes 3] [--per-class 150]

Refuses to run on PostgreSQL, or when the database already holds more than 50 students (a real school).
Creates classes LT-1.., their students and scores, and the accounts loadtest_admin and loadtest_teacher1..10.
"""
import argparse
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--yes", action="store_true", help="confirm this is a staging copy")
    p.add_argument("--classes", type=int, default=3)
    p.add_argument("--per-class", type=int, default=150)
    a = p.parse_args()
    password = os.environ.get("LOADTEST_PASSWORD", "")
    if not a.yes or len(password) < 12:
        sys.exit("Add --yes and set LOADTEST_PASSWORD (12+ characters). Use a staging copy only.")
    if os.environ.get("DATABASE_URL"):
        sys.exit("Refusing: DATABASE_URL is set. This tool only fills a SQLite staging database.")
    import db
    from werkzeug.security import generate_password_hash
    db.init_db()
    c = db.get_db()
    try:
        if c.execute("SELECT COUNT(*) FROM students").fetchone()[0] > 50:
            sys.exit("Refusing: this database already has students. Point DATA_DIR at an empty staging folder.")
        school = c.execute("SELECT id, tenant_id FROM schools ORDER BY id LIMIT 1").fetchone()
        sid, tenant = school["id"], school["tenant_id"]
        term = c.execute("SELECT t.id FROM terms t JOIN sessions s ON s.id=t.session_id WHERE s.school_id=? AND t.is_active=1", (sid,)).fetchone()
        if not term:
            sys.exit("Refusing: the school has no active term.")
        c.execute("UPDATE schools SET activation_status='active' WHERE id=?", (sid,))

        def account(username, name, role):
            row = c.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
            if row:
                return row[0]
            return c.execute("INSERT INTO users (school_id,username,password_hash,name,role,tenant_id,is_active) VALUES (?,?,?,?,?,?,1)",
                             (sid, username, generate_password_hash(password), name, role, tenant)).lastrowid

        account("loadtest_admin", "Load Test Admin", "admin")
        teachers = [account(f"loadtest_teacher{i}", f"Load Teacher {i}", "teacher") for i in range(1, 11)]
        subjects = [c.execute("INSERT INTO subjects (school_id,name) VALUES (?,?)", (sid, f"LT Subject {i:02d}")).lastrowid for i in range(1, 13)]
        rnd = random.Random(1)
        for k in range(1, a.classes + 1):
            klass = c.execute("INSERT INTO classes (school_id,name) VALUES (?,?)", (sid, f"LT-{k}")).lastrowid
            for n, subject in enumerate(subjects):
                c.execute("INSERT INTO class_subjects (class_id,subject_id,teacher_id) VALUES (?,?,?)",
                          (klass, subject, teachers[(k + n) % len(teachers)]))
            for i in range(a.per_class):
                st = c.execute("INSERT INTO students (school_id,class_id,first_name,last_name,admission_no,is_active) VALUES (?,?,?,?,?,1)",
                               (sid, klass, "Test", f"Pupil{k}-{i:03d}", f"LT{k}-{i}")).lastrowid
                c.executemany("INSERT INTO scores (student_id,subject_id,term_id,ca1,ca2,exam) VALUES (?,?,?,?,?,?)",
                              [(st, s, term[0], rnd.randint(0, 20), rnd.randint(0, 20), rnd.randint(0, 60)) for s in subjects])
        c.commit()
    finally:
        c.close()
    print(f"Done: {a.classes} classes of {a.per_class}. Accounts: loadtest_admin, loadtest_teacher1..10")


if __name__ == "__main__":
    main()
