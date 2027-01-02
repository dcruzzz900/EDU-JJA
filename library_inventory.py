"""Library and Inventory (V175). Every row belongs to one school. Library: Admin, Sub-Admin, Librarian. Inventory: Admin, Sub-Admin."""
import datetime
from flask import flash, redirect, render_template, request, session, url_for


def register(app, get_db, log_audit, current_school_id, login_required, forbidden, roles_of):
    def can(area, conn):
        if session.get("role") in ("admin", "sub_admin"):
            return True
        if session.get("role") != "teacher":
            return False
        if area == "inventory":                  # any staff member (storekeeper, bursar...) the School Admin has given access
            return bool(conn.execute("SELECT 1 FROM staff_access WHERE school_id=? AND user_id=? AND permission='inventory'",
                                     (current_school_id(), session.get("user_id"))).fetchone())
        held, _ = roles_of(conn, session.get("user_id"), current_school_id())
        return "Librarian" in set(held)          # read from the database each time: removal applies at once

    app.context_processor(lambda: {"can_library": lambda: _nav("library"), "can_inventory": lambda: _nav("inventory")})

    def _nav(area):
        conn = get_db()
        try:
            return can(area, conn)
        finally:
            conn.close()

    def number(name, default=0):
        return max(-100000, min(100000, request.form.get(name, default, type=int)))

    def text(name, limit=200):
        return request.form.get(name, "").strip()[:limit]

    def done(conn, page, message, ok=True):
        if ok:
            log_audit(conn, session.get("role"), session.get("name"), f"{page}_change", message, school_id=current_school_id())
            conn.commit()
        conn.close()
        flash(message, "success" if ok else "error")
        return redirect(url_for(page))

    @app.route("/library", methods=["GET", "POST"])
    @login_required("admin", "sub_admin", "teacher")
    def library():
        conn = get_db(); sid = current_school_id()
        if not can("library", conn):
            conn.close()
            return forbidden("The library is managed by the Librarian and administrators.")
        if request.method == "POST":
            action, book_id = request.form.get("action"), request.form.get("book_id", type=int)
            if action == "add":
                title, copies = text("title"), number("copies", 1)
                if not title or copies < 1:
                    return done(conn, "library", "A title and at least one copy are required.", False)
                conn.execute("INSERT INTO library_books (school_id, title, author, code, copies) VALUES (?,?,?,?,?)",
                             (sid, title, text("author"), text("code", 60), copies))
                return done(conn, "library", f"Added book: {title} ({copies})")
            if action == "lend":
                who, due = text("borrower", 80), text("due_on", 10)
                person = conn.execute("SELECT first_name, last_name FROM students WHERE school_id=? AND admission_no=? AND is_active=1", (sid, who)).fetchone() if _has_school(conn) else \
                    conn.execute("SELECT s.first_name, s.last_name FROM students s JOIN classes c ON c.id=s.class_id WHERE c.school_id=? AND s.admission_no=? AND s.is_active=1", (sid, who)).fetchone()
                name = f"{person['last_name']} {person['first_name']}" if person else None
                if not name:
                    staff = conn.execute("SELECT name FROM users WHERE school_id=? AND username=? AND is_active=1", (sid, who)).fetchone()
                    name = staff["name"] if staff else None
                try:
                    datetime.date.fromisoformat(due)
                except ValueError:
                    due = ""
                if not name or not due:
                    return done(conn, "library", "Enter a valid admission number or staff username, and a due date.", False)
                # lock the book row first (PostgreSQL row lock / SQLite write lock) so two people cannot lend the last copy together
                conn.execute("UPDATE library_books SET copies=copies WHERE id=? AND school_id=?", (book_id, sid))
                cur = conn.execute("INSERT INTO library_loans (school_id, book_id, borrower_ref, borrower_name, issued_on, due_on) "
                                   "SELECT ?, b.id, ?, ?, ?, ? FROM library_books b WHERE b.id=? AND b.school_id=? AND b.is_active=1 "
                                   "AND b.copies > (SELECT COUNT(*) FROM library_loans l WHERE l.book_id=b.id AND l.returned_on IS NULL)",
                                   (sid, who, name, datetime.date.today().isoformat(), due, book_id, sid))
                return done(conn, "library", f"Lent to {name}, due {due}" if cur.rowcount == 1 else "No copy of that book is available.", cur.rowcount == 1)
            if action == "return":
                cur = conn.execute("UPDATE library_loans SET returned_on=? WHERE id=? AND school_id=? AND returned_on IS NULL",
                                   (datetime.date.today().isoformat(), request.form.get("loan_id", type=int), sid))
                return done(conn, "library", "Book returned." if cur.rowcount == 1 else "That loan is not open.", cur.rowcount == 1)
            if action == "remove":
                cur = conn.execute("UPDATE library_books SET is_active=0 WHERE id=? AND school_id=? AND NOT EXISTS "
                                   "(SELECT 1 FROM library_loans l WHERE l.book_id=library_books.id AND l.returned_on IS NULL)", (book_id, sid))
                return done(conn, "library", "Book removed." if cur.rowcount == 1 else "Return all copies before removing this book.", cur.rowcount == 1)
            return done(conn, "library", "Unknown action.", False)
        books = conn.execute("SELECT b.*, b.copies - (SELECT COUNT(*) FROM library_loans l WHERE l.book_id=b.id AND l.returned_on IS NULL) AS available "
                             "FROM library_books b WHERE b.school_id=? AND b.is_active=1 ORDER BY b.title", (sid,)).fetchall()
        loans = conn.execute("SELECT l.*, b.title FROM library_loans l JOIN library_books b ON b.id=l.book_id WHERE l.school_id=? "
                             "ORDER BY (l.returned_on IS NOT NULL), l.due_on LIMIT 1000", (sid,)).fetchall()
        conn.close()
        return render_template("library.html", books=books, loans=loans, today=datetime.date.today().isoformat())

    def _has_school(conn):
        return "school_id" in [c[0] for c in conn.execute("SELECT * FROM students LIMIT 0").description]

    @app.route("/inventory", methods=["GET", "POST"])
    @login_required("admin", "sub_admin", "teacher")
    def inventory():
        conn = get_db(); sid = current_school_id()
        if not can("inventory", conn):
            conn.close()
            return forbidden("Inventory is managed by administrators and staff the School Admin has given access.")
        if request.method == "POST":
            action = request.form.get("action")
            if action == "add":
                name, qty = text("name"), number("quantity")
                if not name or qty < 0:
                    return done(conn, "inventory", "A name and a quantity of zero or more are required.", False)
                conn.execute("INSERT INTO inventory_items (school_id, name, category, location, quantity, reorder_level) VALUES (?,?,?,?,?,?)",
                             (sid, name, text("category", 80), text("location", 80), qty, max(0, number("reorder_level"))))
                return done(conn, "inventory", f"Added item: {name} ({qty})")
            if action == "move":
                item_id, amount, note = request.form.get("item_id", type=int), number("amount"), text("note", 300)
                if request.form.get("direction") == "out":
                    amount = -abs(amount)
                else:
                    amount = abs(amount)
                if not amount or not note:
                    return done(conn, "inventory", "Enter a quantity and a note.", False)
                cur = conn.execute("UPDATE inventory_items SET quantity=quantity+? WHERE id=? AND school_id=? AND is_active=1 AND quantity+?>=0",
                                   (amount, item_id, sid, amount))
                if cur.rowcount != 1:
                    return done(conn, "inventory", "Not enough stock, or item not found.", False)
                conn.execute("INSERT INTO inventory_movements (school_id, item_id, amount, note, by_name, moved_on) VALUES (?,?,?,?,?,?)",
                             (sid, item_id, amount, note, session.get("name"), datetime.date.today().isoformat()))
                return done(conn, "inventory", f"Stock {'added' if amount > 0 else 'issued'}: {abs(amount)}")
            if action == "remove":
                cur = conn.execute("UPDATE inventory_items SET is_active=0 WHERE id=? AND school_id=?", (request.form.get("item_id", type=int), sid))
                return done(conn, "inventory", "Item removed." if cur.rowcount == 1 else "Item not found.", cur.rowcount == 1)
            return done(conn, "inventory", "Unknown action.", False)
        items = conn.execute("SELECT * FROM inventory_items WHERE school_id=? AND is_active=1 ORDER BY name", (sid,)).fetchall()
        moves = conn.execute("SELECT m.*, i.name FROM inventory_movements m JOIN inventory_items i ON i.id=m.item_id WHERE m.school_id=? "
                             "ORDER BY m.id DESC LIMIT 1000", (sid,)).fetchall()
        staff = []
        if session.get("role") == "admin":
            staff = conn.execute("SELECT u.id, u.name, u.username, a.user_id AS granted FROM users u LEFT JOIN staff_access a "
                                 "ON a.user_id=u.id AND a.school_id=u.school_id AND a.permission='inventory' "
                                 "WHERE u.school_id=? AND u.role='teacher' AND u.is_active=1 ORDER BY u.name", (sid,)).fetchall()
        conn.close()
        return render_template("inventory.html", items=items, moves=moves, staff=staff)

    @app.route("/inventory/access", methods=["POST"])
    @login_required("admin")
    def inventory_access():
        conn = get_db(); sid = current_school_id()
        user = conn.execute("SELECT id, name FROM users WHERE id=? AND school_id=? AND role='teacher' AND is_active=1",
                            (request.form.get("user_id", type=int), sid)).fetchone()
        if not user:
            return done(conn, "inventory", "Choose a staff member of this school.", False)
        conn.execute("DELETE FROM staff_access WHERE school_id=? AND user_id=? AND permission='inventory'", (sid, user["id"]))
        give = request.form.get("give") == "1"
        if give:
            conn.execute("INSERT INTO staff_access (school_id, user_id, permission) VALUES (?,?,'inventory')", (sid, user["id"]))
        return done(conn, "inventory", f"Inventory access {'given to' if give else 'removed from'} {user['name']}")
