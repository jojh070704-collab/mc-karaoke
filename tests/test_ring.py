import numpy as np
import pytest

from karaoke.ring import DriftRing


def test_fifo_order_when_balanced():
    # 목표치(480)만큼 0으로 미리 채워져 있으므로 출력은 480 샘플 늦게 그대로 나온다
    r = DriftRing(target=480)
    x = np.arange(1, 48001, dtype=np.float32)
    out = []
    for i in range(0, 48000, 480):
        r.write(x[i:i + 480])
        out.append(r.read(480))
    out = np.concatenate(out)
    assert np.all(out[:480] == 0)
    np.testing.assert_array_equal(out[480:], x[:-480])


def test_reset_keeps_newest_target_samples():
    # 읽는 쪽이 한동안 멈췄다가 다시 시작하면, 밀린 소리를 버리고 가장 최근 목표치만 남긴다
    r = DriftRing(target=480, prime=False)
    r.write(np.arange(1, 2001, dtype=np.float32))
    r.reset()
    assert r.fill == 480
    np.testing.assert_array_equal(r.read(480), np.arange(1521, 2001, dtype=np.float32))


def test_underrun_zero_fills_and_counts():
    r = DriftRing(prime=False)
    r.write(np.ones(100, np.float32))
    y = r.read(480)
    assert np.all(y[:100] == 1) and np.all(y[100:] == 0) and r.underruns == 1


def test_reprimes_after_underrun():
    r = DriftRing(target=1440, prime=False)
    r.write(np.ones(100, np.float32))
    r.read(480)  # 모자람 → 다시 목표치까지 채울 때까지 기다린다
    r.write(np.full(480, 2.0, np.float32))
    assert np.all(r.read(480) == 0) and r.fill == 480
    r.write(np.full(960, 2.0, np.float32))
    assert np.all(r.read(480) == 2.0)


@pytest.mark.parametrize("reader_faster", [True, False])
def test_100ppm_drift_never_underruns_or_overflows(reader_faster):
    r = DriftRing(target=1440)
    for tick in range(60000):  # 약 10분 분량: 보정이 실제로 여러 번 일어난다
        r.write(np.zeros(480 + (0 if reader_faster or tick % 21 else 1), np.float32))
        r.read(480 + (1 if reader_faster and tick % 21 == 0 else 0))
        assert 300 <= r.fill <= 2900
    assert r.underruns == 0 and r.overflows == 0


def test_small_target_slow_writer_never_underruns():
    # 마이크·헤드폰을 따로 열 때 쓰는 작은 목표치에서도 느린 쪽을 보정해야 한다
    r = DriftRing(target=960)
    for tick in range(60000):
        r.write(np.zeros(480, np.float32))
        r.read(480 + (1 if tick % 21 == 0 else 0))
    assert r.underruns == 0


def test_jitter_burst_never_underruns():
    # 가끔 읽기가 두 번 먼저 오고 쓰기가 두 번 뒤따라 와도(한 블록 흔들림) 비지 않아야 한다
    r = DriftRing(target=1440)
    block = np.zeros(480, np.float32)
    for tick in range(0, 20000, 2):
        if tick % 50 == 0:
            r.read(480); r.read(480); r.write(block); r.write(block)
        else:
            r.write(block); r.read(480); r.write(block); r.read(480)
    assert r.underruns == 0
