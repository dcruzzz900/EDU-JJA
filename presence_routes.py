"""HTTP side of online-user monitoring (V154). See presence.py for the rules."""
import os

from flask import g, jsonify, render_template, request, session, redirect, url_for

import presence as P


def register_presence(app, deps):
    get_db, instance_dir, login_required = deps["get_db"], deps["INSTANCE_DIR"], deps["login_required"]
    store = P.PresenceStore(os.path.join(instance_dir, "presence.sqlite"))
    app.config["PRESENCE_STORE"] = store

    def actor():
        """(type, id, school_id, group, display) of the signed-in person after re-checking that the account is still active, or None."""
        conn = get_db()
        try:
            if session.get("platform_admin_id"):
                r = conn.execute("SELECT id,name FROM platform_admins WHERE id=?", (session["platform_admin_id"],)).fetchone()
                return ("platform", r["id"], 0, "platform", r["name"]) if r else None
            sid = session.get("school_id")
            if session.get("user_id") and sid:
                r = conn.execute("SELECT id,name,role,is_active FROM users WHERE id=? AND school_id=?", (session["user_id"], sid)).fetchone()
                return ("staff", r["id"], sid, P.group_for(r["role"]), r["name"]) if r and r["is_active"] else None
            if session.get("student_id") and sid:
                r = conn.execute("SELECT s.id, s.first_name, s.is_active FROM students s JOIN classes c ON c.id=s.class_id "
                                 "WHERE s.id=? AND c.school_id=?", (session["student_id"], sid)).fetchone()
                return ("student", r["id"], sid, "student", r["first_name"] or "Student") if r and r["is_active"] else None
            if session.get("parent_id") and sid:
                r = conn.execute("SELECT id,is_active FROM parent_accounts WHERE id=? AND school_id=?", (session["parent_id"], sid)).fetchone()
                return ("parent", r["id"], sid, "parent", "Parent") if r and r["is_active"] else None
        finally:
            conn.close()
        return None

    def schools_list():
        conn = get_db()
        try:
            return [(r["id"], r["name"]) for r in conn.execute("SELECT id,name FROM schools WHERE COALESCE(is_archived,0)=0 ORDER BY name").fetchall()]
        finally:
            conn.close()

    def summary_for_session():
        """What THIS person may see: Super Admin -> whole platform; School Admin -> their own school only (the school comes from the
        server-side session, never from the request); everyone else, Sub-Admins included -> None (V155). Cached for the request."""
        cached = getattr(g, "_online_summary", False)
        if cached is not False:
            return cached
        data = None
        try:
            if session.get("platform_admin_id"):
                data = P.platform_summary(store, schools_list())
            elif session.get("user_id") and session.get("role") == "admin" and session.get("school_id"):
                data = P.school_summary(store, session["school_id"])
        except Exception:
            app.logger.exception("online summary failed")
        g._online_summary = data
        return data

    app.jinja_env.globals["online_users_summary"] = summary_for_session
    app.jinja_env.globals["presence_interval"] = lambda: P.heartbeat_interval()

    @app.route("/api/presence/heartbeat", methods=["POST"])
    def presence_heartbeat():
        a = actor()
        if not a:
            return jsonify({"ok": False}), 401
        try:
            store.touch(*a)
        except Exception:
            app.logger.exception("presence heartbeat failed")
            return jsonify({"ok": False}), 503
        return jsonify({"ok": True, "interval": P.heartbeat_interval(), "timeout": P.timeout_seconds()})

    @app.route("/api/presence/online")
    def presence_online():
        if not actor():
            return jsonify({"ok": False}), 401
        data = summary_for_session()
        if data is None:
            return jsonify({"ok": False, "error": "forbidden"}), 403
        resp = jsonify(dict(data, ok=True))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/platform/online-users")
    def platform_online_users():
        if "platform_admin_id" not in session:
            return redirect(url_for("platform_login"))
        return render_template("platform_online_users.html")

    @app.before_request
    def _presence_signout():
        """Signing out removes the person at once (another open device re-appears with its next heartbeat)."""
        if request.endpoint in ("logout", "student_logout", "parent_logout", "platform_logout"):
            try:
                key = (("platform", session.get("platform_admin_id")), ("staff", session.get("user_id")),
                       ("student", session.get("student_id")), ("parent", session.get("parent_id")))
                for t, i in key:
                    if i:
                        store.remove(t, i)
            except Exception:
                app.logger.exception("presence sign-out failed")

    @app.after_request
    def _presence_touch(response):
        """Ordinary page views count as activity too (throttled), so a person is online even if JavaScript is blocked."""
        try:
            if (request.method == "GET" and response.status_code == 200 and response.mimetype == "text/html"
                    and not request.path.startswith(("/static", "/api/")) and request.endpoint
                    and any(session.get(k) for k in ("user_id", "student_id", "parent_id", "platform_admin_id"))):
                a = actor()
                if a:
                    store.touch(*a, throttle=P.TOUCH_THROTTLE_S)
        except Exception:
            app.logger.debug("presence touch skipped", exc_info=True)
        return response
