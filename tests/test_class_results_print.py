"""Print All Results uses the single-result sheet; Download goes to it when the server cannot render the same layout."""
import subprocess, sys
from pathlib import Path
from test_result_download_matches_print import CODE as SETUP

CODE = SETUP.split("html_pdf.engine_available")[0] + r'''
cls = student["class_id"]
c = db.get_db()
total = c.execute("SELECT COUNT(*) FROM students WHERE class_id=? AND is_active=1", (cls,)).fetchone()[0]
c.close()
html_pdf.engine_available = lambda: False
r = cl.get(f"/class/{cls}/results_pdf?term_id={term}")
assert r.status_code == 302 and "results_print" in r.location and "save=1" in r.location, (r.status_code, r.location)
page = cl.get(r.location)
assert page.status_code == 200 and page.data.count(b'class="rs-page"') == total, (page.status_code, total)
assert b'id="rsSave"' in page.data and b'result-sheet.css' in page.data
del html_pdf.engine_available
import importlib; importlib.reload(html_pdf)
if html_pdf.engine_available():
    from playwright.sync_api import sync_playwright
    body = page.get_data(as_text=True).replace("setTimeout(doPrint,350)", "0")
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"]); pg = b.new_page()
        css = open("static/css/result-sheet.css", encoding="utf-8").read()
        import re
        body = re.sub(r'<link rel="stylesheet" href="[^"]*result-sheet.css[^"]*">', "<style>" + css + "</style>", body)
        pg.set_content(body); pg.evaluate("window.dispatchEvent(new Event('beforeprint'))")
        pdf = pg.pdf(prefer_css_page_size=True, print_background=True); b.close()
    import io
    from pypdf import PdfReader
    n = len(PdfReader(io.BytesIO(pdf)).pages)
    assert n == total, (n, total)
    open("/tmp/class_print.pdf", "wb").write(pdf)
print("OK", total)
'''


def test_class_print_and_download_match():
    root = Path(__file__).resolve().parents[1]
    p = subprocess.run([sys.executable, "-c", CODE], cwd=root, capture_output=True, text=True, timeout=250)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-3000:]
