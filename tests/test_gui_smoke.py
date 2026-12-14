import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_gui_smoke():
    r = subprocess.run([sys.executable, "-m", "karaoke.gui", "--smoke"], cwd=ROOT, capture_output=True, timeout=30)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
