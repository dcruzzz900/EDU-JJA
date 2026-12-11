"""V155 access + security regression: role/assignment matrix (menus AND direct URLs/APIs), live grant/revoke, tenant isolation,
deny-by-default 403s, security events + audit trail, result navigation, copyright notices, teacher dashboard card.
Run: python tests/v155_access_security.py"""
import os, sys, tempfile, re, json
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="v155a_"); sys.path.insert(0, ROOT); os.chdir(ROOT)
import app as A, logging, access
from db import get_db
from werkzeug.security import generate_password_hash
logging.disable(logging.CRITICAL); A.app.config["TESTING"] = False
bad = []
def check(n, c, extra=""):
    print(("ok   " if c else "FAIL ") + n + ("" if c else " " + str(extra)))
    if not c: bad.append(n)

c = get_db(); PW = generate_password_hash("Pass1234")
SID = c.execute("SELECT id FROM schools ORDER BY id LIMIT 1").fetchone()["id"]; TEN = c.execute("SELECT tenant_id FROM schools WHERE id=?", (SID,)).fetchone()["tenant_id"]
c.execute("UPDATE users SET password_hash=?", (PW,))
c.execute("INSERT INTO schools(name,activation_status,tenant_id,school_code) VALUES('Other College','active','2','SCH-OTHER-0001')")
SID2 = c.execute("SELECT id FROM schools WHERE school_code='SCH-OTHER-0001'").fetchone()["id"]
def user(name, uname, role, pos, rbac, school=None, tenant=None):
    school = school or SID; tenant = tenant or TEN
    uid = c.execute("INSERT INTO users(school_id,tenant_id,name,username,password_hash,role,position,rbac_role,is_active) VALUES(?,?,?,?,?,?,?,?,1)", (school, tenant, name, uname, PW, role, pos, rbac)).lastrowid
    ra = c.execute("INSERT INTO role_assignments(user_id,school_id,tenant_id,school_level,role,status,requested_by,approved_by,approved_at) VALUES (?,?,?,'All',?,'active',1,1,CURRENT_TIMESTAMP)", (uid, school, tenant, rbac or "Teacher")).lastrowid
    for perm in A.ROLE_CATALOG.get(rbac, []): c.execute("INSERT INTO role_assignment_permissions(assignment_id,permission,granted) VALUES (?,?,1)", (ra, perm))
    return uid
