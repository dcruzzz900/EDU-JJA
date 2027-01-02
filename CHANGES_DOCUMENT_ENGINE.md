# Document generation engine (docengine.py)

## Cause of the restarts
The Print All page put every sheet, with every photo, logo and signature as text, into one HTML page: 64 MB for 115 students,
481 MB peak in one process. Download was redirected to the same page on small servers.

## Now
Print All and Download All use one file: built in batches on disk, merged one batch at a time, reused until the data,
design or settings change, one heavy task at a time (scheduled backups wait for it), with progress, cancel and resume.
Hosts with at least 900 MB free use Chromium (same pages as single print); others draw the sheets with ReportLab.

## Settings (all optional)
DOC_MEMORY_LIMIT_MB, DOC_RESERVE_MB, DOC_BATCH_SIZE, DOC_MAX_BATCH, DOC_MAX_JOBS, DOC_CACHE_DIR, DOC_CACHE_MAX_MB (300),
DOC_CACHE_DAYS (7), DOC_BROWSER_MIN_MB (900), PDF_CLASS_ENGINE=simple|browser

## Not covered
Finished PDFs are cached on local or persistent disk only (not R2/S3). Only class results use the engine so far.

## Deploy
Back up, copy the files into the project root, commit, redeploy. No migration or new package.

## Same layout for bulk and single results
On hosts without memory for a server browser, Print All and Download All now open one page that loads the single-print
sheet 10 students at a time; Download is "Save as PDF" in the print window. E-mailed result attachments still use the
server-drawn layout. PDF_DOWNLOAD_FALLBACK=drawn restores the previous direct file.
