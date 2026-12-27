import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_sync_status_scenarios():
    if not shutil.which("node"):
        return
    proc = subprocess.run(["node", str(ROOT / "tests" / "js" / "sync_status_test.js")], capture_output=True, text=True, timeout=200)
    assert proc.returncode == 0 and "SYNC STATUS PASSED" in proc.stdout, proc.stdout[-3000:] + proc.stderr[-2000:]
