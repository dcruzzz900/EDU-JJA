"""Without Chromium, Download on a terminal result must open the print page, never a differently drawn PDF."""
import os, subprocess, sys
from pathlib import Path

CODE = r'''
import os, tempfile, sys
os.environ.update(DATA_DIR=tempfile.mkdtemp(), SECRET_KEY="t", BACKUP_SCHEDULER="0", PDF_AUTO_BACKGROUND_MIN_STUDENTS="0")
os.environ.pop("DATABASE_URL", None)
sys.path.insert(0, os.getcwd())
import app as A, db, html_pdf
c = db.get_db()
school = c.execute("SELECT id, tenant_id FROM schools ORDER BY id LIMIT 1").fetchone()
c.execute("UPDATE schools SET activation_status='active' WHERE id=?", (school["id"],))
admin = c.execute("SELECT id FROM users WHERE role='admin' AND school_id=?", (school["id"],)).fetchone()[0]
student = c.execute("SELECT id, class_id FROM students WHERE school_id=? LIMIT 1", (school["id"],)).fetchone()
term = c.execute("SELECT t.id FROM terms t JOIN sessions s ON s.id=t.session_id WHERE s.school_id=? AND t.is_active=1", (school["id"],)).fetchone()[0]
c.execute("INSERT INTO result_publication(school_id,tenant_id,class_id,term_id,status,published_at) VALUES (?,?,?,?,'published',CURRENT_TIMESTAMP)",
          (school["id"], school["tenant_id"], student["class_id"], term))
c.commit(); c.close()
cl = A.app.test_client()
with cl.session_transaction() as s:
    s.update(user_id=admin, role="admin", school_id=school["id"], tenant_id=school["tenant_id"], name="Admin")
html_pdf.engine_available = lambda: False
r = cl.get(f"/result/{student['id']}/pdf?term_id={term}")
assert r.status_code == 302 and "/print" in r.location and "save=1" in r.location, (r.status_code, r.location)
page = cl.get(r.location)
assert page.status_code == 200 and b'id="rsSave"' in page.data and b'id="rsDownload"' not in page.data, page.status_code
normal = cl.get(f"/result/{student['id']}/print?term_id={term}")
assert b'id="rsDownload"' in normal.data and b'id="rsSave"' not in normal.data
print("OK")
'''


def test_download_uses_the_print_page_when_there_is_no_browser():
    root = Path(__file__).resolve().parents[1]
    p = subprocess.run([sys.executable, "-c", CODE], cwd=root, capture_output=True, text=True, timeout=200)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-3000:]
