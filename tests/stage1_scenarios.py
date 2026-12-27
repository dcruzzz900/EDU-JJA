"""Stage 1: result pages link to images, static files are versioned, signed-in responses are private."""
import gzip, os, random, re, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DATA = tempfile.mkdtemp(prefix="stage1_")
os.environ.update(DATA_DIR=DATA, SECRET_KEY="stage1", BACKUP_SCHEDULER="0", DB_HEALTH_INTERVAL_HOURS="0", PERF_LOG="off")
os.environ.pop("DATABASE_URL", None)

from PIL import Image                                   # noqa: E402
import app as A, db, screen_media                       # noqa: E402

PASS, FAIL = 0, []


def check(name, ok, extra=""):
    global PASS
    if ok:
        PASS += 1
    else:
        FAIL.append(name)
        print("FAIL:", name, extra)


Image.frombytes("RGB", (380, 380), random.Random(1).randbytes(380 * 380 * 3)).save(os.path.join(DATA, "logo.png"))
c = db.get_db()
u = c.execute("SELECT id, school_id FROM users WHERE role='admin' LIMIT 1").fetchone()
school = u["school_id"]
c.execute("UPDATE schools SET logo_filename='logo.png', activation_status='active' WHERE id=?", (school,))
tenant = c.execute("SELECT tenant_id FROM schools WHERE id=?", (school,)).fetchone()[0]
student = c.execute("SELECT id FROM students WHERE school_id=? AND class_id IS NOT NULL LIMIT 1", (school,)).fetchone()[0]
c.commit()
c.close()


def client(**extra):
    cl = A.app.test_client()
    with cl.session_transaction() as s:
        s.update({"user_id": u["id"], "role": "admin", "school_id": school, "tenant_id": tenant, "name": "a", **extra})
    return cl


admin = client()
r = admin.get(f"/result/{student}")
html = r.get_data(as_text=True)
links = re.findall(r'src="(/screen-media/[^"]+)"', html)
check("result page is small", r.status_code == 200 and len(r.data) < 100_000, len(r.data))
check("no embedded image on screen", "data:image" not in html and links, links)
img = admin.get(links[0]) if links else None
with open(os.path.join(DATA, "logo.png"), "rb") as fh:
    original = fh.read()
check("the linked image is the school logo, byte for byte", img is not None and img.data == original)
check("image is private and cacheable", img is not None and img.headers["Cache-Control"].startswith("private") and "immutable" in img.headers["Cache-Control"])
check("anonymous cannot fetch it", A.app.test_client().get(links[0]).status_code == 404)
other = client(school_id=school + 1)
check("a session for another school cannot fetch it", other.get(links[0]).status_code in (302, 401, 403, 404))
check("path tricks are refused", admin.get("/screen-media/..%2f..%2fschool.db").status_code == 404)
offline = admin.get(f"/result/{student}", headers={"X-SH-Prepare": "1"}).get_data(as_text=True)
check("the offline download keeps images embedded", "data:image" in offline and "/screen-media/" not in offline)
with A.app.test_request_context("/"):
    from flask import session
    session["school_id"] = school
    conn = db.get_db()
    check("print/PDF settings are still self-contained", A.result_sheet_settings(conn, school)["logo"].startswith("data:image"))
    conn.close()

# cache rules
for path in (f"/result/{student}", "/dashboard", "/scores/overview"):
    h = admin.get(path).headers
    check(f"{path} is private", h.get("Cache-Control") == "private, no-cache" and "Cookie" in h.get("Vary", ""), h.get("Cache-Control"))
static = sorted(set(re.findall(r'(?:src|href)="(/static/[^"]+\.(?:css|js))[^"]*"', html)))
assets = sorted(set(re.findall(r'(?:src|href)="(/static/[^"]+)"', html)))
css = [a for a in assets if ".css?v=" in a]
check("page assets carry a content version", css and all(a.count("?") <= 1 for a in assets), assets[:5])
h = admin.get(css[0]).headers
check("versioned file is kept for a year", h["Cache-Control"] == "public, max-age=31536000, immutable", h["Cache-Control"])
check("a wrong version is revalidated", "immutable" not in admin.get(css[0].split("?")[0] + "?v=old").headers["Cache-Control"])
check("an unversioned file is revalidated", "immutable" not in admin.get(css[0].split("?")[0]).headers["Cache-Control"])
check("health and service worker stay uncached", admin.get("/api/health").headers["Cache-Control"] == "no-store"
      and admin.get("/service-worker.js").headers["Cache-Control"] == "no-store")

listed = admin.get("/api/sync/static-manifest").get_json()["files"]
check("the offline download list uses the same versioned addresses as the pages", listed and all("?v=" in f for f in listed)
      and set(a for a in assets if "?v=" in a) <= set(listed), listed[:3])

# hourly offline refresh: an unchanged page is not sent again
prep = {"X-SH-Prepare": "1"}
full = admin.get("/admin/students", headers=prep)          # the dashboard shows the time, so it is always sent
mark = A.page_mark(full.get_data())
same = admin.get("/admin/students", headers={**prep, "X-SH-Have": mark})
check("unchanged page: empty reply with a fresh clock", same.status_code == 204 and not same.data and same.headers.get("X-SH-Same") == "1"
      and same.headers.get("X-SH-Now", "").isdigit() and same.headers.get("X-SH-User"), (same.status_code, len(same.data)))
check("a changed or unknown copy gets the whole page", admin.get("/admin/students", headers={**prep, "X-SH-Have": "0" * 32}).status_code == 200)
check("normal visits are never answered that way", admin.get("/admin/students", headers={"X-SH-Have": mark}).status_code == 200)
check("another page's mark does not match", admin.get("/scores/overview", headers={**prep, "X-SH-Have": mark}).status_code == 200)

zipped = admin.get(f"/result/{student}", headers={"Accept-Encoding": "gzip"})
print(f"result page: {len(r.data)} bytes, {len(zipped.data)} compressed")
print(f"{PASS} checks passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
