# Optimisation report

Figures are from test data on a development machine, not from production.

## Problems found and fixed
| Problem | Before | After |
|---|---|---|
| Result settings page size | 4,133,178 bytes | 49,883 bytes |
| Student result page size | 625,321 bytes | 46,826 bytes |
| Class PDF, database queries | 111,688 | 1,423 |
| Class PDF, 150 students on a small instance | about 870 MB with the browser renderer | 162-205 MB with ReportLab |
| Analytics page queries / time | 65,376 / 824 ms | 93 / 190 ms |
| Alerts page queries / time | 1,020 / 2,996 ms | 20 / 78 ms |
| Static downloads on first sign-in | 97 requests, 442 KB | 53 requests, 276 KB |
| Offline refresh, nothing changed (page bodies) | about 780 KB | about 47 KB |

Also: PDF jobs moved off a thread pool that blocked worker shutdown into a saved queue; signed-in responses marked
private; static files versioned; CA3 counted in alerts and AI insights; optional encryption of off-site backups;
S3 settings; start-up configuration warnings.

No database schema change. New dependency: `cryptography`. Result and grading calculations were compared before and
after the query changes and matched (the CA3 change to alerts is deliberate).

## Local load trial
Simple threaded development server, one CPU shared with the load generator, 450 test students, 40 s per level.
**This is not Gunicorn or Render.**

| Users | Requests/s | p50 ms | p95 ms | Errors |
|---|---|---|---|---|
| 10 | 3.4 | 90 | 185 | 0 |
| 30 | 8.3 | 236 | 1554 | 0 |
| 50 | 11.4 | 1049 | 2323 | 0 |
| 100 | 10.2 | 5559 | 10279 | 0 |

Throughput stopped rising at about 11 requests per second. Above that, requests wait their turn.

## Not done or not verified
- No test on Gunicorn, Render, PostgreSQL, real R2 with encryption, AWS or a real mobile network.
- One instance only; several instances would need PostgreSQL, shared files and a shared queue.
- Three large list pages are not paginated on the server.
- Emailing a large class (10 or more addresses) now runs from the saved queue; this has not been tried against a real mail server.
- Some older tests fail as they did on the original code; `v113_offline_e2e.py` is out of date.
- Monitoring logs time and query counts; it does not compute percentiles or collect CPU and memory.

## Deploy and roll back
Back up, deploy to staging, check the items in `HOSTING.md` and `PERFORMANCE_AND_PDF_WORKER.md`, then production.
Roll back by redeploying the previous commit; see the note on encrypted backups in `HOSTING.md`.
