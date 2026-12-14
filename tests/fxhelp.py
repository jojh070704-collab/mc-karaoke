"""효과 시험용 도우미: 시험 신호 만들기, 블록 단위로 돌리기, 크기 재기."""

import time

import numpy as np
from scipy import signal

SR = 48000


def db_to_gain(db: float) -> float:
    return float(10.0 ** (db / 20.0))


def blocks(x, n=480):
    return [x[i:i + n] for i in range(0, len(x), n)]


def rms_db(x) -> float:
    x = np.asarray(x, dtype=np.float64)
    r = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
    return 20.0 * np.log10(max(r, 1e-12))


def sine(rms_db_value: float, f: float = 440.0, seconds: float = 1.0) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    amp = db_to_gain(rms_db_value) * np.sqrt(2.0)
    return (amp * np.sin(2 * np.pi * f * t)).astype(np.float32)


def noise(rms_db_value: float, seconds: float = 1.0, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(SR * seconds)) * db_to_gain(rms_db_value)).astype(np.float32)


def impulse(n: int) -> np.ndarray:
    x = np.zeros(n, dtype=np.float32)
    x[0] = 1.0
    return x


def run(fx, x) -> np.ndarray:
    return np.concatenate([fx.process(b) for b in blocks(x)])


def run2(fx, x, key) -> np.ndarray:
    return np.concatenate([fx.process(b, k) for b, k in zip(blocks(x), blocks(key))])


def run_mixer(m, mic):
    hp, send = zip(*[m.process(b) for b in blocks(mic)])
    return np.concatenate(hp), np.concatenate(send)


def timed_blocks(m, mic) -> list[float]:
    times = []
    for b in blocks(mic):
        t0 = time.perf_counter()
        m.process(b)
        times.append(time.perf_counter() - t0)
    return times


def gain_at(sos, f: float) -> float:
    """주파수 f 사인파를 sos 로 거른 뒤 크기 변화(dB). 뒤 0.5초만 잰다."""
    x = sine(-20.0, f, seconds=1.0).astype(np.float64)
    y = signal.sosfilt(sos, x)
    return rms_db(y[SR // 2:]) - rms_db(x[SR // 2:])
