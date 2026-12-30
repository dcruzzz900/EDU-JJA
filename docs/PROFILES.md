# Student and staff profiles

## How it is built
One React foundation (`static/js/react-ui/profile.js`, `static/css/profile.css`, `templates/partials/profile_shell.html`)
draws both profiles from data the server has already filtered. `profile_pages.py` builds the student and the staff data
separately, each with its own permission rule. A server-rendered summary shows if React cannot load.

## Reused
Tables: students, users, classes, class_subjects, enrollments, scores, result_publication, attendance_records,
staff_attendance, student_status_history, student_skill_ratings, role_assignments, role_assignment_audit,
staff_name_history, rbac_audit_log, staff_documents, custom_fields.
Code: Result Engine (`build_result_data`), result access check, the existing edit forms, staff document routes, file
storage, audit helper, PDF library, service worker. **New table:** `student_documents` (SQLite step `student_documents`).

## Who can do what
| | Student profile | Staff profile |
|---|---|---|
| Open | School admin, sub-admin, the class's form teacher | The staff member, school admin, sub-admin |
| Documents | School admin, sub-admin (Registrar through the upload address only) | The person and admins; only the person uploads |
| Remove a student document | School admin, sub-admin | - |
| Print | As "Open", plus result-download permission | As "Open" |
Editing uses the rules of the existing edit pages. Parents and Bursars gain no access.

## Department, grade level, appointment date
Add them as **custom staff fields** with exactly those names ("Department", "Grade level", "Appointment date" as a date
field, "Employment status"). Years of service needs "Appointment date". Nothing is guessed when a field is empty.

## Limits
- No appraisal, leave, transfer or promotion records exist for staff, and none were added.
- Publishing now saves the grading scale with the result. Results published before this update are frozen with the
  scale in force at the first start after deploying, so check the scale **before** deploying. Reopening a result uses
  the current scale again; publishing saves it anew.
- Admission numbers stay unique within a class (the existing rule), not across the whole school.
- Offline: a profile and the tabs already opened on that device can be read. Uploads need a connection.
- PostgreSQL: migrations 188-190 are registered but untested on a real server; see `postgres/TEST_BEFORE_SWITCHING.md`.

## Deploying on Render
1. Back up and confirm it is verified.
2. Deploy to staging. No new dependency, service or setting. The table is created at start-up.
3. Check one student and one staff profile as admin and as a teacher, upload and print.
4. Deploy to production at a quiet time. Rolling back: redeploy the previous commit; the new table is simply unused. A
   backup made after this update cannot be restored by the older code from the admin screen.