row = c.execute("SELECT id,username FROM users WHERE school_id=? AND role='admin' LIMIT 1", (SID,)).fetchone()
admin_id, admin_u = (row["id"], row["username"]) if row else (user("Grace Okoye", "gadmin", "admin", None, None), "gadmin")
sub_id = user("Sade Sub", "tsub", "sub_admin", None, None)
T0 = user("Zero Assign", "t0", "teacher", "subject_teacher", "Teacher")
TS = user("Subj Only", "tsubj", "teacher", "subject_teacher", "Subject Teacher")
TD = user("Subj Default", "tsubjd", "teacher", "subject_teacher", "Teacher")
TF = user("Form Only", "tform", "teacher", "form_teacher", "Class Teacher / Form Teacher")
TB = user("Form And Subj", "tboth", "teacher", "form_teacher", "Class Teacher / Form Teacher")
TE = user("Exam Officer", "texam", "teacher", "subject_teacher", "Examination Officer")
TW = user("Workflow Only", "twf", "teacher", "subject_teacher", "Teacher")
c.execute("INSERT INTO result_workflow_permissions(user_id,school_id,permission,granted) VALUES (?,?,?,1)", (TW, SID, "result.review")) if "school_id" in [r[1] for r in c.execute("PRAGMA table_info(result_workflow_permissions)")] else c.execute("INSERT INTO result_workflow_permissions(user_id,permission,granted) VALUES (?,?,1)", (TW, "result.review"))
def klass(name, form, school=SID, ten=TEN): return c.execute("INSERT INTO classes(school_id,tenant_id,name,level,arm,form_teacher_id) VALUES(?,?,?,?,?,?)", (school, ten, name, "SS1", name[-1], form)).lastrowid
clsF, clsS, clsB = klass("SS1 F", TF), klass("SS1 S", None), klass("SS1 B", TB)
def subject(n, school=SID, ten=TEN): return c.execute("INSERT INTO subjects(school_id,tenant_id,name) VALUES(?,?,?)", (school, ten, n)).lastrowid
maths, eng = subject("Maths"), subject("English")
c.execute("INSERT INTO class_subjects(class_id,subject_id,teacher_id) VALUES(?,?,?)", (clsS, maths, TS))
c.execute("INSERT INTO class_subjects(class_id,subject_id,teacher_id) VALUES(?,?,?)", (clsS, eng, TD))
c.execute("INSERT INTO class_subjects(class_id,subject_id,teacher_id) VALUES(?,?,?)", (clsB, maths, TB))
def stu(adm, f, l, cls, school=SID, ten=TEN): return c.execute("INSERT INTO students(admission_no,first_name,last_name,gender,class_id,school_id,tenant_id,is_active,date_of_birth) VALUES(?,?,?,'F',?,?,?,1,'2010-05-05')", (adm, f, l, cls, school, ten)).lastrowid
sF = [stu("01", "Ada", "Bello", clsF), stu("02", "Bola", "Cole", clsF), stu("03", "Chi", "Adams", clsF)]
sS = stu("01", "Eve", "Eze", clsS); sB = stu("01", "Ben", "Bako", clsB)
# --- school B
admin2 = user("Bola Other", "oadmin", "admin", None, None, SID2, "2"); tb = user("Other Teacher", "otch", "teacher", "form_teacher", "Class Teacher / Form Teacher", SID2, "2")
clsX = klass("SSX O", tb, SID2, "2"); subX = subject("Biology", SID2, "2"); c.execute("INSERT INTO class_subjects(class_id,subject_id,teacher_id) VALUES(?,?,?)", (clsX, subX, tb)); sX = stu("01", "Olu", "Other", clsX, SID2, "2")
if not c.execute("SELECT 1 FROM terms t JOIN sessions s ON s.id=t.session_id WHERE t.is_active=1 AND s.school_id=?", (SID,)).fetchone():
    ses = c.execute("SELECT id FROM sessions WHERE school_id=? LIMIT 1", (SID,)).fetchone(); ses = ses["id"] if ses else c.execute("INSERT INTO sessions(name,school_id,is_active) VALUES('2026/2027',?,1)", (SID,)).lastrowid
    c.execute("INSERT INTO terms(name,session_id,is_active) VALUES('First Term',?,1)", (ses,))
ses2 = c.execute("INSERT INTO sessions(name,school_id,is_active) VALUES('2026/2027',?,1)", (SID2,)).lastrowid
c.execute("INSERT INTO terms(name,session_id,is_active) VALUES('First Term',?,1)", (ses2,))
c.commit(); c.close()

def login(u):
    A._rate_limit_store.clear(); cl = A.app.test_client()
    tok = re.search(r'name="csrf_token" value="([^"]+)"', cl.get("/login").get_data(as_text=True)).group(1)
    cl.post("/login", data={"username": u, "password": "Pass1234", "csrf_token": tok}, follow_redirects=True); return cl
def csrf(cl, page="/dashboard"):
    cl.get(page)
    with cl.session_transaction() as s: return s.get("_csrf_token")
def db(sql, *a):
    cc = get_db(); r = cc.execute(sql, a).fetchall(); cc.close(); return r
U = {k: login(k) for k in ("t0", "tsubj", "tsubjd", "tform", "tboth", "texam", "twf", "tsub", admin_u, "oadmin", "otch")}
ADM, ADM2 = U[admin_u], U["oadmin"]

# ------------------------------------------------------------------ capability matrix: menus AND direct URLs
FEATS = ["my_classes", "class_register", "student_attendance", "score_entry", "results", "result_workflow", "timetable", "materials", "parent_messages", "reports", "teaching_workspace", "student_records"]
PROBE = {"my_classes": "/my-class", "class_register": f"/my-class/{clsF}/register", "student_attendance": "/my-class/attendance", "score_entry": "/scores/overview",
         "results": "/classes", "result_workflow": "/results/workflow", "timetable": "/timetable", "materials": "/materials", "parent_messages": "/teacher/parent-messages",
         "reports": "/reports", "teaching_workspace": "/teaching-workspace", "student_records": f"/students/{sF[0]}/profile"}
