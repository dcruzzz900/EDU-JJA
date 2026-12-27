#!/usr/bin/env python3
"""Load test with simulated staff. Standard library only. STAGING ONLY.

    LOADTEST_PASSWORD=... python tools/load_test.py --url https://your-staging.onrender.com --staging
        [--levels 10,30,50,100] [--seconds 120] [--think 3] [--write]

Run load_test_seed.py on the staging server first. --write also saves scores (it changes the test data).
Each account signs in once; the simulated users share those sessions.
"""
import argparse
import gzip
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar


class Session:
    def __init__(self, base, username, password):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        page = self.fetch("/login")[1]
        token = re.search(r'name="csrf_token" value="([^"]+)"', page)
        status, body, _, final = self.fetch("/login", urllib.parse.urlencode(
            {"username": username, "password": password, "csrf_token": token[1] if token else ""}).encode())
        if status != 200 or final.rstrip("/").endswith("/login"):
            sys.exit(f"Could not sign in as {username} (HTTP {status}). Check the password and that the test data exists.")
        self.token = None

    def fetch(self, path, data=None, headers=None):
        """-> (status, text, bytes on the wire, final URL).  Status 0 means no answer."""
        request = urllib.request.Request(self.base + path, data=data, headers={"Accept-Encoding": "gzip", **(headers or {})})
        try:
            with self.opener.open(request, timeout=60) as r:
                status, raw, encoding, final = r.status, r.read(), r.headers.get("Content-Encoding"), r.geturl()
        except urllib.error.HTTPError as e:
            status, raw, encoding, final = e.code, e.read(), e.headers.get("Content-Encoding"), path
        except Exception:
            return 0, "", 0, path
        wire = len(raw)
        if encoding == "gzip":
            raw = gzip.decompress(raw)
        return status, raw.decode("utf-8", "replace"), wire, final


def percentile(values, fraction):
    values = sorted(values)
    return values[min(len(values) - 1, int(len(values) * fraction))] if values else 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--staging", action="store_true", help="confirm the target is NOT the live site")
    p.add_argument("--levels", default="10,30,50,100")
    p.add_argument("--seconds", type=int, default=120)
    p.add_argument("--think", type=float, default=3.0, help="average pause between a user's pages, seconds")
    p.add_argument("--write", action="store_true")
    p.add_argument("--out", default="load_test_results.json")
    a = p.parse_args()
    password = os.environ.get("LOADTEST_PASSWORD")
    if not a.staging or not password:
        sys.exit("Add --staging (never test the live site) and set LOADTEST_PASSWORD.")
    base = a.url.rstrip("/")

    admin = Session(base, "loadtest_admin", password)
    teachers = [Session(base, f"loadtest_teacher{i}", password) for i in range(1, 11)]
    listing = admin.fetch("/admin/students")[1]
    students = sorted({int(x or y) for x, y in re.findall(r'/students/(\d+)/profile|/result/(\d+)', listing)})
    overview = admin.fetch("/scores/overview")[1]
    pairs = sorted(set((int(c), int(s)) for c, s in re.findall(r'/scores/(\d+)/(\d+)', overview)))
    classes = sorted({c for c, _ in pairs})
    if not students or not pairs:
        sys.exit("No students or classes found. Run tools/load_test_seed.py on the staging server first.")

    grids = []                                   # (teacher, class, subject, student ids, token) for --write
    if a.write:
        for teacher in teachers:
            for c, s in pairs:
                status, page, _, final = teacher.fetch(f"/scores/{c}/{s}")
                token = re.search(r'name="csrf_token" value="([^"]+)"|name="csrf-token" content="([^"]+)"', page)
                found = re.findall(r'(?:"student_id"|&#34;student_id&#34;|"id"|&#34;id&#34;):\s*(\d+)|name="ca1_(\d+)"', page)
                ids = sorted({int(x or y) for x, y in found})
                if status == 200 and token and ids and f"/scores/{c}/{s}" in final:
                    grids.append((teacher, c, s, ids, token[1] or token[2]))
                    break
        if not grids:
            sys.exit("--write: no teacher could open a score page.")

    def action(rnd):
        pick = rnd.random()
        if a.write and pick < 0.15:
            teacher, c, s, ids, token = rnd.choice(grids)
            body = json.dumps({"student_id": rnd.choice(ids), "ca1": str(rnd.randint(0, 9)), "ca2": str(rnd.randint(0, 9)),
                               "exam": str(rnd.randint(0, 50))}).encode()
            return "save score", teacher, f"/api/scores/{c}/{s}/row", body, {"Content-Type": "application/json", "X-CSRF-Token": token}
        table = [(0.35, "dashboard", "/dashboard"), (0.55, "result", f"/result/{rnd.choice(students)}"),
                 (0.65, "students", "/admin/students"), (0.75, "broadsheet", f"/broadsheet/{rnd.choice(classes)}"),
                 (0.85, "scores overview", "/scores/overview"), (1.01, "score page", "/scores/%d/%d" % rnd.choice(pairs))]
        pick = rnd.random()
        name, path = next((n, path) for limit, n, path in table if pick < limit)
        return name, admin, path, None, None

    report = {}
    for users in [int(x) for x in a.levels.split(",")]:
        results, lock, stop = [], threading.Lock(), time.time() + a.seconds

        def user(number):
            rnd = random.Random(users * 1000 + number)
            time.sleep(rnd.random() * min(a.think, 5))
            while time.time() < stop:
                name, who, path, data, headers = action(rnd)
                started = time.time()
                status, text, wire, final = who.fetch(path, data, headers)
                ok = status == 200 and not final.endswith("/login") and (name != "save score" or '"ok": true' in text or '"ok":true' in text)
                with lock:
                    results.append((name, (time.time() - started) * 1000, ok, status, wire))
                time.sleep(a.think * (0.5 + rnd.random()))

        def health():
            while time.time() < stop:
                started = time.time()
                status = admin.fetch("/healthz")[0]
                with lock:
                    results.append(("health check", (time.time() - started) * 1000, status == 200, status, 0))
                time.sleep(2)

        began = time.time()
        threads = [threading.Thread(target=user, args=(n,), daemon=True) for n in range(users)] + [threading.Thread(target=health, daemon=True)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        took = time.time() - began
        print(f"\n=== {users} users, {took:.0f} s: {len(results) / took:.1f} requests/s, {sum(r[4] for r in results) / 1e6:.1f} MB received")
        print(f"{'page':<18}{'count':>7}{'errors':>8}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}")
        level = {}
        for name in sorted({r[0] for r in results}) + ["ALL"]:
            rows = [r for r in results if name in ("ALL", r[0])]
            times, errors = [r[1] for r in rows], sum(not r[2] for r in rows)
            level[name] = {"count": len(rows), "errors": errors, "p50": round(percentile(times, .5)),
                           "p95": round(percentile(times, .95)), "p99": round(percentile(times, .99))}
            v = level[name]
            print(f"{name:<18}{v['count']:>7}{errors:>8}{v['p50']:>9}{v['p95']:>9}{v['p99']:>9}")
        codes = sorted({r[3] for r in results if not r[2]})
        if codes:
            print("error statuses:", codes, "(0 = no answer in 60 s)")
        report[users] = level
    with open(a.out, "w") as fh:
        json.dump(report, fh, indent=1)
    print(f"\nSaved to {a.out}")


if __name__ == "__main__":
    main()
