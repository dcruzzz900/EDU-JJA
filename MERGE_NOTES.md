# Merge of the GitHub copy (EDU-JJA-main) and v189 (2027-01-02)

## What is combined
- From the GitHub copy: background PDF worker and batched class PDFs, background e-mailing of results, broadsheet A3 layout,
  S/N columns, signature rendering, new profile pages, student documents, database health checks, faster calculations.
- From v189: tighter role access, published results keeping their class list / subjects / names, library, inventory,
  bulk student status, access log, shared sortable tables, read-only mode during a PostgreSQL outage, fallback copy,
  Performance page, first-name sorting.

## Decisions to check
1. Teacher downloads: the School Admin CAN now grant download/print to an ordinary teacher (v189 rule).
   The GitHub copy blocked this completely.
2. A published result no longer picks up subjects added to the class afterwards (v189 rule).
3. Both copies used PostgreSQL migration 190. Now: 190 = student documents, 191 = library/inventory, 192 = staff access.
   SQLite upgrades from either copy were tested. A PostgreSQL database that already ran v189's migrations was NOT:
   it has 190/191 recorded with the old meanings and must be checked before deploying.

## Faults fixed during the merge
- Library/inventory tables were added inside an upgrade step existing databases had already run. Now a step of their own.
- Static files were getting two version tags.
- The broadsheet read the published record several times per view.
- The read-only hook ran before the backup maintenance gate.

## Deploy
Back up the database first. Try it on a staging copy before the live school.

## Fixed after the merge
- Database indexes: they exist and are used. The app now refreshes SQLite's table statistics at each start-up, because statistics
  saved while a table was tiny could make SQLite keep reading the whole table after it had grown.
- The School Admin dashboard had a second "users online" button that did nothing. Removed; the top-bar one works.
- A light/dark choice made on the sign-in page is now saved to an account that has none, and an account's choice is
  remembered on the device.

## Tests (99 test files, in a sandbox without internet)
All pass (full run; one test that still expected the removed button was then updated and re-run on its own).
Browser tests used a local stand-in for the React files normally loaded from a CDN. No real PostgreSQL server, phone or
hosting service was used; the PostgreSQL tests check files and registries only.

The older tests were brought up to date with how the app behaves now. No longer checked, because neither original app did it:
- logging of a refused admission-number change;
- a 40-character limit on admission numbers (longer ones are accepted);
- copying a changed admission number into the register number (a separate class serial);
- the "not available offline" notice for signed-in people (removed in V155).