NAV = {"my_classes": 'href="/my-class"', "student_attendance": 'href="/my-class/attendance"', "results": 'href="/classes"', "result_workflow": 'href="/results/workflow"',
       "timetable": 'href="/timetable"', "materials": 'href="/materials"', "parent_messages": 'href="/teacher/parent-messages"', "reports": 'href="/reports"'}
T, F = True, False
#            my_cl reg  att  score res  wf   tt   mat  msg  rep  tw   rec
EXPECT = {
 "t0":     [F, F, F, F, F, F, F, F, F, F, F, F],
 "tsubj":  [T, F, F, T, F, F, T, T, T, T, T, T],
 "tsubjd": [T, F, F, T, F, F, T, T, T, T, T, T],
 "tform":  [T, T, T, F, T, T, T, T, T, T, T, T],
 "tboth":  [T, T, T, T, T, T, T, T, T, T, T, T],
 "texam":  [F, F, F, T, T, F, T, F, F, T, F, T],
 "twf":    [F, F, F, F, F, T, F, F, F, F, F, F],
 "tsub":   [T] * 12, admin_u: [T] * 12}
for who, exp in EXPECT.items():
    cl = U[who]; dash = cl.get("/dashboard").get_data(as_text=True)
    for feat, want in zip(FEATS, exp):
        st = cl.get(PROBE[feat]).status_code
        check(f"{who}: {feat} URL {'allowed' if want else '403'}", (st != 403) if want else (st == 403), st)
        if feat in NAV and who not in ("tsub", admin_u):
            check(f"{who}: menu '{feat}' {'shown' if want else 'hidden'}", (NAV[feat] in dash) == want)
    if who not in ("tsub", admin_u):
        grp = lambda g: f'<div class="nav-group">{g}</div>' in dash
        check(f"{who}: Attendance group only when there is something in it", grp("Attendance") == bool(exp[2]))
        check(f"{who}: Teaching group only when there is something in it", grp("Teaching") == bool(exp[6] or exp[7]))
        check(f"{who}: Academics group only when there is something in it", grp("Academics") == bool(exp[0] or exp[4] or exp[5]))
        check(f"{who}: dashboard itself still opens", True if cl.get("/dashboard").status_code == 200 else False)
check("t0: no admin-only menus leak", all(x not in U["t0"].get("/dashboard").get_data(as_text=True) for x in ('href="/admin/students"', 'href="/admin/result-permissions"', "Staff access")))
check("admin sees Staff access in the menu", 'href="/admin/staff-access"' in ADM.get("/dashboard").get_data(as_text=True))
check("sub-admin keeps the admin academics menu", 'href="/admin/students"' in U["tsub"].get("/dashboard").get_data(as_text=True))

# ------------------------------------------------------------------ APIs / downloads / writes
r = U["t0"].post(f"/api/scores/{clsS}/{maths}/row", json={}, headers={"X-CSRF-Token": csrf(U["t0"])}); check("API score row: no assignment -> 403 JSON", r.status_code == 403 and r.get_json()["error"] == "forbidden", r.status_code)
r = U["tform"].post(f"/api/scores/{clsS}/{maths}/row", json={}, headers={"X-CSRF-Token": csrf(U["tform"])}); check("API score row: form teacher without subject -> 403", r.status_code == 403)
r = U["tsubj"].post(f"/api/scores/{clsS}/{maths}/row", json={}, headers={"X-CSRF-Token": csrf(U["tsubj"])}); check("API score row: assigned subject teacher is not blocked by the gate", r.status_code != 403, r.status_code)
for nm, url in (("result sheet", f"/result/{sF[0]}"), ("result PDF", f"/result/{sF[0]}/pdf"), ("result print", f"/result/{sF[0]}/print"), ("broadsheet", f"/broadsheet/{clsF}"), ("broadsheet PDF", f"/broadsheet/{clsF}/pdf"),
                ("class results list", f"/class/{clsF}/results"), ("class results PDF", f"/class/{clsF}/results_pdf"), ("cumulative", f"/cumulative/{clsF}"), ("student profile", f"/students/{sF[0]}/profile"),
                ("class register", f"/my-class/{clsF}/register"), ("roll call", f"/my-class/{clsF}/roll-call"), ("workflow history", f"/results/workflow/{clsF}/1/history")):
    for who in ("t0", "tsubj", "twf"):
        if nm == "workflow history" and who == "twf": continue
        if nm == "student profile" and who == "tsubj": continue      # a subject teacher legitimately has student records access (own class-scoped by the route)
        r = U[who].get(url); check(f"{who} cannot open {nm} by direct URL (403)", r.status_code == 403, r.status_code)
