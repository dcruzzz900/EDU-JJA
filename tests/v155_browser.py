"""V155 real-browser checks (Playwright + Chromium): online bubble, greeting bands, Score Entry sorting in the React grid, dark theme on fixed pages.
Run: python tests/v155_browser.py   (skips with exit 0 if Playwright/Chromium is unavailable)"""
import os, sys, tempfile, threading, logging, re
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="v155b_"); os.environ["ONLINE_TIMEOUT_SECONDS"] = "60"
sys.path.insert(0, ROOT); os.chdir(ROOT)
try:
    from playwright.sync_api import sync_playwright
except Exception:
    print("SKIP playwright not installed"); sys.exit(0)
import app as A
from db import get_db
def A_db(sql, *a):
    cn = get_db(); r = cn.execute(sql, a).fetchall(); cn.close(); return r
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server
logging.disable(logging.CRITICAL)
bad = []
def check(n, c, extra=""):
    print(("ok   " if c else "FAIL ") + n + ("" if c else " " + str(extra)))
    if not c: bad.append(n)
PW = generate_password_hash("Pass1234"); c = get_db()
SID = c.execute("SELECT id FROM schools ORDER BY id LIMIT 1").fetchone()["id"]; TEN = c.execute("SELECT tenant_id FROM schools WHERE id=?", (SID,)).fetchone()["tenant_id"]
c.execute("INSERT INTO platform_admins(name,username,password_hash) VALUES('Augustine Root','root',?)", (PW,))
c.execute("UPDATE users SET password_hash=?, name='Mrs Grace Okoye' WHERE role='admin' AND school_id=?", (PW, SID))
ADMIN = c.execute("SELECT username FROM users WHERE role='admin' AND school_id=?", (SID,)).fetchone()["username"]
def tchr(name, uname):
    u = c.execute("INSERT INTO users(school_id,tenant_id,name,username,password_hash,role,position,rbac_role,is_active) VALUES(?,?,?,?,?,'teacher','subject_teacher','Subject Teacher',1)", (SID, TEN, name, uname, PW)).lastrowid
    ra = c.execute("INSERT INTO role_assignments(user_id,school_id,tenant_id,school_level,role,status,requested_by,approved_by,approved_at) VALUES (?,?,?,'All','Subject Teacher','active',1,1,CURRENT_TIMESTAMP)", (u, SID, TEN)).lastrowid
    for p in A.ROLE_CATALOG.get("Subject Teacher", []): c.execute("INSERT INTO role_assignment_permissions(assignment_id,permission,granted) VALUES (?,?,1)", (ra, p))
    return u
tt = tchr("James Teacher", "tj"); tchr("Zed Zero", "tz0"); tchr("Kemi Newcomer", "tk"); tchr("Lara Newcomer", "tl")
cls = c.execute("INSERT INTO classes(school_id,tenant_id,name,level,arm,form_teacher_id) VALUES(?,?,?,?,?,?)", (SID, TEN, "SS1 Science 1", "SS1", "Science 1", tt)).lastrowid
for i, (f, l) in enumerate([("Mira", "Mmadu"), ("Zed", "Zubair"), ("Yusuf", "Adams"), ("Chi", "Chukwu")], 1):
    c.execute("INSERT INTO students(admission_no,first_name,last_name,gender,class_id,school_id,tenant_id,is_active,date_of_birth) VALUES(?,?,?,'F',?,?,?,1,'2010-05-05')", (f"0{i}", f, l, cls, SID, TEN))
sub = c.execute("INSERT INTO subjects(school_id,tenant_id,name) VALUES(?,?,?)", (SID, TEN, "Maths")).lastrowid
c.execute("INSERT INTO class_subjects(class_id,subject_id,teacher_id) VALUES(?,?,?)", (cls, sub, tt))
if not c.execute("SELECT 1 FROM terms t JOIN sessions s ON s.id=t.session_id WHERE t.is_active=1 AND s.school_id=?", (SID,)).fetchone():
    ses = c.execute("SELECT id FROM sessions WHERE school_id=? LIMIT 1", (SID,)).fetchone(); ses = ses["id"] if ses else c.execute("INSERT INTO sessions(name,school_id,is_active) VALUES('2026/2027',?,1)", (SID,)).lastrowid
    c.execute("INSERT INTO terms(name,session_id,is_active) VALUES('First Term',?,1)", (ses,))
