# Load testing

**Never run this against the live site.** Use a staging copy with its own empty database.

1. Deploy the same code to a staging service on the same instance size as production, with its own disk and `DATA_DIR`.
   Start it once with `ALLOW_DB_REINIT=1` so the empty database is created, then remove that setting. A paid staging service costs money while it exists; remove it afterwards.
2. In the staging service's shell: `LOADTEST_PASSWORD='choose-a-long-one' python tools/load_test_seed.py --yes`
3. From your own computer, in the project folder (Python 3, nothing to install):
   - Mac/Linux: `LOADTEST_PASSWORD='same' python tools/load_test.py --url https://STAGING-ADDRESS --staging --write`
   - Windows PowerShell: `$env:LOADTEST_PASSWORD='same'` then `python tools/load_test.py --url https://STAGING-ADDRESS --staging --write`
4. While it runs (about 10 minutes), watch CPU and memory in the host's metrics page.

Reading the table: `p50` is a typical wait, `p95` means 1 request in 20 took longer. Aim for no errors and a `p95`
under about 3000 ms at the number of staff who really work at the same time. Each simulated user opens a page about
every 3 seconds, which is busier than a real person.