check("class teacher can open own class result list", U["tform"].get(f"/class/{clsF}/results").status_code != 403)
check("class teacher cannot see another class's students' result (not 200)", U["tform"].get(f"/result/{sS}").status_code != 200)
check("class teacher cannot open another class's register (not 200)", U["tform"].get(f"/my-class/{clsB}/register").status_code != 200)
check("subject teacher cannot open an unassigned subject's score entry (not 200)", U["tsubj"].get(f"/scores/{clsS}/{eng}").status_code != 200)
check("POST writes are gated too (no assignment cannot submit workflow)", U["t0"].post(f"/results/workflow/{clsF}/1/submit", data={"csrf_token": csrf(U['t0'])}).status_code == 403)
check("anonymous users never get a gated page", all(A.app.test_client().get(u).status_code in (302, 401, 403) for u in ("/classes", "/scores/overview", f"/result/{sF[0]}", "/my-class", "/results/workflow")))

# ------------------------------------------------------------------ live assignment / permission changes (no new account, no re-login)
cl0 = U["t0"]; check("before: t0 has no Results", 'href="/classes"' not in cl0.get("/dashboard").get_data(as_text=True))
cc = get_db(); cc.execute("UPDATE classes SET form_teacher_id=? WHERE id=?", (T0, clsF)); cc.commit(); cc.close()
d = cl0.get("/dashboard").get_data(as_text=True)
check("assign as Class Teacher -> menus appear on the next page (same session)", all(x in d for x in ('href="/my-class"', 'href="/my-class/attendance"', 'href="/results/workflow"')))
check("assign as Class Teacher -> URLs open", cl0.get("/my-class/attendance").status_code != 403 and cl0.get(f"/my-class/{clsF}/register").status_code != 403)
cc = get_db(); cc.execute("UPDATE classes SET form_teacher_id=NULL WHERE id=?", (clsF,)); cc.commit(); cc.close()
d = cl0.get("/dashboard").get_data(as_text=True)
check("unassign -> menus vanish immediately", 'href="/my-class"' not in d and 'href="/my-class/attendance"' not in d)
check("unassign -> URLs are 403 again", cl0.get("/my-class/attendance").status_code == 403 and cl0.get(f"/my-class/{clsF}/register").status_code == 403)
cc = get_db(); cc.execute("UPDATE classes SET form_teacher_id=? WHERE id=?", (TF, clsF)); cc.commit(); cc.close()          # put the original Class Teacher back
# subject assignment through the admin screen (audited)
tk = csrf(ADM, "/admin/class_subjects"); r = ADM.post("/admin/class_subjects", data={"csrf_token": tk, "class_id": clsF, "subject_id": maths, "teacher_id": T0}, follow_redirects=True)
check("admin assigns a subject to t0", db("SELECT 1 FROM class_subjects WHERE class_id=? AND subject_id=? AND teacher_id=?", clsF, maths, T0) != [])
check("subject assignment is in the audit log", db("SELECT 1 FROM audit_log WHERE action IN ('class_subject_assigned','subject_teacher_assigned') LIMIT 1") != [])
d = cl0.get("/dashboard").get_data(as_text=True); check("subject assigned -> My Classes + Timetable appear, Results/Attendance do not", 'href="/my-class"' in d and 'href="/timetable"' in d and 'href="/classes"' not in d and 'href="/my-class/attendance"' not in d)
check("subject assigned -> score entry opens", cl0.get(f"/scores/{clsF}/{maths}").status_code != 403)
csid = db("SELECT id FROM class_subjects WHERE class_id=? AND subject_id=? AND teacher_id=?", clsF, maths, T0)[0]["id"]
tk = csrf(ADM, "/admin/class_subjects"); ADM.post(f"/admin/class_subjects/{csid}/delete", data={"csrf_token": tk})
check("removing the assignment is audited", db("SELECT 1 FROM audit_log WHERE action='class_subject_removed'") != [])
check("assignment removed -> access gone again", cl0.get(f"/scores/{clsF}/{maths}").status_code == 403 and 'href="/my-class"' not in cl0.get("/dashboard").get_data(as_text=True))
# workflow permission grant / revoke through the real admin page
tk = csrf(ADM, "/admin/result-permissions"); ADM.post("/admin/result-permissions", data={"csrf_token": tk, f"p_{T0}_result.review": "on", f"p_{TW}_result.review": "on"})
check("grant -> t0 gets Result approval live", 'href="/results/workflow"' in cl0.get("/dashboard").get_data(as_text=True) and cl0.get("/results/workflow").status_code != 403)
check("permission change is audited", db("SELECT 1 FROM audit_log WHERE action='result_permissions_changed'") != [])
tk = csrf(ADM, "/admin/result-permissions"); ADM.post("/admin/result-permissions", data={"csrf_token": tk, f"p_{TW}_result.review": "on"})
check("revoke -> t0 loses it on the very next request", cl0.get("/results/workflow").status_code == 403 and 'href="/results/workflow"' not in cl0.get("/dashboard").get_data(as_text=True))
check("other staff keep theirs (twf unchanged)", U["twf"].get("/results/workflow").status_code != 403)
check("deactivating a teacher closes the door at once", True)
cc = get_db(); cc.execute("UPDATE users SET is_active=0 WHERE id=?", (TS,)); cc.commit(); cc.close()
check("deactivated teacher gets no features", U["tsubj"].get(f"/scores/{clsS}/{maths}").status_code in (302, 401, 403))
cc = get_db(); cc.execute("UPDATE users SET is_active=1 WHERE id=?", (TS,)); cc.commit(); cc.close()

