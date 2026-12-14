"""Simple Voice Chat 설정을 노래방용으로 바꾸고 되돌린다.

- 바꾸는 키는 네 개뿐이고, 원래 줄을 백업해 두었다가 바이트 그대로 되돌린다.
- 마크가 켜져 있으면 파일을 쓰지 않는다 (게임이 덮어쓰기 때문).
- 프로세스는 명령줄을 읽기만 하고 절대 끄지 않는다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable, NamedTuple

KEYS = ("microphone", "denoiser", "automatic_gain_control", "voice_activity_detection")
SVC_PATH = (Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
            / ".minecraft" / "config" / "voicechat" / "voicechat-client.properties")
MIC_PREFIX = "OpenAL Soft on "


CABLE_MARK = "CABLE Output"


class SvcState(NamedTuple):
    microphone: str
    denoiser: str
    agc: str
    vad: str
    muted: bool
    karaoke: bool      # 보이스챗 마이크가 지금 CABLE Output 을 가리키는지 (실제 파일 기준)
    has_backup: bool   # 되돌릴 원래 값이 svc_backup.json 에 있는지


# ---- \uXXXX ----
def escape_value(s: str) -> str:
    out = []
    for ch in s:
        if ord(ch) < 128:
            out.append(ch)
        else:
            units = ch.encode("utf-16-be")
            for i in range(0, len(units), 2):
                out.append("\\u%04X" % int.from_bytes(units[i:i + 2], "big"))
    return "".join(out)


def unescape_value(s: str) -> str:
    replaced = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
    return replaced.encode("utf-16", "surrogatepass").decode("utf-16")


# ---- 줄 다루기 ----
def _read_lines(path: Path) -> list[str]:
    text = path.read_bytes().decode("latin-1")
    parts = text.split("\n")
    lines = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _write_lines(path: Path, lines: list[str]) -> None:
    tmp = path.with_name(path.name + ".tmp-karaoke")
    tmp.write_bytes("".join(lines).encode("latin-1"))
    os.replace(tmp, path)


def _line_ending(lines: list[str]) -> str:
    for line in lines:
        if line.endswith("\r\n"):
            return "\r\n"
        if line.endswith("\n"):
            return "\n"
    return "\r\n"


def _find(lines: list[str], key: str) -> int | None:
    for i, line in enumerate(lines):
        s = line.lstrip()
        if s.startswith("#") or s.startswith("!"):
            continue
        if s.startswith(key + "="):
            return i
    return None


def _value(lines: list[str], key: str) -> str:
    i = _find(lines, key)
    if i is None:
        return ""
    return lines[i].split("=", 1)[1].rstrip("\r\n")


def _ending_of(line: str, default: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    if line.endswith("\n"):
        return "\n"
    return default if line == "" else ""


# ---- 공개 함수 ----
def read_state(path: Path, backup: Path) -> SvcState:
    path, backup = Path(path), Path(backup)
    if not path.exists():
        return SvcState("", "", "", "", False, False, backup.exists())
    lines = _read_lines(path)
    microphone = unescape_value(_value(lines, "microphone"))
    return SvcState(
        microphone=microphone,
        denoiser=_value(lines, "denoiser"),
        agc=_value(lines, "automatic_gain_control"),
        vad=_value(lines, "voice_activity_detection"),
        muted=_value(lines, "muted").strip().lower() == "true",
        karaoke=CABLE_MARK in microphone,
        has_backup=backup.exists(),
    )


def close_reminder(state: SvcState) -> str:
    """창을 닫을 때 할 일: "restore"(되돌릴지 묻기), "steps"(게임 안 방법 안내), "none"."""
    if not state.karaoke:
        return "none"
    return "restore" if state.has_backup else "steps"


def apply_karaoke(path: Path, backup: Path, cable_rec_name: str,
                  game_running: Callable[[], bool]) -> str:
    path, backup = Path(path), Path(backup)
    if not path.exists():
        return "missing-file"
    if game_running():
        return "game-running"
    lines = _read_lines(path)
    ending = _line_ending(lines)
    if backup.exists():
        # 백업이 있는데 지금 파일이 노래방 설정이 아니면 게임 안에서 되돌린 것이다.
        # 처음 받아 둔 원래 값(백업)은 그대로 두고 네 키만 다시 쓴다.
        if CABLE_MARK in unescape_value(_value(lines, "microphone")):
            return "already"
        appended_newline = False
    else:
        saved = {k: (lines[i] if (i := _find(lines, k)) is not None else None) for k in KEYS}
        appended_newline = bool(lines) and not lines[-1].endswith("\n") and any(v is None for v in saved.values())
        backup.write_text(json.dumps({"version": 1, "ending": ending, "appended_newline": appended_newline,
                                      "keys": saved}, ensure_ascii=True, indent=1), encoding="ascii")
        full_copy = path.with_name(path.name + ".bak-karaoke")
        if not full_copy.exists():
            shutil.copy2(path, full_copy)

    values = {"microphone": MIC_PREFIX + escape_value(cable_rec_name), "denoiser": "false",
              "automatic_gain_control": "false", "voice_activity_detection": "false"}
    if appended_newline:
        lines[-1] += ending
    elif lines and not lines[-1].endswith("\n") and any(_find(lines, k) is None for k in KEYS):
        lines[-1] += ending
    for key in KEYS:
        i = _find(lines, key)
        if i is None:
            lines.append(f"{key}={values[key]}{ending}")
        else:
            lines[i] = f"{key}={values[key]}{_ending_of(lines[i], ending)}"
    _write_lines(path, lines)
    return "applied"


def restore(path: Path, backup: Path, game_running: Callable[[], bool]) -> str:
    path, backup = Path(path), Path(backup)
    if not path.exists():
        return "missing-file"
    if game_running():
        return "game-running"
    if not backup.exists():
        return "no-backup"
    data = json.loads(backup.read_text(encoding="ascii"))
    lines = _read_lines(path)
    for key in KEYS:
        original = data["keys"].get(key)
        i = _find(lines, key)
        if original is None:
            if i is not None:
                del lines[i]
        elif i is None:
            lines.append(original)
        else:
            lines[i] = original
    if data.get("appended_newline") and lines:
        ending = data.get("ending", "\r\n")
        if lines[-1].endswith(ending):
            lines[-1] = lines[-1][:-len(ending)]
    _write_lines(path, lines)
    backup.unlink()
    return "restored"


MC_DIR = SVC_PATH.parents[2]
_GAMEDIR_RE = re.compile(r'--gameDir\s+(?:"([^"]*)"|(\S+))')
_CLIENT_MARKERS = ("KnotClient", "net.minecraft.client.main.Main", "cpw.mods.bootstraplauncher",
                   "net.neoforged.")


def _norm_dir(p: str) -> str:
    return os.path.normcase(os.path.normpath(p.strip().strip('"').rstrip("\\/")))


def is_minecraft_client(cmdline: str, game_dir: Path = MC_DIR) -> bool:
    """이 명령줄이 game_dir 폴더를 쓰는 마크 클라이언트인지.

    다른 런처처럼 다른 게임 폴더를 쓰는 마크는 이 설정 파일을 덮어쓰지 않으므로 빼고,
    미싱컬러2 서버도 뺀다. 폴더를 주지 않은 클라이언트는 기본 폴더를 쓴다고 본다.
    """
    if "MISSING_COLOR_2_RESET" in cmdline:
        return False
    m = _GAMEDIR_RE.search(cmdline)
    if m is None and not any(marker in cmdline for marker in _CLIENT_MARKERS):
        return False
    if m is None:
        return True
    found = m.group(1) if m.group(1) is not None else m.group(2)
    return _norm_dir(found) == _norm_dir(str(game_dir))


def minecraft_running() -> bool:
    """java·javaw 프로세스의 명령줄을 읽기만 해서 마크 클라이언트가 켜져 있는지 본다.

    확인에 실패하면 안전하게 '켜져 있음'으로 본다.
    """
    script = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'java.exe','javaw.exe' } "
              "| ForEach-Object { $_.CommandLine }")
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, timeout=10,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return True
    if result.returncode != 0:
        return True
    text = result.stdout.decode("latin-1", errors="replace")
    return any(is_minecraft_client(line) for line in text.splitlines())
