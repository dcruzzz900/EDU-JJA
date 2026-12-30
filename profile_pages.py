"""Student and staff profiles: two separate data builders with their own permissions, drawn by one shared React foundation.

Only existing records are shown. Where the system keeps no record (appraisals, leave ...) the page says so; nothing is
invented. Department, grade level, appointment date and similar come from the school's own custom staff fields.
Academic figures come from the existing Result Engine (build_result_data): no calculation is repeated here.
"""
from __future__ import annotations

import datetime
import io
import json
import os
import secrets
from xml.sax.saxutils import escape

from flask import abort, flash, jsonify, redirect, request, send_file, session, url_for
from werkzeug.utils import secure_filename

import profile_core as pc
from file_storage import NS_STAFF_DOCUMENTS, NS_STUDENT_DOCUMENTS, validation as fs_valid

PAGE = 20
TERMS_PER_PAGE = 3
DOC_TYPES = ("pdf", "jpg", "jpeg", "png")
DOC_CATEGORIES = ("Birth certificate", "Passport photograph", "Transfer / testimonial", "Medical record", "Other")
MAX_DOC = 1024 * 1024
ADMINS = ("admin", "sub_admin")


def info(title, rows):
    return {"type": "info", "title": title, "rows": [list(r) for r in rows]}


def table(title, columns, rows, empty, paged=None):
    return {"type": "table", "title": title, "columns": columns, "rows": rows, "empty": empty, "paged": paged}


def timeline(title, items, empty, paged=None):
    return {"type": "timeline", "title": title, "items": items, "empty": empty, "paged": paged}


def note(title, text):
    return {"type": "note", "title": title, "text": text}


