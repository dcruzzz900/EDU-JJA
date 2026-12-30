"""Student and staff profiles: all twelve tabs, permissions, another school, documents, printing, published results,
and the shared React foundation in a real browser (React bundled from /opt/npm-tools when present)."""
import io, json, os, subprocess, sys, tempfile, threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DATA = tempfile.mkdtemp(prefix="profile_")
os.environ.update(DATA_DIR=DATA, SECRET_KEY="profile", BACKUP_SCHEDULER="0", DB_HEALTH_INTERVAL_HOURS="0", PERF_LOG="off")
os.environ.pop("DATABASE_URL", None)

import logging                                           # noqa: E402
logging.disable(logging.CRITICAL)
import app as A, db                                      # noqa: E402
from werkzeug.security import generate_password_hash     # noqa: E402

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
row = dict(q("SELECT * FROM schools WHERE id=?", (sid,)).fetchone())
other = {**row, "id": 2, "name": "Other School", "tenant_id": "tenant-other", "school_code": "OTH2", "subdomain": None}
if "client_uuid" in other:
    other["client_uuid"] = None
q(f"INSERT INTO schools ({','.join(other)}) VALUES ({','.join('?' * len(other))})", list(other.values()))
q("UPDATE schools SET activation_status='active'")
term = q("SELECT t.id, t.session_id FROM terms t JOIN sessions s ON s.id=t.session_id WHERE s.school_id=? AND t.is_active=1", (sid,)).fetchone()


