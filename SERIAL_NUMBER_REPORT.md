# S/N (serial number) columns: Class Register and Terminal Results

S/N is computed when a page, export or print is produced and is never stored. No table, column, migration, IndexedDB or offline record
was touched (`db.py`, `schema.sql`, `pg_migrations/`, `offline_sync.py` and `static/js/offline/` are unchanged; a test enforces this).

## Where S/N now appears (always the first column)
| Screen / output | Before | Now |
|---|---|---|
| Terminal Results list (`/class/<id>/results`) | none | S/N, search, sortable headers, Print list |
| Class Register (`/my-class/<id>/register`) | none | S/N, search, sortable headers, Print, CSV / Excel / PDF export (new) |
| My Class Register (`/my-class/<id>`) | none | S/N |
| Class Register CSV download (`/csv_template`) | none | S/N first; ignored if the file is uploaded again |
| Broadsheet screen / cumulative broadsheet | numbered by loop | same numbers, now via the shared column style |
| Broadsheet print page and its PDF | none (Pos. only) | S/N before Student |
| Broadsheet CSV / Excel / PDF export, broadsheet fallback PDF | numbered | unchanged output, now built by the shared helper |

## How it works
- `serial_numbers.py`: `add_serial_numbers(records, page, page_size)`, `with_serial_column(headers, rows, ...)`, `serial_start(...)`.
- `templates/partials/sn.html`: `sn_th()` / `sn_td(n)`; `.sn-col` style in `responsive-ui.css` (narrow, centred, inherits dark mode and text size).
- `static/js/serial-number.js`: renumbers visible rows after search/filter/sort; `data-sn-start` offsets later pages (page 3 of 50 starts at 101).

## Limits to know
- These screens have no pagination today, so they number 1..N. The helper and script support pages (tested: 1-50, 51-100, 101-150, 151-200), but no pagination UI was added.
- Individual student result sheets and the "all results as one PDF" are single-student documents; they have no S/N (changing them would alter the result sheet layout).
- Print and PDF for a broadsheet stay blocked until results are published (existing rule, unchanged).
- Existing column order was kept: Admission No. stays before Name, with S/N in front.

## Tests
`tests/test_serial_numbers.py`: 9 tests, all pass. Class sizes 1/50/100/1000 on all three screens; class and term switching; order of CSV/Excel/PDF equals the screen;
broadsheet print page and a real PDF (text extracted); tenant isolation; no S/N column in any table; register CSV round trip;
browser (Chromium): search, sort, page offset, desktop/tablet/mobile widths, dark mode colour, print media. Mutation checks confirmed the tests fail without the feature.
Existing suites give the same results as before the change (v64, v65, v71 and `v155_permissions_admission_http` already fail in the original code).
Not tested: a real phone, a real Render deployment, PostgreSQL.
