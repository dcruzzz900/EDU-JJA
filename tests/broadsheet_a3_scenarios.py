"""Broadsheet on A3-or-larger landscape: header, all subjects on one sheet width, vertical pagination, complete coverage, unchanged marks,
both PDF renderers, the print page in a real browser, permissions and error messages."""
import io, os, re, sys, tempfile, threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(DATA_DIR=tempfile.mkdtemp(prefix="a3_"), SECRET_KEY="a3", BACKUP_SCHEDULER="0", DB_HEALTH_INTERVAL_HOURS="0",
                  PERF_LOG="off", PDF_AUTO_BACKGROUND_MIN_STUDENTS="0")
os.environ.pop("DATABASE_URL", None)

import logging                                            # noqa: E402
logging.disable(logging.CRITICAL)
import app as A, db, broadsheet_layout as L, html_pdf     # noqa: E402
from pypdf import PdfReader                               # noqa: E402
from werkzeug.security import generate_password_hash      # noqa: E402

PASS, FAIL = 0, []


def check(name, ok, extra=""):
    global PASS
    if ok:
        PASS += 1
    else:
        FAIL.append(name)
        print("FAIL:", name, str(extra)[:300])


c = db.get_db()
q = c.execute
school = q("SELECT id, tenant_id FROM schools ORDER BY id LIMIT 1").fetchone()
sid, tenant = school["id"], school["tenant_id"]
q("UPDATE schools SET activation_status='active', name='GOVERNMENT SECONDARY SCHOOL (SNR.)', school_tagline='Hardwork and Prosperity', "
  "school_address='Gonin Gora, Chikun Kaduna', registered_email='office@school.example' WHERE id=?", (sid,))
q("INSERT OR IGNORE INTO result_display_settings (school_id) VALUES (?)", (sid,)) if q("SELECT 1 FROM sqlite_master WHERE name='result_display_settings'").fetchone() else None
term = q("SELECT t.id FROM terms t JOIN sessions s ON s.id=t.session_id WHERE s.school_id=? AND t.is_active=1", (sid,)).fetchone()[0]
admin = q("INSERT INTO users (school_id,tenant_id,username,password_hash,name,role,is_active) VALUES (?,?,'a3_admin',?,'Admin','admin',1)",
          (sid, tenant, generate_password_hash("Pass1234!"))).lastrowid


def make_class(name, students, subjects):
    klass = q("INSERT INTO classes (school_id,name,category) VALUES (?,?, 'Arts')", (sid, name)).lastrowid
    subs = [q("INSERT INTO subjects (school_id,name) VALUES (?,?)", (sid, f"{name} SUBJECT {i:02d} STUDIES")).lastrowid for i in range(1, subjects + 1)]
    for s in subs:
        q("INSERT INTO class_subjects (class_id,subject_id) VALUES (?,?)", (klass, s))
    ids = []
    for i in range(1, students + 1):
        long = " Abdulrahman Oluwaseun-Chukwuemeka Danladi" if i % 9 == 0 else ""
        st = q("INSERT INTO students (school_id,class_id,first_name,last_name,admission_no,is_active) VALUES (?,?,?,?,?,1)",
               (sid, klass, f"Pupil{long}", f"Z{i:03d}", f"{name[:2]}{i:04d}")).lastrowid
        ids.append(st)
        for n, s in enumerate(subs):
            if not (i == 4 and n == 1):                                        # one genuinely missing score
                q("INSERT INTO scores (student_id,subject_id,term_id,ca1,ca2,exam) VALUES (?,?,?,?,?,?)", (st, s, term, i % 20, (i + n) % 20, (i * 3 + n) % 60))
    q("INSERT INTO result_publication(school_id,tenant_id,class_id,term_id,status,published_at) VALUES (?,?,?,?,'published',CURRENT_TIMESTAMP)", (sid, tenant, klass, term))
    return klass


from PIL import Image                                     # noqa: E402
Image.new("RGB", (200, 200), (11, 42, 111)).save(os.path.join(os.environ["DATA_DIR"], "crest.png"))
q("UPDATE schools SET logo_filename='crest.png' WHERE id=?", (sid,))
narrow = make_class("NARROW", 8, 3)
wide = make_class("WIDE", 10, 17)
tall = make_class("TALL", 120, 3)
both = make_class("BOTH", 95, 17)
empty = q("INSERT INTO classes (school_id,name) VALUES (?, 'EMPTY')", (sid,)).lastrowid
c.commit()
dump = lambda: [tuple(r) for t in ("scores", "students", "subjects", "class_subjects", "result_publication") for r in q(f"SELECT * FROM {t} ORDER BY id" if t != "class_subjects" else f"SELECT * FROM {t} ORDER BY class_id, subject_id")]
before = dump()
c.commit()

cl = A.app.test_client()
with cl.session_transaction() as s:
    s.update(user_id=admin, role="admin", school_id=sid, tenant_id=tenant, name="Admin")


