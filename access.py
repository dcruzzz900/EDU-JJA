"""V155 - ONE central access policy.

The navigation, the dashboards and the route gate all ask THIS module what a signed-in person may use, and it answers from the live
database (classes the person is Form Teacher of, subjects they are assigned, workflow permissions the School Admin granted, senior
oversight roles). A role label alone never opens a feature: a Teacher with no class or subject assignment gets none of the
class-dependent features, and the moment the School Admin changes an assignment or permission the person's menu and access change on
their very next request - no new account, no stale session.

    compute_caps(...)   -> {feature_key: bool}   (pure: takes a user row, used for the signed-in person AND for the admin summary page)
    register_access()   -> context processor `nav` (menus), before_request gate (403 + security event, deny-by-default for staff
                           features), and the School Admin's read-only "Staff access summary" page.

Frontend visibility and backend enforcement use the same capability, so a hidden menu is also a closed door.
"""
import re
from flask import abort, g, jsonify, redirect, render_template, request, session, url_for

ADMIN_LIKE = ("admin", "sub_admin")

FEATURES = {
    "my_classes": "My Classes (classes and subjects assigned to you)",
    "class_register": "My Class Register / student login codes (Class Teacher)",
    "student_attendance": "Student attendance / roll call (Class Teacher)",
    "score_entry": "Score entry for assigned subjects",
    "results": "Class results, broadsheets and result sheets",
    "result_workflow": "Result submission / review workflow",
    "timetable": "Timetable",
    "materials": "Learning materials",
    "parent_messages": "Parent messages",
    "reports": "Reports",
    "teaching_workspace": "Teaching workspace",
    "student_records": "Student profiles and records",
}

# URL prefix -> feature. Longest prefix wins. A staff (role 'teacher') request to any of these needs the feature, else 403.
GATES = [
    (re.compile(r"^/my-class/attendance"), "student_attendance"),
    (re.compile(r"^/my-class/\d+/roll-call"), "student_attendance"),
    (re.compile(r"^/my-class/\d+"), "class_register"),
    (re.compile(r"^/my-class/?$"), "my_classes"),
    (re.compile(r"^/class-login-codes"), "class_register"),
    (re.compile(r"^/classes/\d+/login-code"), "class_register"),
    (re.compile(r"^/scores"), "score_entry"),
    (re.compile(r"^/api/scores"), "score_entry"),
    (re.compile(r"^/classes/?$"), "results"),
    (re.compile(r"^/class/\d+"), "results"),
    (re.compile(r"^/broadsheet/"), "results"),
    (re.compile(r"^/result/"), "results"),
    (re.compile(r"^/cumulative/"), "results"),
    (re.compile(r"^/results/workflow"), "result_workflow"),
    (re.compile(r"^/timetable"), "timetable"),
    (re.compile(r"^/materials"), "materials"),
    (re.compile(r"^/teacher/parent-messages"), "parent_messages"),
    (re.compile(r"^/reports"), "reports"),
    (re.compile(r"^/teaching-workspace"), "teaching_workspace"),
    (re.compile(r"^/students/\d+/(profile|parent|photo|status-history|set_login|remove_login)"), "student_records"),
    (re.compile(r"^/pdf-jobs"), "results"),
]


class Caps(dict):
    """Template-friendly capability set: ``nav.results``; anything unknown is False (deny by default)."""
    def __getattr__(self, k):
        return self.get(k, False)


