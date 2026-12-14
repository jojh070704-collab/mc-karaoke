"""효과 DSP 부품. 모두 48 kHz float32 모노 블록(보통 480샘플)을 받아 같은 길이를 돌려준다.

- 계수나 시간 값이 바뀌면 다음 블록에서 옛 출력과 새 출력을 선형으로 섞어 넘겨 딸깍 소리를 막는다.
- 계산은 numpy·scipy 벡터 연산으로 해서 10 ms 블록 안에 넉넉히 끝낸다.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import signal

SR = 48000
IDENTITY = np.array([[1.0, 0.0, 0.0, 1.0, 0.0, 0.0]])


# ---------------------------------------------------------------- 필터
def biquad_sos(kind: str, freq: float, gain_db: float = 0.0, q: float = 0.707, sr: int = SR) -> np.ndarray:
    """RBJ Audio EQ Cookbook 2차 필터 한 칸. highpass 는 2차 Butterworth(12 dB/옥타브)."""
    if kind == "identity":
        return IDENTITY.copy()
    freq = float(min(max(freq, 1.0), sr * 0.49))
    if kind == "highpass":
        return signal.butter(2, freq, btype="highpass", fs=sr, output="sos")
    if abs(gain_db) < 1e-9:
        return IDENTITY.copy()
    a = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * freq / sr
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2.0 * max(q, 1e-3))
    if kind == "peak":
        b = (1 + alpha * a, -2 * cw, 1 - alpha * a)
        den = (1 + alpha / a, -2 * cw, 1 - alpha / a)
    elif kind in ("lowshelf", "highshelf"):
        sq = 2.0 * math.sqrt(a) * alpha
        if kind == "lowshelf":
            b = (a * ((a + 1) - (a - 1) * cw + sq), 2 * a * ((a - 1) - (a + 1) * cw), a * ((a + 1) - (a - 1) * cw - sq))
            den = ((a + 1) + (a - 1) * cw + sq, -2 * ((a - 1) + (a + 1) * cw), (a + 1) + (a - 1) * cw - sq)
        else:
            b = (a * ((a + 1) + (a - 1) * cw + sq), -2 * a * ((a - 1) + (a + 1) * cw), a * ((a + 1) + (a - 1) * cw - sq))
            den = ((a + 1) - (a - 1) * cw + sq, 2 * ((a - 1) - (a + 1) * cw), (a + 1) - (a - 1) * cw - sq)
    else:
        raise ValueError(f"모르는 필터 종류: {kind}")
    a0 = den[0]
    return np.array([[b[0] / a0, b[1] / a0, b[2] / a0, 1.0, den[1] / a0, den[2] / a0]])


def eq_sos(fx: dict) -> np.ndarray:
    """저음 컷 1칸 + EQ 4밴드 = (5, 6). 끈 칸은 identity."""
    hpf = fx["hpf"]
    rows = [biquad_sos("highpass", hpf["freq"]) if hpf["on"] else IDENTITY.copy()]
    for band in fx["eq"]["bands"]:
        if band["on"]:
            rows.append(biquad_sos(band["type"], band["freq"], band["gain_db"], band["q"]))
        else:
            rows.append(IDENTITY.copy())
    return np.vstack(rows)


def voice_space_sos(fx: dict) -> np.ndarray:
    """반주 '목소리 자리' EQ = (1, 6)."""
    vs = fx["voice_space"]
    if not vs["on"]:
        return IDENTITY.copy()
    return biquad_sos("peak", vs["freq"], vs["cut_db"], vs["q"])


def _db(value: float) -> float:
    return 20.0 * math.log10(value) if value > 0 else -120.0


def _rms_db(x: np.ndarray) -> float:
    if len(x) == 0:
        return -120.0
    return _db(math.sqrt(float(np.mean(np.square(x, dtype=np.float64)))))


def _gain(db: float) -> float:
    return 10.0 ** (db / 20.0)


# ---------------------------------------------------------------- 다이내믹
class GateFX:
    """키(입력 게인 전 마이크)의 블록 RMS 로 열고 닫는다. 깊이 -80 dB 이하면 완전히 닫혀 정확히 0."""

    def __init__(self, sr: int = SR):
        self.sr = sr
        self.on = True
        self.threshold_db = -50.0
        self._floor = 0.0
        self._attack = self._hold = self._release = 1
        self._gain = 0.0
        self._hold_left = 0
        self.is_open = False

    def configure(self, g: dict) -> None:
        self.on = bool(g["on"])
        self.threshold_db = float(g["threshold_db"])
        self._floor = 0.0 if g["depth_db"] <= -80.0 else _gain(g["depth_db"])
        self._attack = max(1, int(g["attack_ms"] * self.sr / 1000))
        self._hold = int(g["hold_ms"] * self.sr / 1000)
        self._release = max(1, int(g["release_ms"] * self.sr / 1000))

    def process(self, x: np.ndarray, key: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        n = len(x)
        if not self.on:
            self.is_open, self._gain = True, 1.0
            return x.copy()
        if _rms_db(np.asarray(key)) > self.threshold_db:
            target, self._hold_left, self.is_open = 1.0, self._hold, True
        elif self._hold_left > 0:
            self._hold_left -= n
            target = 1.0
        else:
            target, self.is_open = self._floor, False
        start = self._gain
        span = 1.0 - self._floor
        steps = np.arange(1, n + 1, dtype=np.float64)
        if target > start:
            env = np.minimum(start + steps * span / self._attack, target)
        elif target < start:
            env = np.maximum(start - steps * span / self._release, target)
        else:
            env = np.full(n, start)
        self._gain = float(env[-1]) if n else start
        if start == 1.0 and self._gain == 1.0:
            return x.copy()
        if start == 0.0 and self._gain == 0.0:
            return np.zeros(n, dtype=np.float32)
        return (x * env).astype(np.float32)


class Compressor:
    """1 ms(48샘플) 구간 피크로 감지, soft knee 곡선, dB 에서 attack/release 평활, 샘플 사이 선형 보간."""

    SEG = 48

    def __init__(self, sr: int = SR):
        self.sr = sr
        self.on = True
        self.threshold_db, self.ratio, self.knee_db = -24.0, 3.0, 6.0
        self._att = self._rel = 0.0
        self._makeup = 1.0
        self._g = 0.0  # 지금 줄이는 양(dB, 0 이하)
        self.gr_db = 0.0

    def configure(self, c: dict) -> None:
        self.on = bool(c["on"])
        self.threshold_db = float(c["threshold_db"])
        self.ratio = float(c["ratio"])
        self.knee_db = float(c["knee_db"])
        seg_ms = 1000.0 * self.SEG / self.sr
        self._att = math.exp(-seg_ms / max(c["attack_ms"], 0.01))
        self._rel = math.exp(-seg_ms / max(c["release_ms"], 0.01))
        self._makeup = _gain(c["makeup_db"])

    def _curve(self, level_db: np.ndarray) -> np.ndarray:
        over = level_db - self.threshold_db
        slope = 1.0 / self.ratio - 1.0
        k = self.knee_db
        if k <= 0:
            return slope * np.maximum(over, 0.0)
        out = np.where(2 * over < -k, 0.0, slope * over)
        mid = np.abs(2 * over) <= k
        out[mid] = slope * (over[mid] + k / 2) ** 2 / (2 * k)
        return out

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        n = len(x)
        if not self.on or n == 0:
            self.gr_db = 0.0
            return x.copy()
        m = -(-n // self.SEG)
        padded = np.zeros(m * self.SEG, dtype=np.float32)
        padded[:n] = np.abs(x)
        peaks = padded.reshape(m, self.SEG).max(axis=1).astype(np.float64)
        with np.errstate(divide="ignore"):
            level = np.where(peaks > 0, 20.0 * np.log10(peaks), -120.0)
        targets = self._curve(level)
        g = self._g
        smoothed = np.empty(m)
        for i, t in enumerate(targets):
            coef = self._att if t < g else self._rel
            g = t + (g - t) * coef
            smoothed[i] = g
        ends = np.minimum(np.arange(1, m + 1) * self.SEG, n) - 1
        env_db = np.interp(np.arange(n), np.concatenate(([-1], ends)), np.concatenate(([self._g], smoothed)))
        self._g = float(g)
        self.gr_db = -self._g
        return (x * (10.0 ** (env_db / 20.0)) * self._makeup).astype(np.float32)


class Ducker:
    """키(박자 보정 끝난 목소리) 블록 RMS 가 문턱 위면 반주를 amount_db 만큼 내린다."""

    def __init__(self, sr: int = SR):
        self.sr = sr
        self.on = True
        self.amount_db, self.threshold_db = -4.0, -40.0
        self._attack = self._release = 1.0
        self._g = 0.0
        self.gr_db = 0.0

    def configure(self, d: dict) -> None:
        self.on = bool(d["on"])
        self.amount_db = float(d["amount_db"])
        self.threshold_db = float(d["threshold_db"])
        self._attack = max(d["attack_ms"], 0.1) * self.sr / 1000
        self._release = max(d["release_ms"], 0.1) * self.sr / 1000

    def process(self, music: np.ndarray, key: np.ndarray) -> np.ndarray:
        music = np.asarray(music, dtype=np.float32)
        n = len(music)
        if not self.on or n == 0:
            self._g, self.gr_db = 0.0, 0.0
            return music.copy()
        target = self.amount_db if _rms_db(np.asarray(key)) > self.threshold_db else 0.0
        tau = self._attack if target < self._g else self._release
        new = target + (self._g - target) * math.exp(-n / tau)
        if abs(new) < 1e-4 and target == 0.0:
            new = 0.0
        start, self._g = self._g, new
        self.gr_db = -new
        if start == 0.0 and new == 0.0:
            return music.copy()
        env = 10.0 ** (np.linspace(start, new, n) / 20.0)
        return (music * env).astype(np.float32)


class SmoothLimiter:
    """샘플 단위 리미터: 필요한 이득을 5 ms 유지하고, release 속도로 천천히 되돌린다. 천장 아래는 그대로."""

    HOLD = 240

    def __init__(self, sr: int = SR):
        self.sr = sr
        self.ceil_db = -1.0
        self._ceil = _gain(-1.0)
        self._r = 20.0 / (50.0 * sr / 1000)
        self._g = 0.0
        self._hist = np.zeros(self.HOLD - 1)
        self.reduction_db = 0.0

    def configure(self, l: dict) -> None:
        self.ceil_db = float(l["ceiling_db"])
        self._ceil = _gain(self.ceil_db)
        self._r = 20.0 / (max(l["release_ms"], 1.0) * self.sr / 1000)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        n = len(x)
        if n == 0:
            return x.copy()
        mag = np.abs(x).astype(np.float64)
        with np.errstate(divide="ignore"):
            level = np.where(mag > 0, 20.0 * np.log10(np.maximum(mag, 1e-300)), -np.inf)
        req = np.minimum(0.0, self.ceil_db - level)
        full = np.concatenate([self._hist, req])
        held = np.lib.stride_tricks.sliding_window_view(full, self.HOLD).min(axis=1)
        self._hist = full[-(self.HOLD - 1):]
        idx = np.arange(n, dtype=np.float64)
        g = self._r * idx + np.minimum(self._g + self._r, np.minimum.accumulate(held - self._r * idx))
        g = np.minimum(g, 0.0)
        self._g = float(g[-1])
        self.reduction_db = float(-g.min())
        if self.reduction_db == 0.0:
            out = x.copy()
        else:
            out = (x * (10.0 ** (g / 20.0))).astype(np.float32)
        np.clip(out, -self._ceil, self._ceil, out=out)
        return out


class FilterBank:
    """섹션 수가 고정된 2차 필터 묶음. set() 뒤 다음 블록에서 옛/새 출력을 섞어 넘긴다.

    입력이 정확히 0이고 울림 꼬리(상태)가 1e-9 아래로 줄면 상태를 0으로 비워, 쉴 때 출력이 정확히 0이 되게 한다.
    """

    QUIET = 1e-9

    def __init__(self, n_sections: int):
        self.n = int(n_sections)
        self._sos = np.tile(IDENTITY, (self.n, 1))
        self._zi = np.zeros((self.n, 2))
        self._pending: np.ndarray | None = None

    def set(self, sos: np.ndarray) -> None:
        sos = np.asarray(sos, dtype=np.float64).reshape(self.n, 6)
        if self._pending is None and np.array_equal(sos, self._sos):
            return
        self._pending = sos

    def process(self, x: np.ndarray) -> np.ndarray:
        x64 = np.asarray(x, dtype=np.float64)
        new = self._pending
        if new is None:
            silent = not x64.any()
            if silent and not self._zi.any():
                return np.zeros(len(x64), dtype=np.float32)
            y, self._zi = signal.sosfilt(self._sos, x64, zi=self._zi)
            if silent and np.max(np.abs(self._zi)) < self.QUIET:
                self._zi = np.zeros_like(self._zi)
            return y.astype(np.float32)
        self._pending = None
        y_old, _ = signal.sosfilt(self._sos, x64, zi=self._zi)
        y_new, zi_new = signal.sosfilt(new, x64, zi=self._zi.copy())
        ramp = np.linspace(0.0, 1.0, len(x64))
        self._sos, self._zi = new, zi_new
        return (y_old * (1.0 - ramp) + y_new * ramp).astype(np.float32)


# ---------------------------------------------------------------- 시간 효과
def _ramp(n: int) -> np.ndarray:
    """블록 동안 0 → 1 로 가는 선형 비율(마지막 샘플이 1)."""
    return np.arange(1, n + 1, dtype=np.float64) / n


def _ring_get(buf: np.ndarray, start: int, n: int) -> np.ndarray:
    size = len(buf)
    start %= size
    end = start + n
    if end <= size:
        return buf[start:end].copy()
    return np.concatenate((buf[start:], buf[:end - size]))


def _ring_set(buf: np.ndarray, start: int, v: np.ndarray) -> None:
    size = len(buf)
    start %= size
    end = start + len(v)
    if end <= size:
        buf[start:end] = v
    else:
        k = size - start
        buf[start:] = v[:k]
        buf[:end - size] = v[k:]


class DelayFX:
    """피드백 딜레이(메아리). out = x + mix·d, 버퍼에는 x + feedback·d 를 쓴다.

    - 시간(20 ms 이상)이 블록보다 길어 블록을 한 번에 벡터로 계산한다. 더 긴 블록은 지연 길이 이하 조각으로 나눈다.
    - 시간이 바뀌면 그 블록에서 옛 탭과 새 탭을 선형으로 섞고, 양·피드백도 블록 동안 선형으로 옮긴다.
    - 꺼져 있거나 양이 0이면 원음을 정확히 그대로 돌려주고 버퍼를 비운다.
    - 앞으로 읽을 구간이 모두 1e-6 아래가 되면 버퍼를 0으로 비운다.
    """

    QUIET = 1e-6

    def __init__(self, max_ms: float = 1000.0, sr: int = SR):
        self.sr = sr
        self.max_ms = float(max_ms)
        self._buf = np.zeros(int(round(self.max_ms * sr / 1000)) + 1)
        self._pos = 0
        self._delay = self._target = self._samples(120.0)
        self._mix = self._mix_target = 0.0
        self._fb = self._fb_target = 0.0
        self._quiet = len(self._buf)  # 마지막으로 1e-6 이상을 쓴 뒤 지난 샘플 수
        self._empty = True  # 버퍼가 전부 0

    def _samples(self, ms: float) -> int:
        return int(round(min(max(float(ms), 1.0), self.max_ms) * self.sr / 1000))

    def configure(self, d: dict) -> None:
        self._target = self._samples(d["time_ms"])
        self._mix_target = float(d["mix"]) if d["on"] else 0.0
        self._fb_target = float(d["feedback"])

    def _settle(self) -> None:
        self._delay, self._mix, self._fb = self._target, self._mix_target, self._fb_target

    def _clear(self) -> None:
        self._buf[:] = 0.0
        self._quiet = len(self._buf)
        self._empty = True

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        n = len(x)
        if n == 0:
            return x.copy()
        if self._mix == 0.0 and self._mix_target == 0.0:
            if not self._empty:
                self._clear()
            self._settle()
            return x.copy()
        if self._empty and not np.any(x):
            self._settle()
            return x.copy()
        x64 = x.astype(np.float64)
        r = _ramp(n)
        mix = self._mix + (self._mix_target - self._mix) * r
        fb = self._fb + (self._fb_target - self._fb) * r
        d0, d1 = self._delay, self._target
        taps = np.empty(n)
        step = min(d0, d1)
        for s in range(0, n, step):
            e = min(n, s + step)
            m = e - s
            tap = _ring_get(self._buf, self._pos - d0, m)
            if d1 != d0:
                tap += (_ring_get(self._buf, self._pos - d1, m) - tap) * r[s:e]
            w = x64[s:e] + fb[s:e] * tap
            _ring_set(self._buf, self._pos, w)
            self._pos = (self._pos + m) % len(self._buf)
            big = np.flatnonzero(np.abs(w) >= self.QUIET)
            self._quiet = m - 1 - int(big[-1]) if big.size else self._quiet + m
            taps[s:e] = tap
        self._empty = False
        self._settle()
        if self._quiet >= self._delay:
            self._clear()
        return (x64 + mix * taps).astype(np.float32)


_COMB_TUNING = (1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617)
_ALLPASS_TUNING = (556, 441, 341, 225)


def _comb_power_gain(f: float, d: float) -> float:
    """저역 통과 피드백 콤(피드백 f, 감쇠 d)의 흰 소음 전력 이득.

    지연이 길면 고리 위상이 빨리 돌아 평균 1/(1-|F|²) 로 근사된다. F = f(1-d)/(1-d·z⁻¹).
    """
    k = (f * (1.0 - d)) ** 2
    c = 1.0 + d * d - k
    return 1.0 + k / math.sqrt(c * c - 4.0 * d * d)


class Reverb:
    """Freeverb 식 모노 리버브: 시작 지연 → 저역 통과 피드백 콤 8개(병렬) → 올패스 4개(직렬, g = 0.5).

    - 피드백 = 0.7 + 0.28·size, 콤 안 저역 감쇠 = 0.4·damping. 지연 길이는 Freeverb 값 × 48000/44100.
    - 출력 = x + mix·wet. wet 은 흰 소음에서 원음과 같은 크기가 되게 맞춘다(크기·감쇠를 바꿔도 양의 뜻이 같다).
    - 올패스는 진짜 올패스(v = x + g·버퍼, y = 버퍼 - g·v)라 크기를 바꾸지 않는다.
    - 양·크기 보정은 블록 동안 선형으로 옮기고, 시작 지연이 바뀌면 옛 탭과 새 탭을 섞는다.
    - 꺼져 있거나 양이 0이면 원음을 정확히 그대로 돌려주고 속을 비운다. 속이 모두 1e-6 아래면 0으로 비운다.
    """

    QUIET = 1e-6
    G = 0.5
    MAX_PRE_MS = 200.0

    def __init__(self, sr: int = SR):
        self.sr = sr
        scale = sr / 44100.0
        self._clen = np.array([int(round(t * scale)) for t in _COMB_TUNING], dtype=np.int64)
        self._rows = np.arange(len(self._clen))[:, None]
        self._cbuf = np.zeros((len(self._clen), int(self._clen.max())))
        self._cpos = np.zeros(len(self._clen), dtype=np.int64)
        self._fs = np.zeros(len(self._clen))  # 콤 안 저역 통과의 마지막 출력
        self._alen = [int(round(t * scale)) for t in _ALLPASS_TUNING]
        self._abuf = [np.zeros(n) for n in self._alen]
        self._apos = [0] * len(self._alen)
        self._pre_max = int(round(self.MAX_PRE_MS * sr / 1000))
        self._pre = np.zeros(self._pre_max)
        self._pre_d = self._pre_target = int(round(20.0 * sr / 1000))
        self._f, self._d = 0.84, 0.2
        self._amt = self._amt_target = 0.0
        self._idle = True  # 속이 전부 0

    def configure(self, r: dict) -> None:
        self._f = 0.7 + 0.28 * float(r["size"])
        self._d = 0.4 * float(r["damping"])
        norm = 1.0 / math.sqrt(len(self._clen) * _comb_power_gain(self._f, self._d))
        self._amt_target = float(r["mix"]) * norm if r["on"] else 0.0
        pre_ms = min(max(float(r["predelay_ms"]), 0.0), self.MAX_PRE_MS)
        self._pre_target = int(round(pre_ms * self.sr / 1000))

    def _clear(self) -> None:
        self._cbuf[:] = 0.0
        self._fs[:] = 0.0
        for b in self._abuf:
            b[:] = 0.0
        self._pre[:] = 0.0
        self._idle = True

    def _predelay(self, x64: np.ndarray, r: np.ndarray) -> np.ndarray:
        n, m = len(x64), self._pre_max
        full = np.concatenate((self._pre, x64))
        d0, d1 = self._pre_d, self._pre_target
        out = full[m - d0:m - d0 + n].copy()
        if d1 != d0:
            out += (full[m - d1:m - d1 + n] - out) * r
            self._pre_d = d1
        self._pre = full[n:]
        return out

    def _combs(self, inp: np.ndarray) -> np.ndarray:
        n = len(inp)
        out = np.empty(n)
        b, a = [1.0 - self._d], [1.0, -self._d]
        step = int(self._clen.min())
        for s in range(0, n, step):
            e = min(n, s + step)
            idx = (self._cpos[:, None] + np.arange(e - s)[None, :]) % self._clen[:, None]
            rd = self._cbuf[self._rows, idx]
            fs, _ = signal.lfilter(b, a, rd, axis=1, zi=(self._d * self._fs)[:, None])
            self._fs = fs[:, -1].copy()
            self._cbuf[self._rows, idx] = inp[s:e][None, :] + self._f * fs
            self._cpos = (self._cpos + (e - s)) % self._clen
            out[s:e] = rd.sum(axis=0)
        return out

    def _allpass(self, j: int, x: np.ndarray) -> np.ndarray:
        size, buf, p = self._alen[j], self._abuf[j], self._apos[j]
        n = len(x)
        y = np.empty(n)
        for s in range(0, n, size):
            e = min(n, s + size)
            bo = _ring_get(buf, p, e - s)
            v = x[s:e] + self.G * bo
            y[s:e] = bo - self.G * v
            _ring_set(buf, p, v)
            p = (p + (e - s)) % size
        self._apos[j] = p
        return y

    def _state_quiet(self) -> bool:
        q = self.QUIET
        if np.max(np.abs(self._cbuf)) >= q or np.max(np.abs(self._fs)) >= q:
            return False
        if any(np.max(np.abs(b)) >= q for b in self._abuf):
            return False
        d = max(self._pre_d, self._pre_target)
        return d == 0 or np.max(np.abs(self._pre[self._pre_max - d:])) < q

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        n = len(x)
        if n == 0:
            return x.copy()
        if self._amt == 0.0 and self._amt_target == 0.0:
            if not self._idle:
                self._clear()
            self._pre_d = self._pre_target
            return x.copy()
        if self._idle and not np.any(x):
            self._amt, self._pre_d = self._amt_target, self._pre_target
            return x.copy()
        self._idle = False
        x64 = x.astype(np.float64)
        r = _ramp(n)
        wet = self._combs(self._predelay(x64, r))
        for j in range(len(self._alen)):
            wet = self._allpass(j, wet)
        amt = self._amt + (self._amt_target - self._amt) * r
        self._amt = self._amt_target
        y = x64 + amt * wet
        if np.max(np.abs(x64)) < self.QUIET and self._state_quiet():
            self._clear()
        return y.astype(np.float32)


# ---------------------------------------------------------------- 사슬
class VoiceChain:
    """목소리 사슬: 입력 게인 → 게이트(키 = 게인 전 마이크) → 저음 컷·EQ → 컴프레서 → 딜레이 → 리버브."""

    def __init__(self, sr: int = SR):
        self.gate = GateFX(sr)
        self.filters = FilterBank(5)
        self.comp = Compressor(sr)
        self.delay = DelayFX(sr=sr)
        self.reverb = Reverb(sr)
        self._gain = self._gain_target = 1.0
        self.gate_open = False
        self.comp_gr_db = 0.0

    def configure(self, fx: dict, eq: np.ndarray | None = None) -> None:
        """eq 에 미리 계산한 eq_sos(fx) 를 주면 그대로 쓴다(계수 계산을 화면 스레드에서 하려고)."""
        self._gain_target = _gain(fx["input_gain_db"])
        self.gate.configure(fx["gate"])
        self.filters.set(eq_sos(fx) if eq is None else eq)
        self.comp.configure(fx["comp"])
        self.delay.configure(fx["delay"])
        self.reverb.configure(fx["reverb"])

    def process(self, mic: np.ndarray) -> np.ndarray:
        mic = np.asarray(mic, dtype=np.float32)
        g0, g1 = self._gain, self._gain_target
        if g0 == g1:
            x = mic * np.float32(g0)
        else:
            x = (mic * (g0 + (g1 - g0) * _ramp(len(mic)))).astype(np.float32)
            self._gain = g1
        x = self.gate.process(x, mic)
        x = self.filters.process(x)
        x = self.comp.process(x)
        x = self.delay.process(x)
        x = self.reverb.process(x)
        self.gate_open = self.gate.is_open
        self.comp_gr_db = self.comp.gr_db
        return x


class MusicChain:
    """반주 사슬(보내는 소리만): '목소리 자리' EQ(MR·유튜브만) → (박자 보정) → 덕킹(키 = 박자 보정 끝난 목소리)."""

    def __init__(self, sr: int = SR):
        self.space = FilterBank(1)
        self.ducker = Ducker(sr)
        self.duck_gr_db = 0.0

    def configure(self, fx: dict, space: np.ndarray | None = None) -> None:
        """space 에 미리 계산한 voice_space_sos(fx) 를 주면 그대로 쓴다."""
        self.space.set(voice_space_sos(fx) if space is None else space)
        self.ducker.configure(fx["duck"])

    def eq(self, music: np.ndarray, apply: bool) -> np.ndarray:
        out = self.space.process(music)  # 걸지 않을 때도 돌려 상태를 이어 간다
        return out if apply else np.asarray(music, dtype=np.float32).copy()

    def duck(self, music: np.ndarray, key: np.ndarray) -> np.ndarray:
        out = self.ducker.process(music, key)
        self.duck_gr_db = self.ducker.gr_db
        return out


# ---------------------------------------------------------------- 곡 크기
def loudness_gain(song: np.ndarray, target_db: float, sr: int = SR) -> tuple[float, float]:
    """곡을 목표 크기로 맞출 (배율, dB).

    - 잰 크기: 모노로 섞은 곡의 0.1초 RMS 중 -50 dB 보다 큰 구간만 모은 평균(앞뒤 무음은 빠진다).
    - 줄이기는 최대 -24 dB, 키우기는 최대 +12 dB. 키울 때는 최대 크기(두 채널 중 큰 쪽)가 -1 dB 를 넘지 않게 한다.
    - 잴 소리가 없으면 (1.0, 0.0).
    """
    song = np.asarray(song, dtype=np.float32)
    mono = song.mean(axis=1) if song.ndim == 2 else song
    win = sr // 10
    count = len(mono) // win
    if count == 0:
        return 1.0, 0.0
    frames = mono[:count * win].reshape(count, win)
    power = np.einsum("ij,ij->i", frames, frames).astype(np.float64) / win
    loud = power > 10.0 ** (-50.0 / 10.0)
    if not loud.any():
        return 1.0, 0.0
    level_db = 10.0 * math.log10(float(np.mean(power[loud])))
    db = min(max(float(target_db) - level_db, -24.0), 12.0)
    if db > 0.0:
        peak = max(float(song.max()), -float(song.min()))
        db = max(0.0, min(db, -1.0 - _db(peak)))
    return _gain(db), db
