"""효과 창 캡처(장치는 열지 않는다).

사용: python tools/fx_screenshot.py 저장할.png [탭 번호 0=목소리 1=반주 2=마스터]
지금 settings.json·presets.json 값을 읽기만 하고 저장하지 않는다.
"""

from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(APP_DIR / "_vendor"), str(APP_DIR)]

from karaoke import gui  # noqa: E402
from karaoke.settings import load_settings  # noqa: E402


def main(out: Path, tab: int = 0) -> int:
    from PIL import ImageGrab

    gui._dpi_aware()
    root = tk.Tk()
    root.withdraw()
    app = gui.KaraokeApp(root, load_settings(gui.SETTINGS_PATH), gui.FakeAudioIO, lambda rescan=False: [],
                         save=False, interactive=False)
    win = app.open_fx()
    win.tabs.select(tab)
    win.deiconify()
    win.attributes("-topmost", True)

    def grab() -> None:
        win.update()
        x, y = win.winfo_rootx(), win.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + win.winfo_width(), y + win.winfo_height())).save(out)
        app.close_now()

    root.after(1000, grab)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 0))