def compute_caps(conn, school_id, user, helpers):
    """Capabilities for one staff user row (id, role, position, rbac_role). ``helpers`` carries the app's own assignment / role functions so
    the answer matches the rest of the system exactly. Never raises: any failure means NO capabilities."""
    caps = Caps({k: False for k in FEATURES})
    try:
        role = user["role"]
        if role in ADMIN_LIKE:
            return Caps({k: True for k in FEATURES})
        if role != "teacher":
            return caps
        uid = user["id"]
        assigned = helpers["teacher_assigned_classes"](conn, school_id, uid)
        form = {c["id"] for c in assigned if c["is_form"]}
        has_subject = any(c["subjects"] for c in assigned)
        held = set()
        if user["rbac_role"]:
            held.add(helpers["canonical_rbac_role"](user["rbac_role"]))
        for a in helpers["active_role_assignments"](conn, uid, school_id):
            held.add(helpers["canonical_rbac_role"](a["role"]))
        senior = bool(held & helpers["SENIOR_RBAC_ROLES"]) or helpers["can_view_all_results"](role, user["position"])
        registrar = any("registrar" in (r or "").lower() for r in held)          # Registrar duty: student records, no class assignment needed
        subject_only = (user["rbac_role"] or "") == "Subject Teacher"
        wf = any(helpers["has_workflow_permission"](conn, uid, p) for p in helpers["WORKFLOW_PERMISSIONS"])
        any_class = bool(assigned)
        caps.update({
            "my_classes": any_class,
            "class_register": bool(form),
            "student_attendance": bool(form),
            "score_entry": has_subject or senior,
            "results": (bool(form) and not subject_only) or senior,
            "result_workflow": wf or bool(form),
            "timetable": any_class or senior,
            "materials": any_class,
            "parent_messages": any_class,
            "reports": any_class or senior,
            "teaching_workspace": any_class,
            "student_records": any_class or senior or registrar,
        })
    except Exception:
        return Caps({k: False for k in FEATURES})
    return caps


def gate_for(path):
    for rx, feature in GATES:
        if rx.match(path):
            return feature
    return None


def register_access(app, helpers):
    get_db, security_event, current_school_id = helpers["get_db"], helpers["security_event"], helpers["current_school_id"]
    login_required, log_audit = helpers["login_required"], helpers["log_audit"]

    def my_caps():
        """The signed-in person's capabilities, computed once per request from the database (never from a stale session)."""
        cached = getattr(g, "_caps", None)
        if cached is not None:
            return cached
        caps = Caps({k: False for k in FEATURES})
        uid = session.get("user_id")
        if uid and session.get("school_id"):
            conn = get_db()
            try:
                u = conn.execute("SELECT id, role, position, rbac_role FROM users WHERE id=? AND school_id=? AND COALESCE(is_active,1)=1",
                                 (uid, session["school_id"])).fetchone()
                if u:
                    caps = compute_caps(conn, session["school_id"], u, helpers)
            finally:
                conn.close()
        g._caps = caps
        return caps

    app.jinja_env.globals["nav_caps"] = my_caps

    @app.context_processor
    def _inject_nav():
        return {"nav": my_caps()}

    @app.before_request
    def _staff_feature_gate():
        """Deny-by-default for staff features: a 'teacher' account needs the matching capability for every gated URL (GET, POST, API,
        download). School Admin / Sub-Admin are unaffected; every refusal is a 403 and is written to the security events."""
        if session.get("role") != "teacher" or not session.get("user_id"):
            return None
        feature = gate_for(request.path)
        if not feature or my_caps().get(feature):
            return None
        try:
            conn = get_db()
            security_event(conn, "access_denied", decision="denied", details=f"{feature}: {request.method} {request.path}"[:300],
                           resource_type="feature", resource_id=None, school_id=session.get("school_id"))
            conn.commit(); conn.close()
        except Exception:
            pass
        if request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json":
            return jsonify({"ok": False, "error": "forbidden", "message": "You do not have access to this feature."}), 403
        return render_template("access_denied.html", feature_label=FEATURES.get(feature, feature)), 403

    @app.route("/admin/staff-access")
    @login_required("admin")
    def staff_access_summary():
        """Read-only: what every staff member can use RIGHT NOW and why (assignments + permissions), so an admin never has to guess."""
        conn = get_db(); sid = current_school_id()
        rows = []
        for u in conn.execute("SELECT id, name, username, role, position, rbac_role FROM users WHERE school_id=? AND role IN ('teacher','sub_admin') "
                              "AND COALESCE(is_active,1)=1 ORDER BY name", (sid,)).fetchall():
            caps = compute_caps(conn, sid, u, helpers)
            assigned = helpers["teacher_assigned_classes"](conn, sid, u["id"]) if u["role"] == "teacher" else []
            rows.append({"u": u, "assigned": assigned, "caps": [FEATURES[k] for k, v in caps.items() if v and k in FEATURES],
                         "none": not any(caps.values())})
        conn.close()
        return render_template("staff_access.html", rows=rows)
