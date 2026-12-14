import numpy as np
import pytest

from fxhelp import blocks, gain_at
from karaoke.fx import FilterBank, biquad_sos, eq_sos, voice_space_sos
from karaoke.fxparams import FX_DEFAULTS, neutral_fx


def test_peak_band_gain_at_center():
    sos = biquad_sos("peak", 1000, 6.0, 1.0)
    assert gain_at(sos, 1000) == pytest.approx(6.0, abs=0.3) and gain_at(sos, 100) == pytest.approx(0.0, abs=0.5)


def test_shelves_and_highpass():
    assert gain_at(biquad_sos("lowshelf", 120, 6.0), 40) == pytest.approx(6.0, abs=1.0)
    assert gain_at(biquad_sos("highshelf", 10000, -6.0), 18000) == pytest.approx(-6.0, abs=1.0)
    assert gain_at(biquad_sos("highpass", 80), 20) < -18
    assert gain_at(biquad_sos("highpass", 80), 1000) == pytest.approx(0, abs=0.3)


def test_zero_gain_is_identity():
    x = np.random.default_rng(0).standard_normal(4800).astype(np.float32)
    fb = FilterBank(5)
    fb.set(eq_sos(neutral_fx()))
    np.testing.assert_array_equal(np.concatenate([fb.process(b) for b in blocks(x)]), x)


def test_voice_space_cut():
    assert gain_at(voice_space_sos(FX_DEFAULTS), 2500) == pytest.approx(-3.0, abs=0.3)


def test_eq_change_has_no_click():
    t = np.arange(48000) / 48000
    x = (0.3 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
    fb = FilterBank(1)
    fb.set(biquad_sos("identity", 1000))
    out = []
    for i, b in enumerate(blocks(x)):
        if i == 50:
            fb.set(biquad_sos("peak", 1000, 12.0, 1.0))
        out.append(fb.process(b))
    y = np.concatenate(out)
    d2 = np.abs(np.diff(y, 2))
    assert d2[24000 - 960:24000 + 960].max() <= 3 * d2[-4800:].max()