c.commit(); c.close()
srv = make_server("127.0.0.1", 5068, A.app, threaded=True); threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:5068"
def signin(pg, user):
    try: A._rate_limit_store.clear()
    except Exception: pass
    pg.goto(BASE + "/login"); pg.fill("input[name=username]", user); pg.fill("input[name=password]", "Pass1234"); pg.click("button[type=submit]"); pg.wait_for_url(lambda u: "/login" not in u, timeout=15000); pg.wait_for_load_state()

SHIM = os.environ.get("REACT_SHIM_DIR", "/home/claude/reactshim")
def offline_cdn(ctx):
    """No internet in CI/sandbox: serve React from a local bundle when one is available, and fail other CDN calls instantly (like a blocked host)."""
    def h(route):
        u = route.request.url
        if "react-dom" in u and os.path.exists(SHIM + "/empty.js"): return route.fulfill(path=SHIM + "/empty.js", content_type="application/javascript")
        if "/react@" in u and os.path.exists(SHIM + "/react-both.js"): return route.fulfill(path=SHIM + "/react-both.js", content_type="application/javascript")
        return route.abort()
    ctx.route(re.compile(r"https://(cdn\.jsdelivr\.net|fonts\.googleapis\.com|fonts\.gstatic\.com|cdnjs\.cloudflare\.com|unpkg\.com)/.*"), h)

def rgb(pg, css):
    """Any computed CSS colour (rgb(), color(srgb ...), color-mix results) -> [r, g, b] 0-255, via a canvas."""
    return pg.evaluate("c=>{const x=document.createElement('canvas').getContext('2d');x.fillStyle='#000';x.fillStyle=c;x.fillRect(0,0,1,1);return [...x.getImageData(0,0,1,1).data].slice(0,3)}", css)

def toggle_theme(pg):
    """The light/dark switch lives in the floating 'Display settings' panel: open it, press the switch."""
    pg.locator(".sh-fab-btn").click(); pg.wait_for_timeout(250); pg.locator("[data-theme-toggle]").first.click(); pg.wait_for_timeout(900)

