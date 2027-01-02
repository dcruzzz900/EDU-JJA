# Bulk results, result sheet and performance changes

## Root causes
- The offline preparation step (static/service-worker.js) followed PDF links (class and single results) and every student
  profile, six requests at a time, on first sign-in and again hourly.
- A student profile counted 181 queries: 105 were connection setup PRAGMAs (15 connections x 7).
- Bulk sheets re-ran the page-header queries once per student.

## Changes
- Offline preparation skips PDFs, print views, PDF jobs and student profiles; the server also answers those with 204.
- Page-header helpers share one connection (profile: 181 -> about 125 counted queries).
- Bulk sheets: header values and school lookups read once; server renderer makes one document per batch.
- Print All Results page; Download uses it when the server cannot produce the same layout.
- Publication guard covers results_print and cumulative print.
- Larger result-sheet text; broadsheet keeps all subjects across one sheet (A3 or larger).

## Deploy
Back up the database, copy the files into the project root, commit, redeploy. No migration or new dependency.
Optional: PDF_DOWNLOAD_FALLBACK=drawn restores the old server-drawn download (layout then differs from Print).