def document(klass):
    from flask import session
    with A.app.test_request_context("/"):
        session.update(school_id=sid, user_id=admin, role="admin", tenant_id=tenant)
        con = db.get_db()
        t = A.resolve_term(con, term)
        subjects, rows = A.build_broadsheet_data(con, klass, term)
        row = con.execute("SELECT * FROM classes WHERE id=?", (klass,)).fetchone()
        _rs, data, layout = A.broadsheet_document(con, row, t, subjects, rows)
        con.close()
    return data, layout, subjects, rows


# (class, smallest number of pages down); every subject is always on one sheet width
expected = {"narrow": (narrow, 1), "wide": (wide, 1), "tall": (tall, 2), "both": (both, 1)}
docs = {}
for label, (klass, down) in expected.items():
    data, layout, subjects, rows = docs[label] = document(klass)
    m = layout["meta"]
    shape = (m["horizontal_pages"], m["vertical_pages"])
    check(f"{label}: one page across", shape[0] == 1 and shape[1] >= down and m["total_pages"] == shape[1], shape)
    check(f"{label}: text stays at 6pt or more", layout["size"] >= 5.9, layout["size"])
    seen = {}
    for page in layout["pages"]:
        for r in page["rows"]:
            for g in page["groups"]:
                key = (r["student"].id, g.key)
                seen[key] = seen.get(key, 0) + 1
    check(f"{label}: every student-subject block exactly once", set(seen.values()) == {1} and len(seen) == len(rows) * (len(subjects) + 1), len(seen))
    check(f"{label}: order unchanged", [s.id for s in data["students"]] == [r["student"]["id"] for r in rows]
          and [g.key for p in layout["pages"] if p["v"] == 1 for g in p["groups"]][:-1] == [s["id"] for s in subjects])
    ok = all(L.MARGIN * 0 + sum(w for _h, w in layout["fixed"]) + sum(g.width for g in p["groups"]) <= m["page_w"] - 2 * L.MARGIN + 0.01
             and layout["header_h"] + layout["title_h"] + layout["sub_h"] + sum(r["height"] for r in p["rows"]) + L.FOOTER_H <= m["page_h"] - 2 * L.MARGIN - 1 + 0.01 for p in layout["pages"])
    check(f"{label}: nothing planned outside the printable area", ok)
    check(f"{label}: deterministic", document(klass)[1]["meta"] == m)
data, layout, subjects, rows = docs["narrow"]
check("a small class stays on A3", layout["meta"]["paper"] == "A3", layout["meta"])
check("17 subjects move to larger paper", docs["wide"][1]["meta"]["paper"] != "A3", docs["wide"][1]["meta"])
check("header from the school's own settings", data["header"]["school"] == "GOVERNMENT SECONDARY SCHOOL (SNR.)" and data["header"]["motto"] == "Hardwork and Prosperity"
      and "Gonin Gora" in data["header"]["contact"] and "office@school.example" in data["header"]["contact"]
      and "1st Term" in data["header"]["line"] and "NARROW (Arts)" in data["header"]["line"], data["header"])
check("marks are the engine's", [dict(s.cells)[subjects[0]["id"]][-1].split(" ")[0] for s in data["students"]] == [str(r["scores"][subjects[0]["id"]]["total"]) for r in rows])
check("a missing score prints as a dash, not a zero", any(dict(s.cells)[subjects[1]["id"]][0] == "-" for s in data["students"]))


def pdf_text(pdf):
    pages = PdfReader(io.BytesIO(pdf)).pages
    sizes = {(round(float(p.mediabox.width) / 72 * 25.4), round(float(p.mediabox.height) / 72 * 25.4)) for p in pages}
    return pages, sizes, [p.extract_text() for p in pages]


def paper_of(label):
    m = docs[label][1]["meta"]
    return {(round(m["page_w"]), round(m["page_h"]))}


def verify_pdf(label, renderer, pdf):
    data, layout, subjects, rows = docs[label]
    pages, sizes, texts = pdf_text(pdf)
    squeeze = lambda s: re.sub(r"\s+", "", s)
    check(f"{label} {renderer}: planned paper size", sizes == paper_of(label), sizes)
    check(f"{label} {renderer}: page count matches the plan", len(pages) == layout["meta"]["total_pages"], (len(pages), layout["meta"]["total_pages"]))
    if len(pages) != layout["meta"]["total_pages"]:
        return
    check(f"{label} {renderer}: school crest on every page", all(p["/Resources"].get("/XObject") or p["/Resources"].get("/Pattern") for p in pages))
    flat = [squeeze(t) for t in texts]
    check(f"{label} {renderer}: header and page number on every page",
          all("GOVERNMENTSECONDARYSCHOOL(SNR.)" in t and "BROADSHEET" in t and f"Page{i + 1}of{len(flat)}" in t and "Adm.No." in t and "S/N" in t for i, t in enumerate(flat)))
    missing = [r["student"].admission for p, t in zip(layout["pages"], flat) for r in p["rows"] if r["student"].admission not in t]
    check(f"{label} {renderer}: each page carries its own students", not missing, missing[:5])
    titles = [g.title for p, t in zip(layout["pages"], flat) for g in p["groups"] if squeeze(g.title_lines[0]) not in t]
    check(f"{label} {renderer}: each page carries its own subjects", not titles, titles[:3])