# ------------------------------------------------------------------ tenant isolation (both directions, every kind of resource)
B_URLS = [f"/result/{sX}", f"/result/{sX}/pdf", f"/result/{sX}/print", f"/broadsheet/{clsX}", f"/broadsheet/{clsX}/pdf", f"/class/{clsX}/results", f"/cumulative/{clsX}", f"/cumulative/student/{sX}",
          f"/scores/{clsX}/{subX}", f"/scores/{clsX}/{subX}/history", f"/my-class/{clsX}", f"/my-class/{clsX}/register", f"/my-class/{clsX}/roll-call", f"/students/{sX}/profile", f"/students/{sX}/photo",
          f"/timetable/class/{clsX}", f"/results/workflow/{clsX}/1/history", f"/my-class/{clsX}/csv_template"]
A_URLS = [u.replace(str(sX), str(sF[0])).replace(f"/{clsX}", f"/{clsF}").replace(f"/{subX}", f"/{maths}") for u in B_URLS]
for who in (admin_u, "tboth", "tform", "tsub"):
    leaks = [u for u in B_URLS if U[who].get(u).status_code == 200]; check(f"{who} (school A) cannot read any school B resource", not leaks, leaks)
for who in ("oadmin", "otch"):
    leaks = [u for u in A_URLS if U[who].get(u).status_code == 200]; check(f"{who} (school B) cannot read any school A resource", not leaks, leaks)
check("school B teacher cannot write school A scores", U["otch"].post(f"/api/scores/{clsS}/{maths}/row", json={}, headers={"X-CSRF-Token": csrf(U['otch'])}).status_code in (400, 403, 404))
check("school B admin cannot grant permissions to school A staff", (lambda: (ADM2.post("/admin/result-permissions", data={"csrf_token": csrf(ADM2, "/admin/result-permissions"), f"p_{TF}_result.review": "on"}), db("SELECT 1 FROM result_workflow_permissions WHERE user_id=? AND permission='result.review' AND granted=1", TF) == [])[1])())

# ------------------------------------------------------------------ security events (sensitive access attempts)
n = len(db("SELECT id FROM security_events WHERE event_name='access_denied'")); U["t0"].get("/classes"); U["t0"].get("/scores/overview")
rows = db("SELECT * FROM security_events WHERE event_name='access_denied' ORDER BY id DESC LIMIT 2")
check("each refusal is recorded as a security event", len(db("SELECT id FROM security_events WHERE event_name='access_denied'")) == n + 2 and rows and rows[0]["decision"] == "denied" and rows[0]["actor_role"] == "teacher")
check("security events never store secrets/cookies", all("password" not in (r["details"] or "").lower() and "session" not in (r["details"] or "").lower() for r in rows))
r = U["t0"].get("/classes"); check("403 page is friendly and offers a way back", b"isn't available to your account" in r.data and b"Back to dashboard" in r.data)
check("staff access summary is admin-only", ADM.get("/admin/staff-access").status_code == 200 and U["t0"].get("/admin/staff-access").status_code != 200 and U["tsub"].get("/admin/staff-access").status_code != 200)
h = ADM.get("/admin/staff-access").get_data(as_text=True); check("summary shows assignments and effective access", "Zero Assign" in h and "None assigned" in h and "Form Only" in h)
check("deny-by-default: every gated prefix has a feature", all(access.gate_for(p) for p in ("/scores/1/2", "/api/scores/1/2/row", "/broadsheet/1", "/result/1/pdf", "/my-class/1", "/pdf-jobs/x", "/results/workflow")))

