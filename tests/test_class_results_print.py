"""Print All and Download All use the single-print sheet, fetched in batches; a running PDF job can be cancelled."""
import subprocess, sys
from pathlib import Path
from test_result_download_matches_print import CODE as SETUP

CODE = SETUP.split("html_pdf.engine_available")[0] + r'''
cls = student["class_id"]
total = db.get_db().execute("SELECT COUNT(*) FROM students WHERE class_id=? AND is_active=1", (cls,)).fetchone()[0]
os.environ["DOC_BROWSER_MIN_MB"] = "99999999"          # a host without memory for a server browser
r = cl.get(f"/class/{cls}/results_pdf?term_id={term}")
assert r.status_code == 302 and "results_print" in r.location and "save=1" in r.location, (r.status_code, r.location)
page = cl.get(r.location)
assert page.status_code == 200 and b"results_sheets" in page.data and b'id="rsSave"' in page.data
assert b'class="rs-page"' not in page.data, "the page itself carries no sheets"
batch = cl.get(f"/class/{cls}/results_sheets?term_id={term}&offset=0")
assert batch.headers["X-Total"] == str(total) and batch.data.count(b'class="rs-page"') == min(10, total)
assert cl.get(f"/class/{cls}/results_sheets?term_id={term}&offset={total}").data == b""

store, _local = A._pdf_job_runtime()
job = store.create(school_id=school["id"], user_id=admin, kind="class_results", path="/x", filename="x.pdf", session={})
job_id = (job[0] if isinstance(job, tuple) else job)["id"]
assert store.cancel(job_id) and store.is_cancelled(job_id) and store.read(job_id)["status"] == "failed"
print("OK")
'''


def test_class_print_and_download_use_the_single_print_sheet():
    root = Path(__file__).resolve().parents[1]
    p = subprocess.run([sys.executable, "-c", CODE], cwd=root, capture_output=True, text=True, timeout=250)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-3000:]
