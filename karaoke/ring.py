"""가상 마이크(CABLE) 쪽 버퍼, 그리고 마이크·헤드폰을 따로 열 때의 마이크 버퍼.

쓰는 쪽과 읽는 쪽의 시계가 조금 달라서 버퍼 양이 천천히 늘거나 준다.
- 처음에 목표치만큼 0으로 채워 두어, 콜백 순서가 한 블록쯤 흔들려도 비지 않게 한다.
- 읽을 때 버퍼가 목표치보다 적으면 샘플 하나를 한 번 더 쓰고,
  목표치 + 읽는 양보다 많으면 하나를 버려서 목표치 근처에 머문다.
- 그래도 비면(모자람) 다시 목표치까지 찰 때까지 0을 내보낸다.
"""

from __future__ import annotations

import threading

import numpy as np


class DriftRing:
    def __init__(self, capacity: int = 48000, target: int = 1440, prime: bool = True):
        self.capacity = int(capacity)
        self.target = int(target)
        self._buf = np.zeros(self.capacity, dtype=np.float32)
        self._r = 0
        self._n = min(self.target, self.capacity) if prime else 0
        self._priming = False
        self.underruns = 0
        self.overflows = 0
        self._lock = threading.Lock()

    @property
    def fill(self) -> int:
        return self._n

    def write(self, x: np.ndarray) -> None:
        x = np.asarray(x, dtype=np.float32).reshape(-1)
        m = len(x)
        if m == 0:
            return
        with self._lock:
            if m >= self.capacity:
                self._buf[:] = x[-self.capacity:]
                self._r = 0
                self._n = self.capacity
                self.overflows += 1
                return
            free = self.capacity - self._n
            if m > free:
                drop = m - free
                self._r = (self._r + drop) % self.capacity
                self._n -= drop
                self.overflows += 1
            w = (self._r + self._n) % self.capacity
            first = min(m, self.capacity - w)
            self._buf[w:w + first] = x[:first]
            self._buf[:m - first] = x[first:]
            self._n += m

    def reset(self) -> None:
        """밀린 소리를 버리고 가장 최근 목표치만큼만 남긴다(읽는 쪽이 멈췄다 다시 시작할 때)."""
        with self._lock:
            if self._n > self.target:
                drop = self._n - self.target
                self._r = (self._r + drop) % self.capacity
                self._n = self.target
            if self._n >= self.target:
                self._priming = False

    def _take(self, k: int) -> np.ndarray:
        out = np.empty(k, dtype=np.float32)
        first = min(k, self.capacity - self._r)
        out[:first] = self._buf[self._r:self._r + first]
        out[first:] = self._buf[:k - first]
        self._r = (self._r + k) % self.capacity
        self._n -= k
        return out

    def read(self, n: int) -> np.ndarray:
        n = int(n)
        with self._lock:
            if self._priming:
                if self._n < self.target:
                    return np.zeros(n, dtype=np.float32)
                self._priming = False
            if self._n > self.target + n:
                self._r = (self._r + 1) % self.capacity
                self._n -= 1
            if n >= 2 and n <= self._n < self.target:
                got = self._take(n - 1)
                return np.concatenate([got, got[-1:]])
            if self._n >= n:
                return self._take(n)
            got = self._take(self._n)
            self.underruns += 1
            self._priming = self.target > 0
            out = np.zeros(n, dtype=np.float32)
            out[:len(got)] = got
            return out
