"""효과 값(fx)의 기본값·범위·합치기·옮기기·프리셋.

fx 는 한 개의 dict 다. 저장·화면·엔진이 모두 이 모양을 쓴다.
"""

from __future__ import annotations

import copy
import math

FX_DEFAULTS: dict = {
    "input_gain_db": 0.0,
    "gate": {"on": True, "threshold_db": -50.0, "depth_db": -80.0, "attack_ms": 2.0, "hold_ms": 150.0,
             "release_ms": 120.0},
    "hpf": {"on": True, "freq": 80.0},
    "eq": {"bands": [
        {"on": True, "type": "lowshelf", "freq": 120.0, "gain_db": 0.0, "q": 0.707},
        {"on": True, "type": "peak", "freq": 400.0, "gain_db": 0.0, "q": 1.0},
        {"on": True, "type": "peak", "freq": 3000.0, "gain_db": 0.0, "q": 1.0},
        {"on": True, "type": "highshelf", "freq": 10000.0, "gain_db": 0.0, "q": 0.707},
    ]},
    "comp": {"on": True, "threshold_db": -24.0, "ratio": 3.0, "attack_ms": 10.0, "release_ms": 120.0,
             "knee_db": 6.0, "makeup_db": 6.0},
    "delay": {"on": True, "time_ms": 120.0, "feedback": 0.35, "mix": 0.0},
    "reverb": {"on": True, "mix": 0.20, "size": 0.5, "damping": 0.5, "predelay_ms": 20.0},
    "level": {"on": True, "target_db": -18.0},
    "voice_space": {"on": True, "freq": 2500.0, "cut_db": -3.0, "q": 1.0},
    "duck": {"on": True, "amount_db": -4.0, "threshold_db": -40.0, "attack_ms": 20.0, "release_ms": 300.0},
    "limiter": {"ceiling_db": -1.0, "release_ms": 50.0},
}

FX_RANGES: dict = {
    "input_gain_db": (-24.0, 24.0),
    "gate": {"threshold_db": (-80.0, -20.0), "depth_db": (-80.0, 0.0), "attack_ms": (0.1, 50.0),
             "hold_ms": (0.0, 500.0), "release_ms": (10.0, 1000.0)},
    "hpf": {"freq": (20.0, 300.0)},
    "eq": {"bands": {"freq": (20.0, 20000.0), "gain_db": (-15.0, 15.0), "q": (0.3, 8.0)}},
    "comp": {"threshold_db": (-60.0, 0.0), "ratio": (1.0, 20.0), "attack_ms": (0.1, 100.0),
             "release_ms": (10.0, 1000.0), "knee_db": (0.0, 12.0), "makeup_db": (0.0, 24.0)},
    "delay": {"time_ms": (20.0, 1000.0), "feedback": (0.0, 0.9), "mix": (0.0, 1.0)},
    "reverb": {"mix": (0.0, 1.0), "size": (0.0, 1.0), "damping": (0.0, 1.0), "predelay_ms": (0.0, 200.0)},
    "level": {"target_db": (-30.0, -10.0)},
    "voice_space": {"freq": (1000.0, 5000.0), "cut_db": (-12.0, 0.0), "q": (0.3, 4.0)},
    "duck": {"amount_db": (-24.0, 0.0), "threshold_db": (-60.0, -10.0), "attack_ms": (1.0, 200.0),
             "release_ms": (50.0, 2000.0)},
    "limiter": {"ceiling_db": (-12.0, 0.0), "release_ms": (10.0, 1000.0)},
}

# 프리셋은 '목소리 소리'만 담고 바꾼다. 마이크 맞춤(게인·게이트)·반주·마스터는 건드리지 않는다.
VOICE_PRESET_KEYS = ("hpf", "eq", "comp", "delay", "reverb")


def _bands(*gains_and_freqs):
    defaults = FX_DEFAULTS["eq"]["bands"]
    return [{**defaults[i], **gains_and_freqs[i]} for i in range(4)]


