# V156 - connectivity and low-bandwidth reliability

## Root causes
1. Page navigation gave up after 4 s: a slow page was treated as offline (dashboard/login shown) and a never-saved page could not load on 2G.
2. Online/offline was a single yes/no; a slow health check meant "Offline". No database signal.
3. No gzip on any response.
4. Every /static file was re-downloaded in the background on every page view.
5. Google Fonts stylesheet blocked first paint.
6. Sync sent the whole queue at once and had no write timeout.

## Changes
app.py (/api/health, gzip), service-worker.js, offline-core.js, offline-ui.js, offline.css, base.html, JS tests (+connectivity_states_test.js).
No database or dependency changes.

## Not done / limits
- No real 2G/3G/packet-loss or device testing; run Chrome DevTools throttling and an Android phone on staging.
- Internet reachability is inferred from the device and our server only.
- First visit to a never-saved page is still limited by the link.
- On a very weak link a saved copy (marked) may show while the fresh one downloads; reload to see it.
- No new pagination, image/payload reduction or query optimisation.

## V157 - page weight
- App icons and dashboard banner recompressed (about 480 KB to 115 KB). Parent list photos lazy-load.
- Not done: student list pagination (needs server-side search; would change offline search of the full list).

## V158
Silent refresh of saved pages; no storage prompt; in-app confirm/alert boxes; teacher filter card removed; teacher menu follows assignments; admin Online card replaced by header counters; result-sheet copyright removed; Previous/Next and swipe on results; themed table headers; surname/first-name sorting.
Not done: 403 responses (refusals still redirect), full route-by-route permission audit, new permission screens, new audit logging. 4 checks in tests/v155_permissions_admission_http.py fail (same on V157).

## V159
- Waiting changes that stopped after repeated server/network errors are retried automatically (every 15 min while the app is open); pending changes are also sent when the app is put away.
- Security: any teacher could open Signup Codes and see every code, including staff codes. Now limited to the Class Teacher's own student codes; revoke limited the same way.
- Role, result, class and attendance refusals return HTTP 403.
- tests/v159_access_control.py added. tests/v155_permissions_admission_http.py uses an outdated permission name and rules; v155_requirements.py is current.

## V160
- Fixed: saving Billing email notification preference crashed (HTTP 500).
- tests/v160_tenant_audit.py added (form submissions and cross-school checks with a small fixture).

## V161 (replaces the V154 "teachers can never download" rule)
- The School Admin may allow an ordinary teacher to download/print results. The teacher gets only classes they may already view. Unticking blocks at once.
- CSV reports on the Reports page remain Admin / Sub-Admin only.
- tests/v161_download_grant.py added.

## V162
- Blocked attempts (403) and submitted permission changes are written to the audit log; School Admin page /admin/access-log.
- tests/v162_role_matrix.py: Class Teacher, subject teacher, Principal, unassigned; removing an assignment applies on the next request.
- Open: Role permission ticks approve, export, finalize, import, lock, manage_attendance, manage_branding, manage_reports, publish, verify have no check in the code (static search). Not changed.

## V163
- Role permissions screen shows only view, create, edit, delete, manage users; boxes reflect what is saved (they previously showed role defaults). Hidden stored values are kept.
- "Update now" shows a progress bar.

## V164
- tests/v164_approval_workflow.py added (approval and publishing). No application code changed.

## V165
- Fixed: promoting, withdrawing or deleting a student changed published results (positions, averages, class). The class list is now frozen at publication (kept in sheet_snapshot, no schema change); students in published results cannot be deleted.
- Not covered: cumulative/annual results; names, subjects, comments settings or grading changes.

## V166
- Annual/cumulative results also use the class lists frozen at publication.
- Still live: student names, subject list, grade boundaries and sheet calculations.

## V167
- Published (and reopened) results keep the subject list and grade scale from publication; no schema change. Subjects in published results cannot be deleted.
- Results published earlier are frozen with the CURRENT subjects and scale.
- Still live: names, the printed grading key if shown, calculation and layout settings.

## V168
- Published results keep student and subject names as published. Layout/display settings were already kept (V104).

## V169
- Parent result pages showed the current student name in the heading; now the published name.
- Fixed a V168 gap: students other names were not being frozen.
- tests/v169_parent_student_views.py added.

## V170
- Office roles (Bursar, Registrar, Librarian, ICT, Front Desk and similar) no longer see student results through their general view permission. A grant from the School Admin restores access.
- tests/v170_office_roles.py added.

## V171
- Student list draws 100 rows at a time ("Show 100 more"). All rows are still downloaded, so search, filters, printing and offline are unchanged. Measured with 1000 students: 1010 KB raw, 36 KB compressed.

## V172 - shared table component
- static/js/sh-table.js + css/sh-table.css: search, sort, 10-200 per page, show/hide columns, column resize (desktop), sticky header, frozen first column, CSV and print for admin/platform lists. Replaces V171 long-list.js (delete it if applying changed files only).
- Attached to 27 list pages. Not migrated: score entry, roll call, grading, timetables, broadsheets, result sheets, billing detail pages, dashboards.
- Not built: server-side pagination, bulk actions, .xlsx/PDF file generation, per-column filters.

## V173
- Student list: select rows and change status in bulk (Admin/Sub-Admin). Server checks school and permission for every student (all or nothing), requires a reason to suspend/withdraw, writes status history and audit.
- Fixed (since V158): confirmations on forms that can be saved offline, including Delete student, were asked twice.

