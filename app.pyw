import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
# 필요한 부품(sounddevice·cffi·comtypes)은 노래방 폴더의 _vendor 에 함께 둔다.
# 사용자 폴더(AppData)에 설치된 부품에 기대지 않으려고 _vendor 를 먼저 본다.
sys.path.insert(0, str(APP_DIR / "_vendor"))
sys.path.insert(0, str(APP_DIR))

from karaoke.startup import guarded_main  # noqa: E402

sys.exit(guarded_main(sys.argv[1:], APP_DIR / "오류기록.txt"))