BUILTIN_PRESETS: dict[str, dict] = {
    "노래방": {
        "hpf": {"on": True, "freq": 80.0},
        "eq": {"bands": _bands({}, {}, {"gain_db": 2.0}, {})},
        "comp": {"on": True, "threshold_db": -24.0, "ratio": 3.0, "attack_ms": 10.0, "release_ms": 120.0,
                 "knee_db": 6.0, "makeup_db": 6.0},
        "delay": {"on": True, "time_ms": 120.0, "feedback": 0.3, "mix": 0.15},
        "reverb": {"on": True, "mix": 0.25, "size": 0.55, "damping": 0.5, "predelay_ms": 20.0},
    },
    "깨끗하게": {
        "hpf": {"on": True, "freq": 90.0},
        "eq": {"bands": _bands({}, {}, {}, {})},
        "comp": {"on": True, "threshold_db": -20.0, "ratio": 2.0, "attack_ms": 15.0, "release_ms": 150.0,
                 "knee_db": 6.0, "makeup_db": 3.0},
        "delay": {"on": False, "time_ms": 120.0, "feedback": 0.3, "mix": 0.0},
        "reverb": {"on": False, "mix": 0.0, "size": 0.5, "damping": 0.5, "predelay_ms": 20.0},
    },
    "라이브": {
        "hpf": {"on": True, "freq": 100.0},
        "eq": {"bands": _bands({"gain_db": -2.0}, {}, {"gain_db": 3.0}, {})},
        "comp": {"on": True, "threshold_db": -28.0, "ratio": 4.0, "attack_ms": 5.0, "release_ms": 100.0,
                 "knee_db": 6.0, "makeup_db": 8.0},
        "delay": {"on": True, "time_ms": 250.0, "feedback": 0.25, "mix": 0.1},
        "reverb": {"on": True, "mix": 0.35, "size": 0.7, "damping": 0.4, "predelay_ms": 30.0},
    },
}


def _number(value, lo: float, hi: float):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(min(max(value, lo), hi))


def _merge(dst: dict, src: dict, ranges: dict) -> None:
    for key, default in dst.items():
        if key not in src:
            continue
        value = src[key]
        if key == "bands":
            if isinstance(value, list):
                for band, given in zip(default, value):
                    if isinstance(given, dict):
                        _merge(band, given, ranges["bands"])
        elif isinstance(default, dict):
            if isinstance(value, dict):
                _merge(default, value, ranges.get(key, {}))
        elif isinstance(default, bool):
            if isinstance(value, bool):
                dst[key] = value
        elif isinstance(default, (int, float)):
            lo, hi = ranges[key]
            number = _number(value, lo, hi)
            if number is not None:
                dst[key] = number
        # 문자열(밴드 종류)은 바꾸지 않는다


def merge_fx(saved) -> dict:
    """기본값 위에 저장된 값 중 알려진 것만 덮는다. 범위 밖은 자르고, 틀린 값은 기본값."""
    fx = copy.deepcopy(FX_DEFAULTS)
    if isinstance(saved, dict):
        _merge(fx, saved, FX_RANGES)
    return fx


def neutral_fx() -> dict:
    """모든 효과를 끈 값(시험·비교용). 리미터만 기본값."""
    fx = copy.deepcopy(FX_DEFAULTS)
    fx["input_gain_db"] = 0.0
    for key in ("gate", "hpf", "comp", "delay", "reverb", "level", "voice_space", "duck"):
        fx[key]["on"] = False
    for band in fx["eq"]["bands"]:
        band["gain_db"] = 0.0
    fx["delay"]["mix"] = 0.0
    return fx


def migrate_from_settings(data) -> dict:
    """settings.json 내용에서 fx 를 만든다. 옛 파일(fx 없음)의 '울림'(echo_mix)은 리버브 양으로 옮긴다."""
    if isinstance(data, dict) and "fx" in data:
        return merge_fx(data["fx"])
    fx = merge_fx(None)
    if isinstance(data, dict):
        echo = _number(data.get("echo_mix"), 0.0, 1.0)
        if echo is not None:
            fx["reverb"]["mix"] = echo
            fx["delay"]["mix"] = 0.0
    return fx


def apply_preset(fx: dict, preset: dict) -> dict:
    """목소리 소리 칸(VOICE_PRESET_KEYS)만 preset 값으로 바꾼 새 dict."""
    out = copy.deepcopy(fx)
    for key in VOICE_PRESET_KEYS:
        if key in preset:
            out[key] = merge_fx({key: preset[key]})[key]
    return out
