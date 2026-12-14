"""소리 처리 부품: 노이즈 게이트, 에코, 리미터, 지연선.

입력과 출력은 모두 1차원 float32 모노 배열이다.
"""

from __future__ import annotations

import math

import numpy as np

SR = 48000
BLOCK = 480
FLOOR_DB = -120.0


def db_to_gain(db: float) -> float:
    return float(10.0 ** (db / 20.0))


def _to_db(value: float) -> float:
    if value <= 0.0:
        return FLOOR_DB
    return max(FLOOR_DB, 20.0 * math.log10(value))


def peak_db(x: np.ndarray) -> float:
    """가장 큰 절댓값을 dBFS로. 무음이면 -120."""
    if x.size == 0:
        return FLOOR_DB
    return _to_db(float(np.max(np.abs(x))))


def rms_db(x: np.ndarray) -> float:
    """RMS를 dBFS로. 무음이면 -120."""
    if x.size == 0:
        return FLOOR_DB
    return _to_db(math.sqrt(float(np.mean(np.square(x, dtype=np.float64)))))


class NoiseGate:
    """블록 RMS가 문턱을 넘으면 열고, 아래로 떨어지면 잠시 기다렸다가 서서히 닫는다.

    완전히 닫히면 출력은 정확히 0이다.
    """

    def __init__(self, threshold_db: float = -45.0, hold_ms: float = 150.0,
                 release_ms: float = 80.0, sr: int = SR):
        self.threshold_db = threshold_db
        self._hold = int(hold_ms * sr / 1000)
        self._release = max(1, int(release_ms * sr / 1000))
        self._gain = 0.0
        self._hold_left = 0
        self.is_open = False

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        n = len(x)
        if n == 0:
            return x.copy()
        if rms_db(x) > self.threshold_db:
            self.is_open = True
            self._hold_left = self._hold
            new_gain = 1.0
        elif self._hold_left > 0:
            self._hold_left -= n
            new_gain = self._gain
        else:
            new_gain = max(0.0, self._gain - n / self._release)
        old_gain = self._gain
        self._gain = new_gain
        if new_gain == 0.0:
            self.is_open = False
        if old_gain == new_gain:
            if new_gain >= 1.0:
                return x.copy()
            if new_gain == 0.0:
                return np.zeros(n, dtype=np.float32)
            return (x * np.float32(new_gain)).astype(np.float32)
        env = np.linspace(old_gain, new_gain, n, dtype=np.float32)
        return (x * env).astype(np.float32)


class Echo:
    """노래방식 되먹임 에코. 블록을 지연 길이 이하로 나눠 벡터로 계산한다."""

    def __init__(self, delay_ms: float = 120.0, feedback: float = 0.35,
                 mix: float = 0.25, sr: int = SR):
        self._delay = max(1, int(round(delay_ms * sr / 1000)))
        self.feedback = feedback
        self.mix = mix
        self._buf = np.zeros(self._delay, dtype=np.float32)
        self._pos = 0

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        out = np.empty_like(x)
        mix = np.float32(self.mix)
        fb = np.float32(self.feedback)
        i = 0
        while i < len(x):
            m = min(len(x) - i, self._delay - self._pos)
            seg = x[i:i + m]
            d = self._buf[self._pos:self._pos + m].copy()
            out[i:i + m] = seg + mix * d
            self._buf[self._pos:self._pos + m] = seg + fb * d
            self._pos = (self._pos + m) % self._delay
            i += m
        # 들리지 않을 만큼 작아진 꼬리는 0으로 비워서 무음이 정확히 0이 되게 한다.
        if self._buf.any() and float(np.max(np.abs(self._buf))) < 1e-5:
            self._buf.fill(0.0)
        return out


class Limiter:
    """천장을 넘지 않게 이득을 즉시 줄이고, 천천히 되돌린다."""

    def __init__(self, ceiling_db: float = -1.0, release_db_per_s: float = 20.0, sr: int = SR):
        self._ceiling = db_to_gain(ceiling_db)
        self._release_db_per_s = release_db_per_s
        self._sr = sr
        self._gain = 1.0
        self.reduction_db = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        n = len(x)
        if n == 0:
            return x.copy()
        peak = float(np.max(np.abs(x)))
        target = 1.0 if peak <= self._ceiling else self._ceiling / peak
        if target < self._gain:
            self._gain = target
        else:
            step = 10.0 ** (self._release_db_per_s * n / self._sr / 20.0)
            self._gain = min(target, self._gain * step)
        if self._gain >= 1.0:
            out = x.copy()
            self.reduction_db = 0.0
        else:
            out = (x * np.float32(self._gain)).astype(np.float32)
            self.reduction_db = -20.0 * math.log10(self._gain)
        np.clip(out, -self._ceiling, self._ceiling, out=out)
        return out


class DelayLine:
    """정해진 샘플 수만큼 늦춰 내보낸다. delay는 [0, max_delay]로 자른다."""

    def __init__(self, max_delay: int):
        self.max_delay = int(max_delay)
        self._hist = np.zeros(self.max_delay, dtype=np.float32)

    def process(self, x: np.ndarray, delay: int) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        delay = int(min(max(int(delay), 0), self.max_delay))
        if self.max_delay == 0:
            return x.copy()
        full = np.concatenate([self._hist, x])
        start = self.max_delay - delay
        out = full[start:start + len(x)].copy()
        self._hist = full[-self.max_delay:].copy()
        return out