with sync_playwright() as p:
    b = p.chromium.launch()
    _nc = b.new_context
    def _new_context(*a, **k):
        cx = _nc(*a, **k); offline_cdn(cx); return cx
    b.new_context = _new_context
    # ---------------- greeting bands in the person's own device time
    for label, iso, want in (("morning", "2026-12-08T09:15:00+01:00", "Welcome, James! Good Morning"), ("afternoon", "2026-12-08T14:30:00+01:00", "Welcome, James! Good Afternoon"),
                             ("evening", "2026-12-08T18:45:00+01:00", "Welcome, James! Good Evening"), ("night", "2026-12-08T22:10:00+01:00", "Welcome, James! Good Night"),
                             ("small hours", "2026-12-08T03:00:00+01:00", "Welcome, James! Good Night")):
        ctx = b.new_context(viewport={"width": 1200, "height": 800}, timezone_id="Africa/Lagos"); pg = ctx.new_page(); signin(pg, "tj")
        pg.clock.install(time=iso); pg.goto(BASE + "/dashboard"); pg.wait_for_timeout(500)
        txt = " ".join(pg.locator("h1:has([data-greeting])").first.inner_text().split())
        check(f"greeting {label}: '{want}'", txt == want, txt); ctx.close()
    # ---------------- online bubble: School Admin
    for name, (w, h) in {"desktop": (1366, 800), "phone": (390, 800)}.items():
        ctx = b.new_context(viewport={"width": w, "height": h}); pg = ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
        signin(pg, ADMIN); pg.goto(BASE + "/dashboard"); pg.wait_for_load_state(); pg.wait_for_timeout(400)
        bub = pg.locator("#onlineBubbleBtn"); panel = pg.locator("#onlinePanel")
        check(f"[{name}] bubble visible for School Admin", bub.is_visible())
        box = bub.bounding_box(); check(f"[{name}] bubble is a small circle", box and 28 <= box["width"] <= 40 and abs(box["width"] - box["height"]) < 1, box)
        check(f"[{name}] list starts closed", not panel.is_visible())
        bub.click(); pg.wait_for_timeout(400); check(f"[{name}] click opens the list", panel.is_visible() and bub.get_attribute("aria-expanded") == "true")
        pb = panel.bounding_box(); check(f"[{name}] list fits inside the screen", pb and pb["x"] >= 0 and pb["x"] + pb["width"] <= w + 1 and pb["y"] >= 0 and pb["y"] + pb["height"] <= h + 1, pb)
        check(f"[{name}] list shows the signed-in admin", "Grace" in panel.inner_text(), panel.inner_text()[:80])
        pg2 = b.new_context().new_page(); signin(pg2, "tk" if name == "desktop" else "tl")                    # a teacher signs in elsewhere
        pg.wait_for_timeout(16500); n_after = int(pg.locator("[data-ob-count]").inner_text()); n_list = pg.locator("[data-ob-list] li:not(.op-empty)").count()
        check(f"[{name}] counter matches the list and refreshed live (no reload)", n_after == n_list and n_after >= 2, (n_after, n_list))
        check(f"[{name}] new person appears in the open list", "Newcomer" in panel.inner_text())
        pg.keyboard.press("Escape"); pg.wait_for_timeout(200); check(f"[{name}] Escape closes the list", not panel.is_visible())
        bub.click(); pg.mouse.click(5, h - 5); pg.wait_for_timeout(200); check(f"[{name}] tap outside closes the list", not panel.is_visible())
        check(f"[{name}] no horizontal scroll", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
        check(f"[{name}] no JavaScript errors", not errs, errs[:2]); ctx.close(); pg2.context.close()
    # ---------------- teacher never gets it; Super Admin does
    ctx = b.new_context(); pg = ctx.new_page(); signin(pg, "tj"); pg.goto(BASE + "/dashboard"); check("teacher has no bubble in the page", pg.locator(".online-bubble").count() == 0); ctx.close()
    ctx = b.new_context(viewport={"width": 1366, "height": 800}); pg = ctx.new_page(); signin(pg, "root"); pg.goto(BASE + "/platform/dashboard"); pg.wait_for_timeout(400)
    check("Super Admin sees the bubble", pg.locator("#onlineBubbleBtn").is_visible()); pg.locator("#onlineBubbleBtn").click(); pg.wait_for_timeout(300)
    check("Super Admin list opens and names schools", pg.locator("#onlinePanel").is_visible() and "School" in pg.locator("#onlinePanel").inner_text() or "Platform" in pg.locator("#onlinePanel").inner_text()); ctx.close()
    # ---------------- Score Entry sorting in the React grid
    ctx = b.new_context(viewport={"width": 1200, "height": 900}); pg = ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
    signin(pg, "tj"); pg.goto(f"{BASE}/scores/{cls}/{sub}"); pg.wait_for_selector("#seSort", timeout=15000)
    def names(): return pg.eval_on_selector_all("#scoreEntryRoot tbody tr, .se-root tbody tr, table tbody tr", "rs=>rs.map(r=>r.innerText.replace(/\\s+/g,' ').trim()).filter(Boolean)")
    def first_names(): return [re.sub(r"^\d+\s*", "", n).split(" ")[0] for n in names()][:4]
    d0 = first_names(); res = {}
    for mode in ("sn_az", "sn_za", "fn_az", "fn_za"):
        pg.select_option("#seSort", mode); pg.wait_for_timeout(200); res[mode] = first_names()
    check("grid default = register order", d0 == ["Mmadu", "Zubair", "Adams", "Chukwu"], d0)
    check("grid Surname A-Z", res["sn_az"] == ["Adams", "Chukwu", "Mmadu", "Zubair"], res["sn_az"]); check("grid Surname Z-A", res["sn_za"] == ["Zubair", "Mmadu", "Chukwu", "Adams"], res["sn_za"])
    check("grid First name A-Z (Chi, Mira, Yusuf, Zed)", res["fn_az"] == ["Chukwu", "Mmadu", "Adams", "Zubair"], res["fn_az"]); check("grid First name Z-A", res["fn_za"] == ["Zubair", "Adams", "Mmadu", "Chukwu"], res["fn_za"])
    pg.select_option("#seSort", "default"); pg.wait_for_timeout(200)
    inp = pg.locator("input[inputmode], input[type=number]").first; inp.fill("12"); pg.select_option("#seSort", "fn_za"); pg.wait_for_timeout(200)
    check("sorting keeps unsaved typed scores", pg.locator("input[value='12']").count() >= 1)
    pg.goto(f"{BASE}/scores/{cls}/{sub}?sort=sn_za"); pg.wait_for_selector("#seSort"); check("?sort=sn_za opens already sorted and selected", pg.locator("#seSort").input_value() == "sn_za" and first_names()[0] == "Zubair", first_names())
    check("no JavaScript errors on Score Entry", not errs, errs[:2]); ctx.close()
    # ---------------- dark theme persists across pages and fixed pages are dark
    ctx = b.new_context(viewport={"width": 1200, "height": 900}); pg = ctx.new_page(); signin(pg, ADMIN); pg.goto(BASE + "/dashboard")
    toggle_theme(pg)
    if pg.evaluate("document.documentElement.getAttribute('data-bs-theme')") != "dark": toggle_theme(pg)
    for page in ("/dashboard", "/admin/students", "/admin/classes", "/admin/result-permissions", "/admin/result-settings", "/admin/school", "/notifications"):
        pg.goto(BASE + page); pg.wait_for_load_state(); pg.wait_for_timeout(150)
        bg = pg.evaluate("getComputedStyle(document.body).backgroundColor"); m = rgb(pg, bg)
        check(f"dark theme on {page}", pg.evaluate("document.documentElement.getAttribute('data-bs-theme')") == "dark" and sum(m) < 250, bg)
    pg.goto(BASE + "/admin/result-settings"); pg.wait_for_timeout(300)
    light = sum(1 for c in pg.eval_on_selector_all(".sty-card", "es=>es.map(e=>getComputedStyle(e).backgroundColor)") if sum(rgb(pg, c)) > 600)
    check("result style cards follow dark theme", light == 0, light)
    pg.reload(); pg.wait_for_timeout(200); check("theme survives a reload (saved to the account)", pg.evaluate("document.documentElement.getAttribute('data-bs-theme')") == "dark")
    ctx2 = b.new_context(); pg3 = ctx2.new_page(); signin(pg3, ADMIN); pg3.goto(BASE + "/dashboard")
    check("a different device/browser gets the same saved theme", pg3.evaluate("document.documentElement.getAttribute('data-bs-theme')") == "dark"); ctx2.close(); ctx.close()
    # Super Admin theme follows them too
    ctx = b.new_context(); pg = ctx.new_page(); signin(pg, "root"); pg.goto(BASE + "/platform/dashboard"); toggle_theme(pg)
    t1 = pg.evaluate("document.documentElement.getAttribute('data-bs-theme')"); ctx2 = b.new_context(); pg2 = ctx2.new_page(); signin(pg2, "root"); pg2.goto(BASE + "/platform/schools")
    check("Super Admin theme is remembered on another device", pg2.evaluate("document.documentElement.getAttribute('data-bs-theme')") == t1, t1); ctx.close(); ctx2.close()

    # ---------------- result Previous / Next + swipe (touch device)
    ctx = b.new_context(viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True); pg = ctx.new_page(); signin(pg, ADMIN)
    ids = [r["id"] for r in A_db("SELECT id FROM students WHERE class_id=? ORDER BY last_name, first_name, id", cls)]
    pg.goto(f"{BASE}/result/{ids[1]}"); pg.wait_for_selector("[data-result-nav]")
    check("Previous/Next buttons visible on a phone", pg.locator("[data-result-nav] a[rel=next]").is_visible() and pg.locator("[data-result-nav] a[rel=prev]").is_visible())
    def swipe(dx):
        pg.evaluate("""dx=>{const t=(x,y)=>new Touch({identifier:1,target:document.body,clientX:x,clientY:y});const x0=200;
          document.dispatchEvent(new TouchEvent('touchstart',{touches:[t(x0,300)],changedTouches:[t(x0,300)],bubbles:true}));
          document.dispatchEvent(new TouchEvent('touchend',{touches:[],changedTouches:[t(x0+dx,306)],bubbles:true}));}""", dx)
    swipe(-140); pg.wait_for_url(re.compile(rf"/result/{ids[2]}\b"), timeout=8000); check("swipe left opens the NEXT student in class order", f"/result/{ids[2]}" in pg.url, pg.url)
    swipe(140); pg.wait_for_url(re.compile(rf"/result/{ids[1]}\b"), timeout=8000); check("swipe right goes back to the PREVIOUS student", f"/result/{ids[1]}" in pg.url, pg.url)
    swipe(-30); pg.wait_for_timeout(500); check("a small drag does nothing", f"/result/{ids[1]}" in pg.url)
    pg.goto(f"{BASE}/result/{ids[0]}"); pg.wait_for_selector("[data-result-nav]"); swipe(140); pg.wait_for_timeout(600); check("swipe right on the FIRST student stays put", f"/result/{ids[0]}" in pg.url)
    check("no horizontal page scroll on the result page (phone)", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
    ctx.close()
    # ---------------- theme colours reach table headers / backgrounds / borders with readable contrast, light AND dark, extreme brand colours
    def lum(c3):
        r, g, bl = [x / 255 for x in c3]; f = lambda v: v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
        return .2126 * f(r) + .7152 * f(g) + .0722 * f(bl)
    cc = get_db(); _o = cc.execute("SELECT dashboard_primary_color p, dashboard_secondary_color s FROM schools WHERE id=?", (SID,)).fetchone()
    for brand in ("#ffe600", "#00008b", "#e11d48"):
        cc.execute("UPDATE schools SET dashboard_primary_color=?, dashboard_secondary_color=? WHERE id=?", (brand, brand, SID)); cc.commit()
        for mode in ("light", "dark"):
            ctx = b.new_context(viewport={"width": 1200, "height": 800}); ctx.add_init_script(f"try{{localStorage.setItem('sh-theme','{mode}')}}catch(e){{}}"); pg = ctx.new_page(); signin(pg, ADMIN)
            pg.goto(BASE + "/admin/students"); pg.wait_for_timeout(250)
            th = pg.evaluate("(()=>{const e=document.querySelector('table thead th');if(!e)return null;const c=getComputedStyle(e);return [c.color,c.backgroundColor,c.borderBottomColor]})()")
            bgb = pg.evaluate("getComputedStyle(document.body).backgroundColor")
            if th:
                L1, L2 = lum(rgb(pg, th[0])), lum(rgb(pg, th[1])); cr = (max(L1, L2) + .05) / (min(L1, L2) + .05)
                check(f"brand {brand} / {mode}: table header text readable (contrast {cr:.1f})", cr >= 4.5, th)
                check(f"brand {brand} / {mode}: header tinted differently from page background", th[1] != bgb, (th[1], bgb))
            else:
                check(f"brand {brand} / {mode}: a table exists on /admin/students", False)
            cb = pg.evaluate("(()=>{const e=document.querySelector('.card');return e?getComputedStyle(e).borderTopColor:null})()")
            check(f"brand {brand} / {mode}: dark/light mode text still readable on page background", (lambda a, c2: (max(a, c2) + .05) / (min(a, c2) + .05) >= 7)(lum(rgb(pg, pg.evaluate("getComputedStyle(document.body).color"))), lum(rgb(pg, bgb))))
            ctx.close()
    cc.execute("UPDATE schools SET dashboard_primary_color=?, dashboard_secondary_color=? WHERE id=?", (_o["p"], _o["s"], SID)); cc.commit(); cc.close()
    # ---------------- menus at phone / tablet / desktop for a teacher with NO assignments and for the class teacher
    for label, (w, h) in {"phone": (390, 800), "tablet": (820, 1100), "desktop": (1366, 800)}.items():
        ctx = b.new_context(viewport={"width": w, "height": h}); pg = ctx.new_page(); signin(pg, "tz0"); pg.goto(BASE + "/dashboard"); pg.wait_for_timeout(300)
        html = pg.content()
        gone = ('href="/my-class"', 'href="/classes"', 'href="/results/workflow"', 'href="/my-class/attendance"', 'href="/timetable"', 'href="/materials"', 'href="/reports"', 'href="/teacher/parent-messages"')
        check(f"[{label}] teacher with no assignments: every class-dependent link is absent (menu, tabs, tiles)", not [g for g in gone if g in html], [g for g in gone if g in html])
        check(f"[{label}] empty menu groups are not drawn", all(f'<div class="nav-group">{g}</div>' not in html for g in ("Academics", "Attendance", "Teaching")))
        check(f"[{label}] direct URL shows the friendly 403 page", pg.goto(BASE + "/results/workflow").status == 403 and "isn't available to your account" in pg.content())
        pg.goto(BASE + "/dashboard"); check(f"[{label}] dashboard still usable after a denied page", pg.locator("h1:has([data-greeting])").count() == 1)
        check(f"[{label}] no horizontal scroll", pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")); ctx.close()
    ctx = b.new_context(viewport={"width": 390, "height": 800}); pg = ctx.new_page(); signin(pg, "tj"); pg.goto(BASE + "/dashboard"); pg.wait_for_timeout(300)
    check("class teacher (phone): quick tiles have no Term/Class filter card", pg.locator("#dashFilters").count() == 0)
    check("class teacher (phone): sees Quick Access", pg.locator("#quick-access").count() == 1); ctx.close()
    b.close()
print("\nFAILED: %s" % bad if bad else "\nALL V155 BROWSER CHECKS PASSED"); sys.exit(1 if bad else 0)
