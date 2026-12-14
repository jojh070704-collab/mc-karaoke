from pathlib import Path

from karaoke.gui import APP_ID
from karaoke.shortcuts import APP_DIR, SHORTCUT_NAME, install, read_shortcut


def test_install_creates_working_shortcut(tmp_path):
    made = install([tmp_path])
    assert made == [tmp_path / SHORTCUT_NAME] and made[0].exists()
    info = read_shortcut(made[0])
    assert info["target"].lower().endswith("pythonw.exe")
    assert str(APP_DIR / "app.pyw") in info["arguments"]
    assert Path(info["workdir"]) == APP_DIR
    assert info["icon"].lower().startswith(str(APP_DIR / "assets" / "karaoke.ico").lower())
    # 작업 표시줄에 고정해도 실행 중인 창과 같은 아이콘으로 묶이게 한다
    assert info["app_id"] == APP_ID


def test_install_twice_overwrites(tmp_path):
    install([tmp_path])
    made = install([tmp_path])
    assert len(list(tmp_path.glob("*.lnk"))) == 1 and made[0].exists()
