import numpy as np
import pytest

from karaoke.dsp import DelayLine, Echo, Limiter, NoiseGate, db_to_gain


def blocks(x, n=480):
    return [x[i:i + n] for i in range(0, len(x), n)]


def test_gate_closed_outputs_exact_zero():
    rng = np.random.default_rng(0)
    noise = (rng.standard_normal(48000) * db_to_gain(-70)).astype(np.float32)
    g = NoiseGate(threshold_db=-45)
    out = np.concatenate([g.process(b) for b in blocks(noise)])
    assert np.all(out[-24000:] == 0.0)


def test_gate_passes_loud_signal_unchanged():
    t = np.arange(48000) / 48000
    sine = (0.1 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)  # -20 dBFS
    g = NoiseGate(threshold_db=-45)
    outs = [g.process(b) for b in blocks(sine)]
    np.testing.assert_allclose(np.concatenate(outs[2:]), np.concatenate(blocks(sine)[2:]), atol=1e-7)


def test_echo_repeats_after_delay():
    x = np.zeros(48000, np.float32)
    x[0] = 1.0
    e = Echo(delay_ms=120, feedback=0.35, mix=0.25)
    out = np.concatenate([e.process(b) for b in blocks(x)])
    assert out[0] == pytest.approx(1.0)
    assert out[5760] == pytest.approx(0.25)
    assert out[11520] == pytest.approx(0.25 * 0.35)


def test_echo_tail_flushes_to_exact_zero():
    x = np.zeros(48000 * 4, np.float32)
    x[0] = 1.0
    e = Echo()
    out = np.concatenate([e.process(b) for b in blocks(x)])
    assert np.all(out[-4800:] == 0.0)


def test_echo_mix_zero_is_identity():
    x = np.random.default_rng(1).standard_normal(4800).astype(np.float32) * 0.1
    e = Echo(mix=0.0)
    np.testing.assert_array_equal(np.concatenate([e.process(b) for b in blocks(x)]), x)


def test_limiter_never_exceeds_ceiling():
    x = np.random.default_rng(2).standard_normal(48000).astype(np.float32) * 3.0
    lim = Limiter(ceiling_db=-1.0)
    out = np.concatenate([lim.process(b) for b in blocks(x)])
    assert np.max(np.abs(out)) <= db_to_gain(-1.0) + 1e-6


def test_limiter_transparent_when_quiet():
    x = (0.5 * np.sin(np.arange(4800) / 10)).astype(np.float32)
    lim = Limiter()
    np.testing.assert_array_equal(np.concatenate([lim.process(b) for b in blocks(x)]), x)


def test_delayline_delays_exactly():
    x = np.arange(1, 4801, dtype=np.float32)
    d = DelayLine(max_delay=14400)
    out = np.concatenate([d.process(b, 1234) for b in blocks(x)])
    assert np.all(out[:1234] == 0) and np.array_equal(out[1234:], x[:4800 - 1234])
