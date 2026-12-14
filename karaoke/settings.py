"""settings.json 읽기·쓰기. 없거나 깨졌으면 기본값, 모르는 키는 무시한다."""

from __future__ import annotations

import copy
import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .fxparams import FX_DEFAULTS, migrate_from_settings


@dataclass
class Settings:
    mr_folder: str
    cover_folder: str
    voice_vol: float = 1.0
    mr_send_vol: float = 0.6
    hp_mr_vol: float = 0.8
    monitor_vol: float = 0.0
    comp_ms: float | None = None  # None = 장치 지연을 자동으로 씀
    mic_hint: str = "USB Advanced Audio Device"
    hp_hint: str = "USB Advanced Audio Device"
    live_comp_ms: float | None = None  # 브라우저 소리 받을 때의 박자 보정 (None = 자동)
    browser: str = "chrome.exe"        # 마지막으로 고른 브라우저
    fx: dict = field(default_factory=lambda: copy.deepcopy(FX_DEFAULTS))  # 효과 값 (fxparams)


def default_settings() -> Settings:
    music = Path.home() / "Music"
    return Settings(mr_folder=str(music / "MR"), cover_folder=str(music / "노래"))


def _coerce(default, value):
    if isinstance(default, str):
        if not isinstance(value, str):
            raise TypeError
        return value
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError
    return float(value)


def load_settings(path: Path) -> Settings:
    s = default_settings()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return s
    if not isinstance(data, dict):
        return s
    s.fx = migrate_from_settings(data)
    for f in fields(Settings):
        if f.name not in data or f.name == "fx":
            continue
        current = getattr(s, f.name)
        try:
            value = _coerce(current, data[f.name])
        except (TypeError, ValueError):
            continue
        if value is None and f.name not in ("comp_ms", "live_comp_ms"):
            continue
        setattr(s, f.name, value)
    return s


def save_settings(path: Path, s: Settings) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(asdict(s), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
