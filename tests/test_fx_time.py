import numpy as np
import pytest

from fxhelp import blocks, impulse, noise, rms_db, run
from karaoke.fx import DelayFX, Reverb
from karaoke.fxparams import FX_DEFAULTS


def test_delay_repeats():
    d = DelayFX()
    d.configure({"on": True, "time_ms": 120.0, "feedback": 0.35, "mix": 0.25})
    y = run(d, impulse(48000))
    assert y[5760] == pytest.approx(0.25) and y[11520] == pytest.approx(0.25 * 0.35)


def test_delay_mix_zero_is_identity():
    d = DelayFX()
    d.configure(FX_DEFAULTS["delay"])  # 기본 양 0
    x = noise(-20)
    np.testing.assert_array_equal(run(d, x), x)


def test_delay_time_change_has_no_click():
    t = np.arange(96000) / 48000
    x = (0.3 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
    d = DelayFX()
    d.configure({"on": True, "time_ms": 120.0, "feedback": 0.3, "mix": 0.5})
    out = []
    for i, b in enumerate(blocks(x)):
        if i == 100:
            d.configure({"on": True, "time_ms": 300.0, "feedback": 0.3, "mix": 0.5})
        out.append(d.process(b))
    d2 = np.abs(np.diff(np.concatenate(out), 2))
    assert d2[48000 - 960:48000 + 960].max() <= 3 * d2[90000:].max()


def test_reverb_tail_then_exact_zero():
    r = Reverb()
    r.configure(FX_DEFAULTS["reverb"])
    y = run(r, impulse(48000 * 10))
    assert np.abs(y[4800:48000]).max() > 1e-4 and np.all(y[-4800:] == 0)


def test_reverb_mix_zero_is_identity():
    r = Reverb()
    r.configure({**FX_DEFAULTS["reverb"], "mix": 0.0})
    x = noise(-20)
    np.testing.assert_array_equal(run(r, x), x)


@pytest.mark.parametrize("size,damping", [(0.0, 0.5), (0.5, 0.5), (1.0, 0.0), (1.0, 1.0)])
def test_reverb_wet_matches_dry_level_for_noise(size, damping):
    # 양 100% 면 흰 소음에서 울림이 원음과 같은 크기 — 크기·감쇠를 바꿔도 '양'의 뜻이 같다
    r = Reverb()
    r.configure({"on": True, "mix": 1.0, "size": size, "damping": damping, "predelay_ms": 20.0})
    x = noise(-20, seconds=6)
    wet = run(r, x).astype(np.float64) - x
    assert rms_db(wet[-48000:]) == pytest.approx(-20.0, abs=1.5)
