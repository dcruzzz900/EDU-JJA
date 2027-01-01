import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_broadsheet_a3_scenarios():
    proc = subprocess.run([sys.executable, str(ROOT / "tests" / "broadsheet_a3_scenarios.py")], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]


def test_broadsheet_a3_screen_fit_is_not_capped_on_mobile():
    template = (ROOT / "templates" / "broadsheet_print.html").read_text(encoding="utf-8")
    assert "@page{size:A3 landscape;margin:8mm}" in template
    assert "available/naturalWidth" in template
    assert "orientationchange" in template
    assert "Math.max(.4,z)" not in template
