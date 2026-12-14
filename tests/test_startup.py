import subprocess
import sys
from pathlib import Path

from karaoke import startup

ROOT = Path(__file__).resolve().parents[1]


def run_without_user_site(code: str):
    # 바탕화면 아이콘으로 켤 때처럼, 사용자 폴더(AppData)의 패키지가 보이지 않는 조건(-s)
    return subprocess.run([sys.executable, "-s", "-c", code], cwd=ROOT, capture_output=True, timeout=60)


def test_app_starts_without_user_site_packages():
    r = run_without_user_site(
        "import runpy, sys; sys.argv = ['app.pyw', '--smoke']; runpy.run_path('app.pyw', run_name='__main__')")
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")


def test_audio_packages_import_without_user_site():
    r = run_without_user_site(
        "import sys; sys.path[0:0] = ['_vendor']; import sounddevice, comtypes, cffi; print('ok')")
    assert r.returncode == 0 and b"ok" in r.stdout, r.stderr.decode("utf-8", "replace")


def test_guarded_main_logs_and_shows_start_error(tmp_path, monkeypatch):
    def broken():
        raise ModuleNotFoundError("No module named 'comtypes'", name="comtypes")

    monkeypatch.setattr(startup, "_import_gui", broken)
    shown = []
    code = startup.guarded_main([], tmp_path / "오류기록.txt", lambda title, msg: shown.append((title, msg)))
    assert code == 1
    assert "comtypes" in (tmp_path / "오류기록.txt").read_text(encoding="utf-8")
    assert shown and "comtypes" in shown[0][1] and "오류기록.txt" in shown[0][1]


def test_guarded_main_runs_gui_main(tmp_path, monkeypatch):
    class FakeGui:
        @staticmethod
        def main(argv):
            return 0 if argv == ["--smoke"] else 5

    monkeypatch.setattr(startup, "_import_gui", lambda: FakeGui)
    shown = []
    assert startup.guarded_main(["--smoke"], tmp_path / "e.txt", lambda t, m: shown.append(m)) == 0
    assert not shown and not (tmp_path / "e.txt").exists()