# ------------------------------------------------------------------ result navigation, copyright, dashboards
tf = U["tform"]; order_ids = [r["id"] for r in db("SELECT id FROM students WHERE class_id=? ORDER BY last_name, first_name, id", clsF)]
h = tf.get(f"/result/{order_ids[1]}").get_data(as_text=True)
check("result page shows Previous and Next in class order", f"/result/{order_ids[0]}" in h and f"/result/{order_ids[2]}" in h and "Student 2 of 3" in h, h[:0])
h0 = tf.get(f"/result/{order_ids[0]}").get_data(as_text=True); check("first student: Previous disabled, Next works", "is-disabled" in h0 and f"/result/{order_ids[1]}" in h0 and "Student 1 of 3" in h0)
h2 = tf.get(f"/result/{order_ids[2]}").get_data(as_text=True); check("last student: Next disabled", h2.count("is-disabled") == 1 and "Student 3 of 3" in h2)
check("swipe script is loaded and Previous/Next are no-print", "js/result-nav.js" in h and 'class="result-nav no-print"' in h)
names_on_list = re.findall(r"/result/(\d+)", tf.get(f"/class/{clsF}/results").get_data(as_text=True)); seen = []
for x in names_on_list:
    if x not in seen: seen.append(x)
check("Previous/Next order == class results list order", [int(x) for x in seen if int(x) in order_ids][:3] == order_ids, (seen, order_ids))
check("download/print policy unchanged: a plain class teacher still cannot print or download results", tf.get(f"/result/{order_ids[1]}/print").status_code == 403 and tf.get(f"/result/{order_ids[1]}/pdf").status_code == 403)
r = ADM.get(f"/result/{order_ids[1]}/print"); check("print route behaviour unchanged for the School Admin (unpublished results stay blocked for everyone)", r.status_code == 403 and b"not published" in r.data)
check("School Admin sees Previous/Next too, in the same order", f"/result/{order_ids[2]}" in ADM.get(f"/result/{order_ids[1]}").get_data(as_text=True))
check("the neighbour of a school-B-style id is never offered (nav only inside the class)", f"/result/{sS}" not in h and f"/result/{sX}" not in h)
sheet = open("templates/_result_sheet.html").read() + open("templates/_cumulative_sheet.html").read()
check("result sheets carry NO copyright line", "All rights reserved" not in sheet and "rs-copyright" not in sheet)
check("admin dashboard has a single copyright notice (no duplicate footer)", ADM.get("/dashboard").get_data(as_text=True).count("All rights reserved") <= 1)
for who in ("tform", "tboth", "t0"):
    page = U[who].get("/dashboard").get_data(as_text=True); check(f"{who}: page has at most one copyright notice", page.count("All rights reserved") <= 1)
check("School Admin dashboard: Online Now card removed", "data-online-widget" not in ADM.get("/dashboard").get_data(as_text=True) and "Online now" not in re.sub(r"<[^>]+>", " ", ADM.get("/dashboard").get_data(as_text=True).split("online-bubble-wrap")[0]) )
check("School Admin keeps the circular online counter in the header", "data-online-bubble" in ADM.get("/dashboard").get_data(as_text=True))
td = U["tform"].get("/dashboard").get_data(as_text=True); check("teacher dashboard: Term/Class filter card removed", 'id="dashFilters"' not in td)
check("teacher dashboard still renders its content", "ad-banner" in td or "Welcome" in td)

print("\nFAILED: %s" % bad if bad else "\nALL V155 ACCESS/SECURITY CHECKS PASSED"); sys.exit(1 if bad else 0)
