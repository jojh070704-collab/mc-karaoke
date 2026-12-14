import numpy as np
import pytest

from fxhelp import db_to_gain, noise, rms_db, run, run2, sine
from karaoke.fx import Compressor, Ducker, GateFX, SmoothLimiter
from karaoke.fxparams import FX_DEFAULTS


def test_gate_uses_key_not_gained_signal():
    # 입력 게인을 +24 dB 올려도, 판단은 게인 전 마이크(키)로 한다 → 문턱 아래면 정확히 0
    g = GateFX()
    g.configure(FX_DEFAULTS["gate"])
    key = noise(-55)
    x = key * db_to_gain(24)
    assert np.all(run2(g, x, key)[-24000:] == 0)


def test_gate_passes_signal_above_threshold():
    g = GateFX()
    g.configure(FX_DEFAULTS["gate"])
    s = sine(-20)
    np.testing.assert_allclose(run2(g, s, s)[4800:], s[4800:], atol=1e-6)


def test_gate_depth_leaves_floor():
    g = GateFX()
    g.configure({**FX_DEFAULTS["gate"], "depth_db": -20.0})
    key = noise(-60)
    x = noise(-30)
    assert rms_db(run2(g, x, key)[-24000:]) == pytest.approx(-50.0, abs=0.5)


def test_compressor_ratio():
    # RMS -6 dB 사인(피크 -3 dB) → 피크가 문턱 -24 위로 21 dB → 21·(1-1/3) = 14 dB 줄임 → RMS 약 -20 dB
    c = Compressor()
    c.configure({**FX_DEFAULTS["comp"], "knee_db": 0.0, "makeup_db": 0.0})
    y = run(c, sine(-6))
    assert rms_db(y[-24000:]) == pytest.approx(-20.0, abs=1.0) and c.ratio == 3.0 and c.gr_db > 10


def test_compressor_off_is_identity():
    c = Compressor()
    c.configure({**FX_DEFAULTS["comp"], "on": False})
    x = noise(-10)
    np.testing.assert_array_equal(run(c, x), x)


def test_ducker_lowers_music_while_voice():
    d = Ducker()
    d.configure(FX_DEFAULTS["duck"])
    m = sine(-20, f=200)
    v = sine(-20, f=1000)
    assert rms_db(run2(d, m, v)[-12000:]) == pytest.approx(rms_db(m) - 4, abs=0.5)
    d2 = Ducker()
    d2.configure(FX_DEFAULTS["duck"])
    assert rms_db(run2(d2, m, np.zeros_like(v))[-12000:]) == pytest.approx(rms_db(m), abs=0.3)


def test_limiter_ceiling_and_transparency():
    lim = SmoothLimiter()
    lim.configure(FX_DEFAULTS["limiter"])
    loud = noise(+6)
    assert np.max(np.abs(run(lim, loud))) <= db_to_gain(-1) + 1e-6
    lim2 = SmoothLimiter()
    lim2.configure(FX_DEFAULTS["limiter"])
    q = sine(-10)
    np.testing.assert_array_equal(run(lim2, q), q)


def test_limiter_has_no_block_steps():
    # 처음 소리가 들어오는 순간은 미리 보기 없이 즉시 누르므로 첫 블록은 빼고 잰다
    lim = SmoothLimiter()
    lim.configure(FX_DEFAULTS["limiter"])
    x = sine(+3, f=200)
    y = run(lim, x)
    mask = np.abs(x) > 0.5
    mask[:480] = False
    g = np.abs(y[mask]) / np.abs(x[mask])
    assert np.max(np.abs(np.diff(g))) < 0.02 and lim.reduction_db > 3
