"""앱 시작을 감싸서, 켜다가 실패하면 아무 반응 없이 꺼지는 대신 오류 창과 기록을 남긴다.

pythonw 로 켜면 콘솔이 없어서 오류가 어디에도 보이지 않는다. 이 파일은 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import datetime
import traceback
from pathlib import Path
from typing import Callable


def _import_gui():
    from . import gui
    return gui


def _friendly(exc: BaseException) -> str:
    if isinstance(exc, ModuleNotFoundError) and exc.name:
        return (f"필요한 부품({exc.name})을 찾을 수 없어요.\n"
                f"노래방 폴더의 _vendor 폴더가 그대로 있는지 확인해 주세요.")
    return f"켜는 중에 오류가 났어요: {exc}"


def show_error(title: str, message: str) -> None:
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, message, parent=root)
        root.destroy()
    except Exception:
        pass


def guarded_main(argv: list[str], log_path: Path, show: Callable[[str, str], None] = show_error) -> int:
    try:
        gui = _import_gui()
        return gui.main(argv)
    except SystemExit:
        raise
    except BaseException as exc:
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] 시작 실패\n{traceback.format_exc()}\n")
        except OSError:
            pass
        show("마크 노래방을 켤 수 없어요", f"{_friendly(exc)}\n\n자세한 내용은 {Path(log_path).name}에 적었어요.")
        return 1
