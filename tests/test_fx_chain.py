import numpy as np
import pytest

from fxhelp import db_to_gain, noise, rms_db, run_mixer, sine, timed_blocks
from karaoke.fx import loudness_gain
from karaoke.fxparams import merge_fx, neutral_fx
from karaoke.mixer import Mixer


def test_idle_send_zero_even_with_all_boosts():
    fx = merge_fx({"input_gain_db": 24, "comp": {"makeup_db": 24}, "eq": {"bands": [{"gain_db": 15}] * 4}})
    m = Mixer()
    m.set_fx(fx)
    _, send = run_mixer(m, noise(-53, seconds=3))
    assert np.all(send[-48000:] == 0.0)


def test_send_returns_to_exact_zero_after_singing():
    # 효과를 다 켜고 1초 부른 뒤 쉬면(마이크 잡음 -53 dB) 울림이 끝나고 보내는 소리가 정확히 0으로 돌아온다.
    # 20 Hz·Q 8 좁은 밴드는 꼬리가 10초 넘게 남으므로, 필터 꼬리를 비우지 않으면 0이 되지 않는다
    bands = [{"gain_db": 6.0}, {"freq": 20.0, "q": 8.0, "gain_db": 15.0}, {"gain_db": 6.0}, {"gain_db": 6.0}]
    fx = merge_fx({"eq": {"bands": bands}, "delay": {"mix": 0.3}, "reverb": {"mix": 0.4}})
    m = Mixer()
    m.set_fx(fx)
    mic = np.concatenate([sine(-10, f=300, seconds=1), noise(-53, seconds=6)])
    _, send = run_mixer(m, mic)
    assert np.abs(send[48000:52800]).max() > 1e-3 and np.all(send[-48000:] == 0.0)


def test_voice_space_eq_skips_covers():
    x = sine(-20, f=2500, seconds=1)
    fx = merge_fx({"voice_space": {"cut_db": -12.0}})
    for kind, expect in (("cover", 0.0), ("mr", -12.0)):
        m = Mixer()
        m.set_fx({**neutral_fx(), "voice_space": fx["voice_space"]})
        m.comp_ms = 0
        m.mr_send_vol = 1.0
        m.load(np.column_stack([x, x]), kind)
        m.mic_on = False
        m.play()
        _, send = run_mixer(m, np.zeros(len(x), np.float32))
        assert rms_db(send[-12000:]) - rms_db(x) == pytest.approx(expect, abs=0.5)


def test_ducking_starts_with_voice_in_send():
    # 보내는 소리에 목소리만 빼고(voice_vol=0) 반주만 남긴다. 목소리는 1.0초에 시작하고 박자 보정은 100 ms다.
    # 덕킹은 보내는 소리 시간축에서 목소리가 나타나는 1.0초에 시작해야 한다(±15 ms)
    fx = {**neutral_fx(), "duck": {"on": True, "amount_db": -12.0, "threshold_db": -40.0,
                                   "attack_ms": 1.0, "release_ms": 50.0}}
    m = Mixer()
    m.set_fx(fx)
    m.comp_ms = 100.0
    m.voice_vol = 0.0
    m.mr_send_vol = 1.0
    music = sine(-20, f=200, seconds=3)
    m.load(np.column_stack([music, music]), "mr")
    m.play()
    mic = np.concatenate([np.zeros(48000, np.float32), sine(-10, f=1000, seconds=2)])
    _, send = run_mixer(m, mic)
    win = np.array([rms_db(send[i:i + 480]) for i in range(0, len(send) - 480, 480)])
    start = 9600 // 480  # 박자 보정으로 반주가 0.1초 늦게 나오므로 0.2초부터 찾는다
    first = (start + int(np.argmax(win[start:] < -20 - 6))) * 480
    assert abs(first - 48000) <= 720


def test_loudness_gain_targets():
    loud = sine(-12, seconds=5)
    g, db = loudness_gain(np.column_stack([loud, loud]), -18.0)
    assert rms_db(loud * g) == pytest.approx(-18.0, abs=0.5) and db == pytest.approx(20 * np.log10(g), abs=1e-6)
    quiet = sine(-30, seconds=5)
    quiet[1000] = db_to_gain(-2.0)  # 키워야 하지만 최대 크기 -2 dB가 걸림
    g2, db2 = loudness_gain(np.column_stack([quiet, quiet]), -18.0)
    assert db2 == pytest.approx(1.0, abs=0.1)
    assert loudness_gain(np.zeros((48000, 2), np.float32), -18.0) == (1.0, 0.0)


def test_loudness_gain_ignores_silence():
    # 앞뒤 무음은 빼고 잰다: 무음을 붙여도 맞추는 양이 같다
    body = sine(-24, seconds=4)
    padded = np.concatenate([np.zeros(48000 * 5, np.float32), body, np.zeros(48000 * 3, np.float32)])
    _, db = loudness_gain(np.column_stack([body, body]), -18.0)
    _, db_padded = loudness_gain(np.column_stack([padded, padded]), -18.0)
    assert db == pytest.approx(6.0, abs=0.5) and db_padded == pytest.approx(db, abs=0.1)


def test_set_fx_applies_on_next_block():
    m = Mixer()
    m.set_fx(merge_fx({"comp": {"ratio": 7.0}}))
    assert m.fx["comp"]["ratio"] == 7.0
    m.process(np.zeros(480, np.float32))
    assert m.voice_fx.comp.ratio == 7.0


def test_chain_time_budget():
    m = Mixer()
    m.set_fx(merge_fx({"delay": {"mix": 0.3}, "reverb": {"mix": 0.4}}))
    m.load(np.column_stack([noise(-20, seconds=11)] * 2), "mr")
    m.play()
    times = timed_blocks(m, noise(-20, seconds=10))  # 블록마다 perf_counter
    assert np.mean(times) <= 0.002 and np.percentile(times, 99) <= 0.004