def register_profile_pages(app, h):
    get_db, login_required = h["get_db"], h["login_required"]

    def sid():
        return session.get("school_id")

    def tid():
        return h["current_tenant_id"]()

    def when(value):
        return h["format_dmy"](value) if value else ""

    def rows_of(conn, sql, args=()):
        return conn.execute(sql, args).fetchall()

    def page_slice(conn, sql, args, page):
        total = conn.execute(f"SELECT COUNT(*) FROM ({sql}) q", args).fetchone()[0]
        found = rows_of(conn, sql + " LIMIT ? OFFSET ?", (*args, PAGE, (page - 1) * PAGE))
        return found, max(1, -(-total // PAGE))

    def custom_rows(conn, applies_to, entity_id):
        values = pc.load_values(conn, sid(), applies_to, entity_id)
        out = []
        for f in pc.load_fields(conn, sid(), tid(), applies_to):
            raw = values.get(f["id"])
            if raw and f["field_type"] in ("file", "image"):
                raw = "File on record"
            elif raw and str(raw).startswith("["):
                try:
                    raw = ", ".join(map(str, json.loads(raw)))
                except ValueError:
                    pass
            out.append((f["label"], raw or ""))
        return out

    # ------------------------------------------------------------------ student: permissions (same rule as before)
    def student_for_viewer(conn, student_id):
        """The student, or None unless this viewer may open the profile: school admin, or the class's form teacher."""
        student = h["student_in_school"](conn, student_id)
        if not student:
            return None
        if session.get("role") not in ADMINS and student["class_id"] not in h["form_teacher_class_ids"](conn, session["user_id"]):
            return None
        return student

    def may_see_documents(conn):
        """Birth certificates and the like are confidential: school admins and the Registrar / Admissions Officer."""
        if session.get("role") in ADMINS:
            return True
        return any(r["role"] == "Registrar / Admissions Officer" for r in h["active_role_assignments"](conn, session["user_id"], sid()))

    def may_view_results(conn, class_id):
        """The result page's own check, asked quietly (it normally leaves a flash message behind)."""
        before = list(session.get("_flashes", []))
        allowed = h["require_class_result_access"](conn, class_id) is None
        if not allowed:
            session["_flashes"] = before
        return allowed

    def documents_available(conn):
        """False on a PostgreSQL database that does not have the student_documents table yet (see migration file 190)."""
        try:
            conn.execute("SELECT 1 FROM student_documents LIMIT 1").fetchone()
            return True
        except Exception:
            conn.rollback()
            return False

    def attendance_counts(conn, student_id, term_id):
        counts = {}
        for r in rows_of(conn, "SELECT COALESCE(detail_status,status) st, COUNT(*) n FROM attendance_records WHERE student_id=? AND term_id=? "
                               "AND COALESCE(is_deleted,0)=0 GROUP BY COALESCE(detail_status,status)", (student_id, term_id)):
            counts[str(r["st"]).lower()] = r["n"]
        return counts

    def student_view(conn, student):
        s = dict(student)
        name = h["student_full_name"](student)
        klass = conn.execute("SELECT * FROM classes WHERE id=? AND school_id=?", (s["class_id"], sid())).fetchone()
        klass = dict(klass) if klass else {}
        term = h["current_term"](conn)
        session_row = conn.execute("SELECT name FROM sessions WHERE id=?", (term["session_id"],)).fetchone() if term else None
        subjects = conn.execute("SELECT COUNT(*) FROM class_subjects WHERE class_id=?", (s["class_id"],)).fetchone()[0]
        average, position, ratings = None, None, []
        counts = attendance_counts(conn, s["id"], term["id"]) if term else {}
        present = counts.get("present", 0) + counts.get("late", 0)
        marked = sum(counts.values())
        if term:
            if may_view_results(conn, h["student_class_for_term"](conn, s["id"], term["id"])):
                result = h["build_result_data"](conn, s["id"], term["id"])      # the Result Engine, never a second calculation
                if result["subjects_written"]:
                    average, position = result["average"], result["position_text"]
            ratings = rows_of(conn, "SELECT t.name, t.category, r.rating FROM student_skill_ratings r JOIN skill_traits t ON t.id=r.trait_id "
                                    "WHERE r.student_id=? AND r.term_id=? AND COALESCE(r.is_deleted,0)=0 AND t.school_id=? ORDER BY t.category,t.name",
                              (s["id"], term["id"], sid()))
        guardian = info("Parent / Guardian", [
            ("Parent/Guardian Name", s.get("parent_name")), ("Relationship", s.get("parent_relationship")),
            ("Parent/Guardian Phone", s.get("parent_phone")), ("Parent/Guardian Email", s.get("parent_email")),
            ("Parent/Guardian Address", s.get("parent_address")),
            ("Emergency Contact", " · ".join(x for x in (s.get("parent_name"), s.get("parent_phone")) if x))])
        extra = custom_rows(conn, "student", s["id"])
        overview = [info("Biodata", [
            ("Student's Phone", s.get("phone")), ("Email", s.get("email")), ("Religion", s.get("religion")),
            ("State / LGA", " / ".join(x or "—" for x in (s.get("state"), s.get("lga")))), ("Tribe", s.get("tribe")), ("Address", s.get("address")),
            ("Date of Admission", when(s.get("date_of_admission"))), ("Student Login", f"{s['username']} (active)" if s.get("username") else "Not set up")]
            + extra), guardian,
            info("Academic summary (current term)", [("Term", f"{session_row['name']} {term['name']}" if term else ""), ("Average", average),
                                                     ("Position", position), ("Subjects offered by the class", subjects)]),
            table("Behaviour and skills (current term)", ["Trait", "Area", "Rating"], [[r["name"], r["category"], r["rating"]] for r in ratings],
                  "No behaviour or skill ratings recorded this term.")]
        parent_links = [{"label": "View Parent Profile", "href": url_for("parent_profile", student_id=s["id"])}] if s.get("parent_phone") or s.get("parent_email") else []
        base = lambda tab: url_for("api_profile_student", student_id=s["id"], tab=tab)
        tabs = [{"key": "overview", "label": "Overview", "sections": overview},
                {"key": "academic", "label": "Academic Records", "url": base("academic")},
                {"key": "attendance", "label": "Attendance", "url": base("attendance")},
                {"key": "guardian", "label": "Parent/Guardian", "sections": [guardian] + ([{"type": "links", "title": "", "items": parent_links}] if parent_links else [])}]
        if may_see_documents(conn):
            tabs.append({"key": "documents", "label": "Documents", "url": base("documents")})
        tabs.append({"key": "history", "label": "History", "url": base("history")})
        actions = [{"label": "Edit Full Profile", "href": url_for("student_profile_edit", student_id=s["id"]), "primary": True}]
        if term:
            actions.append({"label": "Results", "href": url_for("result", student_id=s["id"], term_id=term["id"])})
        if h["result_downloads_allowed"]():
            actions.append({"label": "Print profile (PDF)", "href": url_for("student_profile_pdf", student_id=s["id"])})
        status = s.get("status") or "Active"
        return {"kind": "student", "name": name, "csrf": h["csrf_token"](),
                "photo": url_for("student_photo", student_id=s["id"]) if s.get("photo_filename") else None,
                "status": {"label": status, "tone": "ok" if status == "Active" else "warn"},
                "ids": [["Admission No. / Register No.", s.get("admission_no")], ["Class", klass.get("name")], ["Arm", klass.get("arm")],
                        ["Gender", s.get("gender")], ["Date of Birth", when(s.get("date_of_birth"))], ["Academic Session", session_row["name"] if session_row else ""]],
                "stats": [{"label": "Attendance", "value": f"{round(present * 100 / marked)}%" if marked else None, "hint": f"{present} of {marked} days this term" if marked else "No register yet"},
                          {"label": "Current average", "value": average}, {"label": "Subjects", "value": subjects},
                          {"label": "Behaviour ratings", "value": len(ratings), "hint": "recorded this term"}],
                "actions": actions, "tabs": tabs}

    def student_tab(conn, student, tab, page):
        stid = student["id"]
        if tab == "academic":
            terms = rows_of(conn, "SELECT t.id, t.name, se.name session_name FROM terms t JOIN sessions se ON se.id=t.session_id "
                                  "WHERE se.school_id=? AND EXISTS (SELECT 1 FROM scores sc WHERE sc.term_id=t.id AND sc.student_id=?) "
                                  "ORDER BY se.id DESC, t.id DESC", (sid(), stid))
            pages = max(1, -(-len(terms) // TERMS_PER_PAGE))
            sections = []
            with h["reuse_calculations"]():
                for term in terms[(page - 1) * TERMS_PER_PAGE: page * TERMS_PER_PAGE]:
                    class_id = h["student_class_for_term"](conn, stid, term["id"])
                    title = f"{term['session_name']} — {term['name']}"
                    if not may_view_results(conn, class_id):
                        sections.append({**note(title, "You do not have access to this class's results."), "paged": title})
                        continue
                    r = h["build_result_data"](conn, stid, term["id"])
                    pub = conn.execute("SELECT status FROM result_publication WHERE school_id=? AND class_id=? AND term_id=?",
                                       (sid(), class_id, term["id"])).fetchone()
                    state = "Published" if pub and pub["status"] == "published" else "Not yet published"
                    cols = ["Subject", "CA1", "CA2"] + (["CA3"] if r["show_ca3"] else []) + ["Exam", "Total", "Grade", "Position"]
                    body = [[x["name"], x["ca1"], x["ca2"]] + ([x.get("ca3")] if r["show_ca3"] else []) + [x["exam"], x["total"], x["grade"], x.get("position")]
                            for x in r["subjects"]]
                    sections.append(table(f"{title} · {state} · Average {r['average']} · Position {r['position_text']}", cols, body,
                                          "No scores recorded.", paged=title))
                    sections.append({"type": "links", "title": "", "paged": title + " link",
                                     "items": [{"label": f"Open the {term['name']} result sheet", "href": url_for("result", student_id=stid, term_id=term["id"])}]})
            return sections or [note("Academic records", "No scores have been recorded for this student.")], pages
        if tab == "attendance":
            summary = {}
            for r in rows_of(conn, "SELECT COALESCE(detail_status,status) st, COUNT(*) n FROM attendance_records WHERE student_id=? AND COALESCE(is_deleted,0)=0 "
                                   "GROUP BY COALESCE(detail_status,status)", (stid,)):
                summary[str(r["st"]).title()] = r["n"]
            found, pages = page_slice(conn, "SELECT date, COALESCE(detail_status,status) st FROM attendance_records WHERE student_id=? "
                                            "AND COALESCE(is_deleted,0)=0 ORDER BY date DESC, id DESC", (stid,), page)
            return [info("All recorded days", [("Days present", summary.get("Present", 0)), ("Days absent", summary.get("Absent", 0))]
                         + [(f"Days {k.lower()}", v) for k, v in sorted(summary.items()) if k not in ("Present", "Absent")]),
                    table("Attendance history", ["Date", "Status"], [[when(r["date"]), str(r["st"]).title()] for r in found], "No attendance recorded.", "att")], pages
        if tab == "history":
            items = []
            for r in rows_of(conn, "SELECT * FROM student_status_history WHERE student_id=? AND school_id=? ORDER BY id DESC", (stid, sid())):
                items.append({"when": when(r["effective_date"]), "title": f"Status: {r['previous_status'] or '—'} → {r['new_status']}",
                              "detail": " · ".join(x for x in (r["reason"], r["destination_school"] and f"to {r['destination_school']}",
                                                              r["previous_school"] and f"from {r['previous_school']}") if x)})
            classes = rows_of(conn, "SELECT se.name session_name, c.name class_name FROM enrollments e JOIN sessions se ON se.id=e.session_id "
                                    "JOIN classes c ON c.id=e.class_id WHERE e.student_id=? AND se.school_id=? ORDER BY se.id DESC", (stid, sid()))
            sections = [timeline("Status and transfers", items, "No status changes recorded."),
                        table("Classes by session", ["Session", "Class / Arm"], [[r["session_name"], r["class_name"]] for r in classes], "No class history yet.")]
            pages = 1
            if session.get("role") in ADMINS:
                found, pages = page_slice(conn, "SELECT created_at, actor_name, action FROM rbac_audit_log WHERE school_id=? AND entity_type='student' "
                                                "AND CAST(entity_id AS TEXT)=? ORDER BY id DESC", (sid(), str(stid)), page)
                sections.append(timeline("Profile changes", [{"when": r["created_at"], "title": r["action"].replace("_", " ").capitalize(),
                                                              "detail": f"by {r['actor_name']}" if r["actor_name"] else ""} for r in found],
                                         "No profile changes recorded.", "log"))
            return sections, pages
        if tab == "documents":
            if not may_see_documents(conn):
                abort(403)
            if not documents_available(conn):
                return [note("Student documents", "Document storage is not set up on this database yet.")], 1
            docs = rows_of(conn, "SELECT * FROM student_documents WHERE student_id=? AND school_id=? AND tenant_id=? ORDER BY id DESC", (stid, sid(), tid()))
            items = [{"name": d["original_filename"], "meta": f"{d['category']} · {round(d['size_bytes'] / 1024, 1)} KB · {str(d['uploaded_at'])[:10]}",
                      "view": url_for("student_document", document_id=d["id"]), "download": url_for("student_document", document_id=d["id"], download=1),
                      "remove": url_for("student_document_delete", document_id=d["id"]) if session.get("role") in ADMINS else None} for d in docs]
            return [{"type": "documents", "title": "Student documents", "items": items, "empty": "No documents uploaded yet.",
                     "upload": {"action": url_for("student_document_upload", student_id=stid), "accept": ".pdf,.jpg,.jpeg,.png", "max": MAX_DOC,
                                "categories": list(DOC_CATEGORIES), "help": "PDF, JPG or PNG, up to 1 MB."}}], 1
        abort(404)

    # ------------------------------------------------------------------ staff: permissions (same rule as before)
    def staff_for_viewer(conn, user_id):
        staff = conn.execute("SELECT * FROM users WHERE id=? AND school_id=? AND tenant_id=?", (user_id, sid(), tid())).fetchone()
        if not staff or (user_id != session.get("user_id") and session.get("role") not in ADMINS):
            return None
        return staff

    def assignments(conn, user_id):
        subjects = rows_of(conn, "SELECT c.id class_id, c.name class_name, s.id subject_id, s.name subject_name FROM class_subjects cs "
                                 "JOIN classes c ON c.id=cs.class_id JOIN subjects s ON s.id=cs.subject_id WHERE cs.teacher_id=? AND c.school_id=? "
                                 "ORDER BY c.name, s.name", (user_id, sid()))
        forms = [i for i in h["form_teacher_class_ids"](conn, user_id)]
        ids = sorted({r["class_id"] for r in subjects} | set(forms))
        names, students = {}, 0
        if ids:
            marks = ",".join("?" * len(ids))
            names = {r["id"]: r["name"] for r in rows_of(conn, f"SELECT id,name FROM classes WHERE school_id=? AND id IN ({marks})", (sid(), *ids))}
            students = conn.execute(f"SELECT COUNT(*) FROM students WHERE is_active=1 AND class_id IN ({marks})", ids).fetchone()[0]
        return subjects, [names[i] for i in forms if i in names], names, students

    def pick(rows, *words):
        return next((v for k, v in rows if any(w in k.lower() for w in words) and v), "")

    def staff_view(conn, staff):
        u = dict(staff)
        uid = u["id"]
        is_self = uid == session.get("user_id")
        extra = custom_rows(conn, "staff", uid)
        subjects, forms, classes, student_count = assignments(conn, uid)
        designation = h["POSITION_LABELS"].get(u.get("position"), u.get("position") or (u.get("role") or "").replace("_", " ").title())
        full = " ".join(x for x in (u.get("title"), u.get("first_name") or u.get("name"), u.get("surname"), u.get("other_names")) if x)
        appointed = pick(extra, "appointment date", "date of appointment", "date of first appointment", "date employed")
        employment = pick(extra, "employment status") or ("Active" if u.get("is_active") else "Inactive")
        department, grade = pick(extra, "department"), pick(extra, "grade level")
        years = None
        try:
            years = max(0, int((datetime.date.today() - datetime.date.fromisoformat(str(appointed)[:10])).days // 365.25))
        except ValueError:
            pass
        marked = conn.execute("SELECT COUNT(*) FROM staff_attendance WHERE school_id=? AND user_id=? AND COALESCE(is_deleted,0)=0", (sid(), uid)).fetchone()[0]
        present = conn.execute("SELECT COUNT(*) FROM staff_attendance WHERE school_id=? AND user_id=? AND COALESCE(is_deleted,0)=0 "
                               "AND LOWER(status) IN ('present','late')", (sid(), uid)).fetchone()[0]
        qualification = u.get("qualifications")
        academic_words = ("qualif", "certif", "institution", "training", "degree", "course")
        overview = [info("Personal and employment summary", [
            ("Username", u.get("username")), ("Email", u.get("email")), ("Phone", u.get("phone")), ("Second phone", u.get("phone2")),
            ("Date of Birth", when(u.get("date_of_birth"))), ("State / LGA", " / ".join(x or "—" for x in (u.get("state"), u.get("lga")))),
            ("Address", u.get("address")), ("Name at signup", u.get("signup_name") or u.get("name"))] + extra),
            info("Role & Assignments", [("Subjects Taught", ", ".join(sorted({r["subject_name"] for r in subjects}))),
                                        ("Classes Taught (subjects)", ", ".join(sorted({r["class_name"] for r in subjects}))),
                                        ("Class Teacher / Form Teacher Of", ", ".join(forms))])]
        if is_self and subjects:
            overview.append({"type": "links", "title": "Enter scores for my subjects", "items": [
                {"label": f"{r['class_name']} — {r['subject_name']}", "href": url_for("score_entry", class_id=r["class_id"], subject_id=r["subject_id"])} for r in subjects]})
        base = lambda tab: url_for("api_profile_staff", user_id=uid, tab=tab)
        actions = []
        if is_self or session.get("role") == "admin":
            actions.append({"label": "Edit Profile", "href": url_for("staff_profile_edit", user_id=uid), "primary": True})
        if is_self:
            actions.append({"label": "Change Password", "href": url_for("change_password")})
        actions.append({"label": "Print profile (PDF)", "href": url_for("staff_profile_pdf", user_id=uid)})
        return {"kind": "staff", "name": full, "csrf": h["csrf_token"](),
                "photo": url_for("staff_photo", user_id=uid) if u.get("photo_filename") else None,
                "status": {"label": employment, "tone": "ok" if u.get("is_active") else "off"},
                "ids": [["Staff ID", u.get("staff_id")], ["Gender", u.get("gender")], ["Designation", designation], ["Department", department],
                        ["Appointment date", when(appointed) if years is not None else appointed], ["Qualification", qualification],
                        ["Email", u.get("email")], ["Phone", u.get("phone")]],
                "stats": [{"label": "Assigned classes", "value": len(classes)}, {"label": "Assigned students", "value": student_count},
                          {"label": "Years of service", "value": years, "hint": "" if years is not None else "No appointment date recorded"},
                          {"label": "Attendance", "value": f"{round(present * 100 / marked)}%" if marked else None, "hint": f"{present} of {marked} recorded days" if marked else "No register yet"}],
                "actions": actions,
                "tabs": [{"key": "overview", "label": "Overview", "sections": overview},
                         {"key": "academic", "label": "Academic Details", "sections": [info("Qualifications, certificates and training",
                             [("Qualification", qualification)] + [(k, v) for k, v in extra if any(w in k.lower() for w in academic_words)])]},
                         {"key": "employment", "label": "Employment", "url": base("employment")},
                         {"key": "performance", "label": "Performance", "url": base("performance")},
                         {"key": "documents", "label": "Documents", "url": base("documents")},
                         {"key": "history", "label": "History", "url": base("history")}]}

    def staff_tab(conn, staff, tab, page):
        uid = staff["id"]
        is_self = uid == session.get("user_id")
        if tab == "employment":
            extra = custom_rows(conn, "staff", uid)
            roles = rows_of(conn, "SELECT role, department, status, start_date, end_date FROM role_assignments WHERE user_id=? AND school_id=? ORDER BY id DESC", (uid, sid()))
            return [info("Appointment", [("Designation", h["POSITION_LABELS"].get(staff["position"], staff["position"] or staff["role"])),
                                         ("Department", pick(extra, "department")), ("Grade level", pick(extra, "grade level")),
                                         ("Appointment date", pick(extra, "appointment date", "date of appointment", "date of first appointment", "date employed"))]),
                    table("Assigned roles", ["Role", "Department", "Status", "From", "To"],
                          [[r["role"], r["department"], r["status"], when(r["start_date"]), when(r["end_date"])] for r in roles], "No additional roles assigned."),
                    note("Promotions", "This system does not keep promotion records yet.")], 1
        if tab == "performance":
            found, pages = page_slice(conn, "SELECT date, status, check_in_at, check_out_at FROM staff_attendance WHERE school_id=? AND user_id=? "
                                            "AND COALESCE(is_deleted,0)=0 ORDER BY date DESC, id DESC", (sid(), uid), page)
            return [table("Attendance and punctuality", ["Date", "Status", "Arrived", "Left"],
                          [[when(r["date"]), str(r["status"]).title(), str(r["check_in_at"] or "")[11:16], str(r["check_out_at"] or "")[11:16]] for r in found],
                          "No attendance recorded.", "att"),
                    note("Appraisals", "No appraisals are recorded in this system, so no rating is shown.")], pages
        if tab == "documents":
            docs = rows_of(conn, "SELECT * FROM staff_documents WHERE user_id=? AND school_id=? AND tenant_id=? ORDER BY id DESC", (uid, sid(), tid()))
            items = [{"name": d["original_filename"], "meta": f"{round(d['size_bytes'] / 1024, 1)} KB · {str(d['uploaded_at'])[:10]}",
                      "view": url_for("staff_document", document_id=d["id"]), "download": url_for("staff_document", document_id=d["id"], download=1),
                      "remove": url_for("delete_staff_document", document_id=d["id"])} for d in docs]
            return [{"type": "documents", "title": "Appointment letters, certificates and employment documents", "items": items, "empty": "No documents uploaded yet.",
                     "upload": {"action": url_for("upload_staff_document"), "accept": ".pdf,.doc,.docx,.jpg,.jpeg,.png", "max": MAX_DOC,
                                "categories": None, "help": "PDF, Word, JPG or PNG, up to 1 MB."} if is_self else None}], 1
        if tab == "history":
            items = [{"when": str(r["created_at"])[:10], "title": str(r["action"]).replace("_", " ").capitalize(),
                      "detail": " → ".join(x for x in (r["previous_role"], r["new_role"]) if x)}
                     for r in rows_of(conn, "SELECT * FROM role_assignment_audit WHERE user_id=? AND school_id=? ORDER BY id DESC LIMIT 50", (uid, sid()))]
            items += [{"when": str(r["changed_at"])[:10], "title": "Name changed", "detail": f"{r['previous_name']} → {r['new_name']}"}
                      for r in rows_of(conn, "SELECT * FROM staff_name_history WHERE user_id=? AND school_id=? ORDER BY id DESC", (uid, sid()))]
            found, pages = page_slice(conn, "SELECT created_at, actor_name, action FROM rbac_audit_log WHERE school_id=? AND entity_type IN ('staff','user') "
                                            "AND CAST(entity_id AS TEXT)=? ORDER BY id DESC", (sid(), str(uid)), page)
            return [timeline("Roles and name changes", items, "No role or name changes recorded."),
                    timeline("Profile changes", [{"when": r["created_at"], "title": r["action"].replace("_", " ").capitalize(),
                                                  "detail": f"by {r['actor_name']}" if r["actor_name"] else ""} for r in found], "No profile changes recorded.", "log"),
                    note("Transfers and leave", "This system does not keep transfer or leave records yet.")], pages
        abort(404)

    # ------------------------------------------------------------------ JSON for the lazy tabs
    def tab_response(finder, builder, key, tab):
        page = max(1, request.args.get("page", 1, type=int))
        conn = get_db()
        try:
            record = finder(conn, key)
            if not record:
                return jsonify(error="forbidden"), 403                # same answer for another school's record
            sections, pages = builder(conn, record, tab, page)
            response = jsonify(sections=sections, page=page, pages=pages)
            response.headers["Cache-Control"] = "private, no-cache"
            return response
        finally:
            conn.close()

    @app.route("/api/profile/student/<int:student_id>/<tab>")
    @login_required()
    def api_profile_student(student_id, tab):
        return tab_response(student_for_viewer, student_tab, student_id, tab)

    @app.route("/api/profile/staff/<int:user_id>/<tab>")
    @login_required()
    def api_profile_staff(user_id, tab):
        return tab_response(staff_for_viewer, staff_tab, user_id, tab)

    # ------------------------------------------------------------------ student documents
    def actor():
        return {"type": "staff", "id": session.get("user_id"), "name": session.get("name"), "role": session.get("role"), "school_id": sid(), "tenant_id": tid()}

    @app.route("/students/<int:student_id>/documents", methods=["POST"])
    @login_required()
    def student_document_upload(student_id):
        conn = get_db()
        try:
            if not h["student_in_school"](conn, student_id) or not may_see_documents(conn):
                abort(403)
            if not documents_available(conn):
                abort(503)
            back = redirect(url_for("student_profile", student_id=student_id) + "#documents") if session.get("role") in ADMINS else redirect(url_for("dashboard"))
            upload = request.files.get("document")
            ext = upload.filename.rsplit(".", 1)[-1].lower() if upload and "." in (upload.filename or "") else ""
            data = upload.read(MAX_DOC + 1) if upload else b""
            problem = ("Choose a document to upload." if not data else "The document must not exceed 1 MB." if len(data) > MAX_DOC
                       else "Documents must be PDF, JPG or PNG." if ext not in DOC_TYPES
                       else "The file's content does not match its type." if not fs_valid.signature_matches(ext, data) else None)
            category = request.form.get("category") if request.form.get("category") in DOC_CATEGORIES else "Other"
            if problem:
                flash(problem, "error")
                return back
            stored = f"{secrets.token_hex(12)}.{ext}"
            key = f"{sid()}/{student_id}/{stored}"
            failed = h["storage_put"](NS_STUDENT_DOCUMENTS, key, data, fs_valid.content_type_for_extension(ext))
            if failed:
                flash(failed, "error")
                return back
            try:
                filename = secure_filename(upload.filename) or f"document.{ext}"
                conn.execute("INSERT INTO student_documents(school_id,tenant_id,student_id,category,original_filename,stored_filename,mime_type,size_bytes,uploaded_by) "
                             "VALUES(?,?,?,?,?,?,?,?,?)", (sid(), tid(), student_id, category, filename, stored,
                                                           fs_valid.content_type_for_extension(ext), len(data), session.get("user_id")))
                pc.audit(conn, actor(), "student_document_uploaded", "student", student_id, {"category": category, "file": filename}, ip=request.remote_addr)
                conn.commit()
            except Exception:
                conn.rollback()
                h["storage_delete"](NS_STUDENT_DOCUMENTS, key)
                raise
            flash("Document uploaded.", "success")
            return back
        finally:
            conn.close()

    def document_of_this_school(conn, document_id):
        doc = conn.execute("SELECT * FROM student_documents WHERE id=? AND school_id=? AND tenant_id=?", (document_id, sid(), tid())).fetchone()
        if not doc:
            abort(404)
        if not may_see_documents(conn):
            abort(403)
        return doc

    @app.route("/student-document/<int:document_id>")
    @login_required()
    def student_document(document_id):
        conn = get_db()
        try:
            doc = document_of_this_school(conn, document_id)
        finally:
            conn.close()
        return h["fs_http"].serve(h["STORAGE"], NS_STUDENT_DOCUMENTS, f"{doc['school_id']}/{doc['student_id']}/{doc['stored_filename']}",
                                  download_name=doc["original_filename"], as_attachment=request.args.get("download") == "1")

    @app.route("/student-document/<int:document_id>/delete", methods=["POST"])
    @login_required("admin", "sub_admin")
    def student_document_delete(document_id):
        conn = get_db()
        try:
            doc = document_of_this_school(conn, document_id)
            conn.execute("DELETE FROM student_documents WHERE id=? AND school_id=?", (document_id, sid()))
            pc.audit(conn, actor(), "student_document_removed", "student", doc["student_id"], {"file": doc["original_filename"]}, ip=request.remote_addr)
            conn.commit()
        finally:
            conn.close()
        h["storage_delete"](NS_STUDENT_DOCUMENTS, f"{doc['school_id']}/{doc['student_id']}/{doc['stored_filename']}")
        flash("Document removed.", "success")
        return redirect(url_for("student_profile", student_id=doc["student_id"]) + "#documents")

    # ------------------------------------------------------------------ A4 printouts
    def profile_pdf(conn, view, filename):
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
        school = conn.execute("SELECT name, logo_filename FROM schools WHERE id=?", (sid(),)).fetchone()
        styles = getSampleStyleSheet()
        text = lambda v, s="BodyText": Paragraph(escape(str(v if v not in (None, "") else "Not recorded")), styles[s])

        def picture(namespace, name, w, ht):
            path = h["stored_path"](namespace, name) if name else None
            try:
                return Image(path, width=w, height=ht, kind="proportional") if path and os.path.exists(path) else ""
            except Exception:
                return ""
        record = view.pop("_record")
        head = Table([[picture(h["NS_LOGOS"], school["logo_filename"], 60, 60),
                       [text(school["name"], "Title"), text("Student Biodata" if view["kind"] == "student" else "Staff Profile", "Heading2")],
                       picture(record[0], record[1], 70, 88)]], colWidths=[75, 373, 75])
        head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c9d3e3")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef2f9"))])
        story = [head, Spacer(1, 10), text(view["name"], "Heading1")]
        blocks = [("Identification", view["ids"] + [["Status", view["status"]["label"]]])]
        blocks += [(s["title"], s["rows"]) for t in view["tabs"] if t["key"] != "guardian" for s in t.get("sections", []) if s["type"] == "info"]
        for title, rows in blocks:
            body = Table([[text(k), text(v)] for k, v in rows], colWidths=[170, 353])
            body.setStyle(grid)
            story += [text(title, "Heading3"), body, Spacer(1, 6)]
        story.append(text(f"Printed {datetime.date.today():%d/%m/%Y} by {session.get('name') or 'staff'}. Confidential."))
        out = io.BytesIO()
        SimpleDocTemplate(out, pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36, title=view["name"]).build(story)
        out.seek(0)
        return send_file(out, mimetype="application/pdf", as_attachment=False, download_name=secure_filename(filename))

    @app.route("/students/<int:student_id>/profile.pdf")
    @login_required()
    def student_profile_pdf(student_id):                    # also in RESULT_DOWNLOAD_ENDPOINTS: needs download permission
        conn = get_db()
        try:
            student = student_for_viewer(conn, student_id)
            if not student:
                abort(403)
            view = student_view(conn, student)
            view["_record"] = (h["NS_STUDENT_PHOTOS"], student["photo_filename"])
            return profile_pdf(conn, view, f"student_{student['admission_no']}.pdf")
        finally:
            conn.close()

    @app.route("/staff/<int:user_id>/profile.pdf")
    @login_required()
    def staff_profile_pdf(user_id):                         # own profile, or a school admin
        conn = get_db()
        try:
            staff = staff_for_viewer(conn, user_id)
            if not staff:
                abort(403)
            view = staff_view(conn, staff)
            view["_record"] = (h["NS_STAFF_PHOTOS"], staff["photo_filename"])
            return profile_pdf(conn, view, f"staff_{staff['staff_id'] or user_id}.pdf")
        finally:
            conn.close()

    return student_view, staff_view
