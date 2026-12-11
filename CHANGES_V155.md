# V155 — central access policy, personalised menus, 403 enforcement, results navigation, themes, score sorting

## Deploy safely (do this first)
1. **Back up**: Admin → Backups (or `python backup_db.py`) and download a copy of the database + `file_storage`. Nothing below changes the schema, but back up anyway.
2. Deploy to a **staging** copy first; run `python tests/v155_access_security.py`, `python tests/v155_requirements.py`, `python tests/v155_browser.py`.
3. Deploy to live. **No migration, no data change.** Existing accounts, classes, subjects, grants and results are untouched.
4. Roll back = redeploy the V154 zip (the database is compatible both ways).

## 1-5. One central access policy (`access.py`) — menus, pages, APIs and downloads all agree
* `compute_caps()` decides what a staff member may use from the **live database**: classes they are Class Teacher of, subjects assigned to them,
  workflow permissions the School Admin granted, and senior-oversight / Registrar duties. A role label alone never opens a feature.
* **Menus** (desktop sidebar, tablet, phone bottom tabs, dashboard Quick Access tiles, dashboard links) only show what the person can open.
  A group with nothing in it (Academics / Attendance / Teaching) is not drawn.
  * No assignments → none of: My Classes, attendance, results, result approval, timetable, materials, parent messages, reports.
  * Subject-only teacher → My Classes (their subjects), score entry, timetable, materials, messages, reports. Not results / attendance / register.
  * Class Teacher → also register, attendance, results, result submission. Exam Officer / senior roles → results, score overview, reports.
  * Registrar → student records. Result-workflow permission only → just Result approval.
* **Backend**: a `before_request` gate returns **403** (HTML page, or JSON for `/api/*`) for every gated URL — GET, POST, API, PDF/print, workflow —
  when the person lacks the capability. Class/subject/tenant checks inside each route still apply on top (strict tenant isolation).
  School Admin / Sub-Admin behave as before. Anything not a teacher feature keeps its existing guard.
* **Change access without new accounts**: assign/unassign Class Teacher or subjects (Admin → Classes / Assign Subjects) and tick/untick permissions
  (Admin → Workflow permissions). The person's menus and access change on their very next page view. New read-only page
  **Admin → Staff access** shows what every staff member can open and why.
* **Audit**: permission changes (`result_permissions_changed`), role changes, form-teacher assignment, and now subject assignment
  (`class_subject_assigned`) and removal (`class_subject_removed`). Every refusal is a `security_events` row (`access_denied`, no secrets stored).

## 6. School Admin dashboard
"Online Now" card removed; the circular live online counter in the header (opens the list) stays.
Teacher dashboard: the Term / Class filter card is removed (admin analytics filters are unchanged).

## 7. Result sheets and copyright
The copyright line is removed from result sheets (screen, print, PDF templates). The page footer carries it **once**; it no longer prints under
result pages, the admin dashboard's second copy is gone, and a tiny guard removes any duplicate footer node.

## 8. Result navigation
Previous / Next buttons ("Student 3 of 40") and swipe left/right (touch) on a student's result, walking the class in the same order as the class
results list (surname, first name, id). Ignored while typing or inside side-scrolling areas. Printing, PDF and download are untouched and still follow the
download permissions.

## 9. Theme colours
`static/css/v155-theme.css` (loaded last): table headers, borders, row stripes/hover, card borders, inputs and page background take the school's
theme colour as a small tint of the mode's own surface, in light and dark. Text stays the mode's text colour, so contrast holds for any brand colour
(tested with yellow, navy and red: header text ≥ 4.5:1). The dark audit reports 0 low-contrast pages (admin 110, teacher 105, platform 35, portals).
Connection chip contrast fixed. Super Admin's theme now saves to the account.

## 10. Score entry sorting
Sort by **First name A–Z / Z–A** or **Surname A–Z / Z–A** (or register order). Instant in the grid, keeps unsaved scores; `?sort=fn_az|fn_za|sn_az|sn_za`
also works without JavaScript. Only the displayed order changes — no student record or score is touched.

## Carried from earlier V155 work
Admission/Register No. permission for Class Teachers (unique within a class, reusable across classes), greeting "Welcome, James! Good Morning…",
Super Admin / School Admin online counter, offline page replaced by dashboard redirect.

## Tests added / updated
`tests/v155_access_security.py` (287 checks: 8 staff profiles × 12 features by menu AND direct URL, APIs, downloads, live grant/revoke/assign,
tenant isolation both ways, audit + security events, result navigation, copyright, dashboard cards),
`tests/v155_requirements.py`, `tests/v155_browser.py` (phone/tablet/desktop menus, swipe, themes with extreme brand colours, live counter, sorting).
Old assertions about the previous footer / greeting / redirect-instead-of-403 were updated.
Pre-existing failures on the V154 zip (unchanged): test_v149_*, v105, v107 (registrar enrolment), v112_enhancements, v112_browser, v113, v151, v61, v64, v71, v95, v96.
