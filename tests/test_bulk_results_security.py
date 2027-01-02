"""Bulk results: permissions, publication, school isolation, the offline-download guard and one document per batch."""
import subprocess, sys
from pathlib import Path
from test_result_download_matches_print import CODE as SETUP

CODE = SETUP.split("html_pdf.engine_available")[0] + r'''
cls, sid = student["class_id"], school["id"]
total = db.get_db().execute("SELECT COUNT(*) FROM students WHERE class_id=? AND is_active=1", (cls,)).fetchone()[0]
urls = [f"/class/{cls}/results_pdf?term_id={term}", f"/class/{cls}/results_print?term_id={term}", f"/class/{cls}/results_sheets?term_id={term}"]

# offline preparation never builds PDFs, print views or student profiles
for u in urls + [urls[0] + "&background=1", f"/result/{student['id']}/pdf", f"/students/{student['id']}/profile"]:
    assert cl.get(u, headers={"X-SH-Prepare": "1"}).status_code == 204, u
assert cl.get(f"/students/{student['id']}/profile").status_code == 200

# one combined document per batch, one page per student (server renderer)
if html_pdf.engine_available():
    import io, os
    from pypdf import PdfReader
    os.environ["PDF_AUTO_BACKGROUND_MIN_STUDENTS"] = "0"
    seen, real = [], html_pdf.render_documents
    def spy(app, session, docs, **kw):
        seen.append(len(docs)); return real(app, session, docs, **kw)
    html_pdf.render_documents = spy
    r = cl.get(urls[0])
    assert r.status_code == 200 and r.mimetype == "application/pdf", (r.status_code, r.mimetype)
    assert seen == [1] and len(PdfReader(io.BytesIO(r.data)).pages) == total, (seen, total)
    html_pdf.render_documents = real

# a plain teacher may neither print nor download in bulk
c = db.get_db()
row = dict(c.execute("SELECT * FROM users WHERE id=?", (admin,)).fetchone())
row.update(username="plain.teacher", role="teacher", rbac_role=None, position=None, email=None)
row = {k: v for k, v in row.items() if k not in ("id", "client_uuid")}
teacher = c.execute(f"INSERT INTO users ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values())).lastrowid
c.execute("UPDATE classes SET form_teacher_id=? WHERE id=?", (teacher, cls)); c.commit(); c.close()
t = A.app.test_client()
with t.session_transaction() as s:
    s.update(user_id=teacher, role="teacher", school_id=sid, tenant_id=school["tenant_id"], name="T")
for u in urls:
    assert t.get(u).status_code == 403, ("teacher", u, t.get(u).status_code)

# a session for another school cannot reach this class
other = A.app.test_client()
with other.session_transaction() as s:
    s.update(user_id=admin, role="admin", school_id=sid + 999, tenant_id="another-tenant", name="X")
for u in urls:
    r = other.get(u)
    assert r.status_code != 200 and b"rs-page" not in r.data and r.mimetype != "application/pdf", ("isolation", u)

# unpublished results cannot be printed or downloaded, by either address
c = db.get_db(); c.execute("UPDATE result_publication SET status='draft' WHERE class_id=?", (cls,)); c.commit(); c.close()
for u in urls:
    r = cl.get(u)
    assert b"rs-page" not in r.data and r.mimetype != "application/pdf" and r.status_code != 200, ("unpublished", u, r.status_code)
print("OK")
'''


def test_bulk_results_are_safe_and_batched():
    root = Path(__file__).resolve().parents[1]
    p = subprocess.run([sys.executable, "-c", CODE], cwd=root, capture_output=True, text=True, timeout=250)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-3000:]
