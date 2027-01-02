"""Print All and Download All are the same completed PDF, and a running job can be cancelled."""
import subprocess, sys
from pathlib import Path
from test_result_download_matches_print import CODE as SETUP

CODE = SETUP.split("html_pdf.engine_available")[0] + r'''
import io
from pypdf import PdfReader
cls = student["class_id"]
total = db.get_db().execute("SELECT COUNT(*) FROM students WHERE class_id=? AND is_active=1", (cls,)).fetchone()[0]
os.environ["PDF_CLASS_ENGINE"] = "simple"
r = cl.get(f"/class/{cls}/results_print?term_id={term}")
assert r.status_code == 302 and "results_pdf" in r.location and "inline=1" in r.location, (r.status_code, r.location)
shown, saved = cl.get(r.location), cl.get(f"/class/{cls}/results_pdf?term_id={term}")
assert shown.status_code == saved.status_code == 200 and shown.data == saved.data, "one completed file for both"
assert shown.headers["Content-Disposition"].startswith("inline") and saved.headers["Content-Disposition"].startswith("attachment")
assert len(PdfReader(io.BytesIO(saved.data)).pages) == total

import pdf_jobs, tempfile
store = pdf_jobs.PdfJobStore(tempfile.mkdtemp()) if hasattr(pdf_jobs, "PdfJobStore") else None
store, _local = A._pdf_job_runtime()
job = store.create(school_id=school["id"], user_id=admin, kind="class_results", path="/x", filename="x.pdf", session={})
job_id = (job[0] if isinstance(job, tuple) else job)["id"]
assert store.cancel(job_id) and store.is_cancelled(job_id) and store.read(job_id)["status"] == "failed"
print("OK")
'''


def test_class_print_and_download_are_one_file():
    root = Path(__file__).resolve().parents[1]
    p = subprocess.run([sys.executable, "-c", CODE], cwd=root, capture_output=True, text=True, timeout=250)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-3000:]
