# V155 - grantable downloads, admission-number editing, score sorting, greetings, online counter, theme consistency

Built on V154. No database migrations and no new tables in school.db / PostgreSQL.

## 1. Result downloads (revised)
School Admin, Principal and Vice Principal always can download/print results, broadsheets and result reports. ANY other staff member,
teachers included, can only while the School Admin ticks "Download / print results" on /admin/result-permissions (stored as the existing
`result.download` grant). Revoking blocks on the next request. Backend guard unchanged in shape (13 routes, 403 + X-Download-Policy header).

## 2. Admission numbers in My Class Register
New per-teacher grant `student.edit_admission_no` (same permissions screen, tickable only for assigned Class Teachers). School Admin and
Sub-Admin may always edit. A Class Teacher may edit ONLY their own class's students; without the grant the field is read-only and a forged
change is refused and audited (`student_admission_no_edit_denied`). Changes are audited (`student_admission_no_changed`: old -> new, actor, class)
and the login alias (register_no) follows when it mirrored the old number. Uniqueness: per class, case-insensitive (DB index + trigger already
enforced this since V104); other classes may reuse a number. Duplicate message now says "in this class".

## 3. Score Entry sorting
"Sort students": Admission No. (default) / Name A-Z / Name Z-A, in the React grid and the classic fallback form. Display-only: rows are keyed by
student id, so a score can never move to another student. Not stored in the browser (the app keeps no browser storage besides the theme).

## 4. Greeting
"Welcome, <first name>! Good Morning|Afternoon|Evening|Night" - Morning 05-11, Afternoon 12-16, Evening 17-20, Night 21-04, device-local time.

## 5. Online counter
Small circular live counter in the topbar, Super Admin and School Admin (role `admin`) only; click lists who is online (staff names; students
and parents counted). Sub-Admins, teachers, students and parents see nothing and the API answers 403.

## 6. Theme consistency
New `static/css/theme-v155.css` (loaded last). Fixes found by `tools/theme_audit.py` (every page per role, both themes, plus sample components):
connection chip, footer, pagination, preformatted text, inline-styled panels, status badges, grey placeholders, link/KPI/badge colours,
row headers, header labels. Default brand-blue fallback in theme.css darkened to #1d63dc (white-on-blue 5.4:1); saved school colours unchanged.
Super Admin theme is now saved on the server; the server choice is mirrored to the device (sign-in page matches) and a choice made on the
sign-in page is adopted into the account at first sign-in. Standalone billing-audit page follows the theme.

## 7. Offline page
Footer fixed (it sat beside the card with low contrast). A signed-in person asking for a page never saved on the device now goes to the saved
dashboard with a one-time notice (`/__sw/offline-miss`); the "You're offline" page remains only when nothing is saved.

## Tests
New: tests/v155_permissions_admission_http.py (53 checks), tests/v155_browser_scenarios.py (45 checks; builds a test-only React bundle when the CDN
is unreachable). Updated for the new contract: v154 suites, v61, v62, v107, v116. All other existing scripts match their V153 results.