## V174
- Shared table added to the remaining list pages (51 templates in total). Browser test opens 49 of them; student_materials and student_subjects not reached.
- No library, inventory or CBT screens exist in this code.

## V175 - Library and Inventory (new)
- New tables: library_books, library_loans, inventory_items, inventory_movements. Existing tables unchanged.
- Library: Admin, Sub-Admin, Librarian role. Inventory: Admin, Sub-Admin. Changes need a connection.
- Not included: fines, barcode scanning, editing a book/item, bulk import, parent/student views. Backup coverage of new tables not verified.

## V176
- PostgreSQL: migration 190 creates the Library/Inventory tables. Two queries with literal % in SQL (published class-list freezing, access log) now pass patterns as parameters; they would have failed on PostgreSQL.
- Not run against a real PostgreSQL server. Migrations 188 and 189 are not in the registry (found, not changed).

## V177 - PostgreSQL kept in step
- Migrations 188, 189 (baseline columns and indexes) registered with 190; registry tests updated.
- Fixed: removing a platform announcement would fail on PostgreSQL; library lending locks the book row; db.py loads without Flask again (broken by V167).
- tests/test_postgres_portability.py: every migration registered; no literal % in parameterised SQL.
- tests/postgres: 193 run pass, 1 failure also present before these changes; 78 files need pytest and were not run. No real PostgreSQL server used.

## V178
- The School Admin can give or remove Inventory access for any staff member (storekeeper, bursar), on the Inventory page. New table staff_access; PostgreSQL migration 191.

## V179 - master performance task, stage 1
- Slow requests (1.5 s+) are logged; platform admins have a Performance page (response times, errors, database, disk).
- Static files: Cache-Control public, max-age=600, stale-while-revalidate=86400.
- Measured (test client, gzip): login page with its CSS/JS about 408 KB at V155, 123 KB now.
- Not done: React code splitting/virtual scrolling, skeleton screens, predictive prefetching, image/WebP thumbnails, record-version conflict rules, database failover/failback, backup restore drills, real-device and throttled-network measurements.

## V180 - stage 2: images and documents
- Photos, signatures, logos and documents carry an ETag: unchanged files are answered with 304 instead of downloaded again. Sign-in/permission checks still run first.
- Not run: tests/test_v149_file_storage.py (does not run without pytest, same before this change).

## V181
- Platform Performance page: "Test latest backup" restores the newest local SQLite backup into a temporary file and checks it. Live data untouched. Confirmed in a test that library, inventory and access tables are included in backups.
- It does not test a copy downloaded from R2, or PostgreSQL restores.

## V182
- Waiting offline changes are sent by priority: scores/attendance/students, then fees/staff/registers, then documents and images.
- Connection indicator now distinguishes slow, unstable, server unavailable and database unavailable; an unstable link uses small batches.

## V183
- A thin loading bar shows if opening the next page takes over 300 ms.
- tests/load_check.py: single process, 8 threads, 150-student class, 16 users at once (this machine, not Render): page 45-57 ms alone; 780-975 ms median and ~1 s at the 95th percentile with 16 at once; about 16-20 pages a second; no errors. Exact gunicorn command not run (gunicorn not installable here).

## V184
- Fee totals (/admin/school-fees) are never queued offline: they must be saved while online, because two devices replaying different totals would overwrite each other. Scores and attendance keep their version checks.
- Photos appear only on profile pages and result sheets, not in lists, so thumbnails/WebP were not built.

## V185
- Deleting records, password resets, role and permission changes, promotions, result approval steps, signup codes, bulk status, backup/restore and library/inventory actions are never queued offline; they need a connection. Scores, attendance, registrations, register and profile edits still queue.
- Not reviewed: what happens when two devices edit the same student or staff record offline (only scores and attendance have version checks).

## V186
- Offline edits to a student (roster edit form) now carry a version. If the record changed meanwhile and the values differ, the edit is parked as a conflict in the Sync Center (HTTP 409) and nothing is overwritten; identical values resolve themselves; it is never applied automatically (review, edit by hand, then dismiss).
- Not covered: staff records, class registers of other kinds, offline new registrations (admission numbers are unique).

## V187-V188
- Page preloading already existed (PREPARE: downloads a person's pages after sign-in, up to 3 link levels). Changed: routine refresh every 6 hours (was 1), and only on a strong connection, without data-saver, and not while typing. The first download is unchanged.
- PostgreSQL outage: while the app is on its SQLite fallback it is read-only (HTTP 503 + Retry-After for changes, banner, health says read_only); phones keep their queues and retry. No effect on SQLite-only sites. Not built: refreshing the fallback copy from PostgreSQL, so it can be old.
- Photos: ?w=96/192/384 returns a smaller copy, WebP when the browser accepts it; used on student and staff profile pages. Result sheets keep the full photo.

## V189 - fresh fallback copy
- With PostgreSQL configured and the fallback enabled, a background job copies PostgreSQL (read-only, one consistent snapshot) into a new SQLite file every FALLBACK_SNAPSHOT_MINUTES (default 60, 0 = off), checks it (integrity and row counts) and swaps it in. The banner shows "Information is as of ...". Platform Performance page has "Refresh copy now".
- Never touches the running fallback, never overwrites an earlier fallback that received writes, leaves the old copy if anything fails. PostgreSQL is only read.
- Tested with a stand-in source, not a real PostgreSQL server: the psycopg reading code (PostgresSource) is untested. Try it first on a disposable Neon branch.