def user(name, role, school_id=sid, tenant_id=tenant, **extra):
    cols = {"school_id": school_id, "tenant_id": tenant_id, "username": name, "password_hash": generate_password_hash("Pass1234!"),
            "name": name.title(), "role": role, "is_active": 1, **extra}
    return q(f"INSERT INTO users ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid


admin = user("p_admin", "admin")
form = user("p_form", "teacher", staff_id="ST-7", qualifications="B.Ed Mathematics", email="form@example.test", gender="F")
plain = user("p_plain", "teacher")
stranger = user("p_stranger", "admin", 2, "tenant-other")
klass = q("INSERT INTO classes (school_id,name) VALUES (?, 'PROF 1')", (sid,)).lastrowid
q("UPDATE classes SET form_teacher_id=? WHERE id=?" if "form_teacher_id" in [r[1] for r in q("PRAGMA table_info(classes)")] else "SELECT ?, ?", (form, klass))
subject = q("INSERT INTO subjects (school_id,name) VALUES (?, 'Profile Maths')", (sid,)).lastrowid
q("INSERT INTO class_subjects (class_id,subject_id,teacher_id) VALUES (?,?,?)", (klass, subject, form))
student = q("INSERT INTO students (school_id,tenant_id,class_id,first_name,last_name,admission_no,gender,parent_name,parent_relationship,parent_phone,parent_email,is_active) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,1)", (sid, tenant, klass, "Ada<b>", "Profile", "PR-001", "F", "Mrs Parent", "Mother", "08030000000", "m@example.test")).lastrowid
q("INSERT INTO scores (student_id,subject_id,term_id,ca1,ca2,exam) VALUES (?,?,?,15,14,50)", (student, subject, term["id"]))
for n in range(1, 26):
    q("INSERT INTO attendance_records (student_id,class_id,term_id,date,status) VALUES (?,?,?,?,?)",
      (student, klass, term["id"], f"2026-09-{n:02d}", "absent" if n % 5 == 0 else "present"))
    q("INSERT INTO staff_attendance (school_id,user_id,date,status,tenant_id) VALUES (?,?,?,?,?)", (sid, form, f"2026-09-{n:02d}", "Present", tenant))
c.commit()
forms = A.form_teacher_class_ids
is_form = None
with A.app.test_request_context("/"):
    from flask import session
    session["school_id"] = sid
    is_form = klass in forms(c, form)
c.close()


def client(uid, role, school_id=sid, tenant_id=tenant):
    cl = A.app.test_client()
    with cl.session_transaction() as s:
        s.update(user_id=uid, role=role, school_id=school_id, tenant_id=tenant_id, name="N", _csrf_token="tok")
    return cl


as_admin, as_form, as_plain, as_other = client(admin, "admin"), client(form, "teacher"), client(plain, "teacher"), client(stranger, "admin", 2, "tenant-other")


def view(page):
    body = page.get_data(as_text=True)
    start = body.index('id="profileData">') + len('id="profileData">')
    return json.loads(body[start:body.index("</script>", start)]), body


def tab(cl, kind, rid, name, page=1):
    r = cl.get(f"/api/profile/{kind}/{rid}/{name}?page={page}")
    return r.status_code, r.get_json()


# ------------------------------------------------------------- student: header, six tabs
r = as_admin.get(f"/students/{student}/profile")
check("student profile opens", r.status_code == 200, r.status_code)
sv, html = view(r)
check("six student tabs", [t["label"] for t in sv["tabs"]] == ["Overview", "Academic Records", "Attendance", "Parent/Guardian", "Documents", "History"], [t["label"] for t in sv["tabs"]])
check("real header values", dict((a, b) for a, b in sv["ids"])["Admission No. / Register No."] == "PR-001")
stats = {s["label"]: s["value"] for s in sv["stats"]}
check("dashboard comes from records", stats["Subjects"] == 1 and stats["Attendance"] == "80%" and stats["Current average"] == 79, stats)
check("names are escaped in the page", "Ada<b>" not in html)
code, j = tab(as_admin, "student", student, "academic")
tables = [s for s in j["sections"] if s["type"] == "table"]
check("academic tab uses the engine's figures", code == 200 and tables and tables[0]["rows"][0][-3] == 79 and "Not yet published" in tables[0]["title"], j)
code, j = tab(as_admin, "student", student, "attendance")
check("attendance totals and pages", code == 200 and ["Days present", 20] in j["sections"][0]["rows"] and ["Days absent", 5] in j["sections"][0]["rows"]
      and j["pages"] == 2 and len(j["sections"][1]["rows"]) == 20, j["pages"])
check("second page holds the rest", len(tab(as_admin, "student", student, "attendance", 2)[1]["sections"][1]["rows"]) == 5)
check("guardian tab has the contact", any(["Emergency Contact", "Mrs Parent · 08030000000"] in s.get("rows", []) for s in sv["tabs"][3]["sections"]))
check("documents tab answers", tab(as_admin, "student", student, "documents")[0] == 200)
check("history tab answers", tab(as_admin, "student", student, "history")[0] == 200)

# ------------------------------------------------------------- permissions and other schools
if is_form:
    check("form teacher sees the profile", as_form.get(f"/students/{student}/profile").status_code == 200)
    check("form teacher gets no documents tab or data", "Documents" not in [t["label"] for t in view(as_form.get(f"/students/{student}/profile"))[0]["tabs"]]
          and tab(as_form, "student", student, "documents")[0] == 403)
for who, cl in (("another teacher", as_plain), ("another school's admin", as_other)):
    check(f"{who} cannot open the student", cl.get(f"/students/{student}/profile").status_code == 302)
    for name in ("academic", "attendance", "documents", "history"):
        check(f"{who}: student {name} refused", tab(cl, "student", student, name)[0] == 403)
    check(f"{who} cannot print", cl.get(f"/students/{student}/profile.pdf").status_code in (302, 403))
check("anonymous is refused", A.app.test_client().get(f"/api/profile/student/{student}/academic").status_code in (302, 401, 403))

# ------------------------------------------------------------- documents
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
up = lambda cl, data, name, **extra: cl.post(f"/students/{student}/documents", data={"csrf_token": "tok", "category": "Birth certificate",
                                             "document": (io.BytesIO(data), name), **extra}, content_type="multipart/form-data")
count = lambda: (lambda con: (con.execute("SELECT COUNT(*) FROM student_documents").fetchone()[0], con.close())[0])(db.get_db())
up(as_admin, b"not a pdf", "a.pdf"); up(as_admin, PDF, "a.exe"); up(as_admin, b"%PDF" + b"0" * (1024 * 1024), "big.pdf")
check("wrong content, type and size are refused", count() == 0, count())
check("a plain teacher cannot upload", up(as_plain, PDF, "b.pdf").status_code == 403 and count() == 0)
check("another school cannot upload here", up(as_other, PDF, "b.pdf").status_code == 403 and count() == 0)
check("upload without the security token is refused", as_admin.post(f"/students/{student}/documents", data={"document": (io.BytesIO(PDF), "c.pdf")},
      content_type="multipart/form-data").status_code in (302, 400, 403) and count() == 0)
up(as_admin, PDF, "birth.pdf")
doc = tab(as_admin, "student", student, "documents")[1]["sections"][0]["items"]
check("upload listed", count() == 1 and doc[0]["name"] == "birth.pdf" and "Birth certificate" in doc[0]["meta"], doc)
g = as_admin.get(doc[0]["view"]); d = as_admin.get(doc[0]["download"])
check("preview and download return the file", g.data == PDF and d.data == PDF and "attachment" in d.headers.get("Content-Disposition", ""))
for who, cl in (("plain teacher", as_plain), ("form teacher", as_form), ("another school", as_other)):
    check(f"{who} cannot read the document", cl.get(doc[0]["view"]).status_code in (403, 404))
    cl.post(doc[0]["remove"], data={"csrf_token": "tok"})
    check(f"{who} cannot remove it", count() == 1)
code, j = tab(as_admin, "student", student, "history")
check("the upload is audited", any(i["title"] == "Student document uploaded" for s in j["sections"] if s["type"] == "timeline" for i in s["items"]), j)
as_admin.post(doc[0]["remove"], data={"csrf_token": "tok"})
check("admin removes it", count() == 0)

# ------------------------------------------------------------- staff: header, six tabs
r = as_admin.get(f"/staff/{form}")
tv, html = view(r)
check("six staff tabs", [t["label"] for t in tv["tabs"]] == ["Overview", "Academic Details", "Employment", "Performance", "Documents", "History"])
ids = dict(tv["ids"]); stats = {s["label"]: s["value"] for s in tv["stats"]}
check("staff values come from records", ids["Staff ID"] == "ST-7" and ids["Qualification"] == "B.Ed Mathematics" and stats["Assigned classes"] == 1
      and stats["Assigned students"] == 1 and stats["Attendance"] == "100%", (ids, stats))
check("nothing invented", ids["Department"] == "" and stats["Years of service"] is None)
for name in ("employment", "performance", "documents", "history"):
    code, j = tab(as_admin, "staff", form, name)
    check(f"staff {name} tab answers", code == 200 and j["sections"], (code, j))
check("no rating is made up", "no rating is shown" in json.dumps(tab(as_admin, "staff", form, "performance")[1]))
check("own profile opens", as_form.get(f"/staff/{form}").status_code == 200)
for who, cl in (("a colleague", as_plain), ("another school's admin", as_other)):
    check(f"{who} cannot open the staff profile", cl.get(f"/staff/{form}").status_code == 302)
    for name in ("employment", "performance", "documents", "history"):
        check(f"{who}: staff {name} refused", tab(cl, "staff", form, name)[0] == 403)
    check(f"{who} cannot print the staff profile", cl.get(f"/staff/{form}/profile.pdf").status_code == 403)

# ------------------------------------------------------------- printing
for label, path, cl in (("student", f"/students/{student}/profile.pdf", as_admin), ("staff", f"/staff/{form}/profile.pdf", as_form)):
    p = cl.get(path)
    check(f"{label} PDF", p.status_code == 200 and p.data[:4] == b"%PDF" and len(p.data) > 1500, p.status_code)
if is_form:
    check("form teacher needs download permission to print", as_form.get(f"/students/{student}/profile.pdf").status_code == 403)

# ------------------------------------------------------------- published results are shown, not rewritten
c = db.get_db()
before = [tuple(r) for r in c.execute("SELECT * FROM scores ORDER BY id")]
c.execute("INSERT INTO result_publication(school_id,tenant_id,class_id,term_id,status,published_at) VALUES (?,?,?,?,'published',CURRENT_TIMESTAMP)", (sid, tenant, klass, term["id"]))
c.commit()
_, j = tab(as_admin, "student", student, "academic")
check("term is marked published", "· Published ·" in j["sections"][0]["title"], j["sections"][0]["title"])
check("viewing changes no score", before == [tuple(r) for r in c.execute("SELECT * FROM scores ORDER BY id")])
c.close()

# ------------------------------------------------------------- the shared React foundation in a browser
BUNDLE = os.path.join(DATA, "react.js")
open(os.path.join(DATA, "entry.js"), "w").write("import * as R from 'react'; import * as D from 'react-dom/client'; window.React = R; window.ReactDOM = D;")
built = os.path.isdir("/opt/npm-tools") and subprocess.run(["/opt/npm-tools/node_modules/.bin/esbuild", os.path.join(DATA, "entry.js"), "--bundle", "--minify",
                         f"--outfile={BUNDLE}", '--define:process.env.NODE_ENV="production"'], env={**os.environ, "NODE_PATH": "/opt/npm-tools/node_modules"},
                        capture_output=True).returncode == 0
if not built:
    print("NOTE: browser checks skipped (no local React)")
else:
    from werkzeug.serving import make_server
    from playwright.sync_api import sync_playwright
    srv = make_server("127.0.0.1", 0, A.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width, height, dark in ((390, 800, False), (820, 1000, True), (1366, 850, False)):
            ctx = browser.new_context(viewport={"width": width, "height": height})
            head = {"Access-Control-Allow-Origin": "*"}
            ctx.route("**/*", lambda route: route.continue_() if "127.0.0.1" in route.request.url else route.abort())
            ctx.route("**/react@18.3.1/**", lambda route: route.fulfill(status=200, body=open(BUNDLE).read(), content_type="application/javascript", headers=head))
            ctx.route("**/react-dom@18.3.1/**", lambda route: route.fulfill(status=200, body="", content_type="application/javascript", headers=head))
            pg = ctx.new_page()
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(base + "/login"); pg.fill('input[name="username"]', "p_admin"); pg.fill('input[name="password"]', "Pass1234!")
            with pg.expect_navigation():
                pg.click('button[type="submit"]')
            for kind, path in (("student", f"/students/{student}/profile"), ("staff", f"/staff/{form}")):
                pg.goto(base + path); pg.wait_for_selector(".pf-tabs button", timeout=15000)
                if dark:
                    pg.evaluate("document.documentElement.setAttribute('data-bs-theme','dark')")
                opened = 0
                for button in pg.locator(".pf-tabs button").all():
                    button.click()
                    key = button.get_attribute("id").replace("pf-tab-", "")
                    pg.wait_for_selector(f"#pf-panel-{key} .pf-card", timeout=15000)
                    opened += 1
                over = pg.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                check(f"{kind} at {width}px: six tabs render without sideways scroll", opened == 6 and over <= 0, (opened, over))
                pg.locator(".pf-tabs button").first.click()
                pg.screenshot(path=os.path.join(tempfile.gettempdir(), f"profile_{kind}_{width}.png"), full_page=True)
            check(f"no script errors at {width}px", not errors, errors)
            ctx.close()
        browser.close()
    srv.shutdown()

print(f"{PASS} checks passed, {len(FAIL)} failed")
sys.stdout.flush()
os._exit(1 if FAIL else 0)          # skip interpreter teardown: the browser driver and server threads can crash it