for label, (klass, _d) in expected.items():
    r = cl.get(f"/broadsheet/{klass}/pdf?term_id={term}")
    check(f"{label}: download works", r.status_code == 200 and r.data[:4] == b"%PDF", r.status_code)
    if r.status_code == 200:
        verify_pdf(label, "browser" if html_pdf.engine_available() else "reportlab", r.data)
os.environ["PDF_CLASS_ENGINE"] = "simple"
for label, (klass, _d) in expected.items():
    verify_pdf(label, "reportlab", cl.get(f"/broadsheet/{klass}/pdf?term_id={term}").data)
os.environ.pop("PDF_CLASS_ENGINE")
os.environ["PDF_CLASS_ENGINE"] = "simple"
open(os.path.join(tempfile.gettempdir(), "bs_rl.pdf"), "wb").write(cl.get(f"/broadsheet/{both}/pdf?term_id={term}").data)
os.environ.pop("PDF_CLASS_ENGINE")

r = cl.get(f"/broadsheet/{empty}/pdf?term_id={term}", follow_redirects=False)
check("an empty class gives a message, not a partial file", r.status_code in (302, 403), r.status_code)
broken = [dict(rows[0]) for rows in [docs["narrow"][3]]]
try:
    bad = [{**x, "scores": {}} for x in docs["narrow"][3]]
    L.prepare(rs={}, class_row={"name": "X"}, term={"name": "T", "session_name": "S"}, subjects=docs["narrow"][2], rows=bad,
              student_name=lambda s: "n", use_ca3=False)
    check("incomplete data is refused", False)
except L.LayoutError:
    check("incomplete data is refused", True)
c.execute("UPDATE result_publication SET status='approved' WHERE class_id=?", (narrow,)); c.commit()
check("unpublished broadsheet is still blocked", cl.get(f"/broadsheet/{narrow}/pdf?term_id={term}").status_code == 403)
c.execute("UPDATE result_publication SET status='published' WHERE class_id=?", (narrow,)); c.commit()
check("no academic record changed", dump() == before)
c.close()

# the print page in a real browser: what Print would put on paper
if html_pdf.engine_available():
    from werkzeug.serving import make_server
    from playwright.sync_api import sync_playwright
    srv = make_server("127.0.0.1", 0, A.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in (390, 1366):
            pg = browser.new_page(viewport={"width": width, "height": 800})
            pg.goto(base + "/login"); pg.fill('input[name="username"]', "a3_admin"); pg.fill('input[name="password"]', "Pass1234!")
            with pg.expect_navigation():
                pg.click('button[type="submit"]')
            pg.goto(f"{base}/broadsheet/{both}/print?term_id={term}")
            pg.wait_for_load_state("load")
            zoom = float(pg.evaluate("getComputedStyle(document.querySelector('.bs-sheet')).zoom"))
            check(f"screen {width}px: the page fits the window", pg.evaluate("document.documentElement.scrollWidth - innerWidth") <= 2, zoom)
        pg.screenshot(path=os.path.join(tempfile.gettempdir(), "bs_screen.png"))
        pg.emulate_media(media="print")
        clipped = pg.evaluate("""[...document.querySelectorAll('.bs-page')].map(p => {const r=p.getBoundingClientRect(), t=p.querySelector('table').getBoundingClientRect();
            const cells=[...p.querySelectorAll('td,th')].filter(c=>c.scrollWidth>c.clientWidth+1 || c.scrollHeight>c.clientHeight+2).length;
            return {right:t.right-r.right, bottom:t.bottom-(r.bottom-22), cells}})""")
        check("print: no table leaves its page", all(x["right"] <= 1 and x["bottom"] <= 0 for x in clipped), clipped[:3])
        check("print: no text is cut off inside a cell", sum(x["cells"] for x in clipped) == 0, clipped)
        _pages, sizes, texts = pdf_text(pg.pdf(prefer_css_page_size=True, print_background=True))
        check("print preview: same pages as the plan", sizes == paper_of("both") and len(texts) == docs["both"][1]["meta"]["total_pages"], (sizes, len(texts)))
        open(os.path.join(tempfile.gettempdir(), "bs_print.pdf"), "wb").write(pg.pdf(prefer_css_page_size=True, print_background=True))
        browser.close()
    srv.shutdown()

print(f"{PASS} checks passed, {len(FAIL)} failed")
sys.stdout.flush()
os._exit(1 if FAIL else 0)
