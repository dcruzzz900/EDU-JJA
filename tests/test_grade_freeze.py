import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_grade_freeze_scenarios():
    proc = subprocess.run([sys.executable, str(ROOT / "tests" / "grade_freeze_scenarios.py")], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]
