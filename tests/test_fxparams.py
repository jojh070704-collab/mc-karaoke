from karaoke.fxparams import (BUILTIN_PRESETS, FX_DEFAULTS, VOICE_PRESET_KEYS, apply_preset, merge_fx,
                              migrate_from_settings, neutral_fx)


def test_merge_fills_and_clamps():
    fx = merge_fx({"comp": {"ratio": 99, "attack_ms": "x"}, "gate": {"threshold_db": float("nan")}, "모름": 1})
    assert fx["comp"]["ratio"] == 20.0 and fx["comp"]["attack_ms"] == 10.0
    assert fx["gate"]["threshold_db"] == -50.0 and "모름" not in fx and len(fx["eq"]["bands"]) == 4


def test_merge_none_gives_defaults():
    assert merge_fx(None) == FX_DEFAULTS


def test_merge_does_not_share_defaults():
    fx = merge_fx(None)
    fx["comp"]["ratio"] = 9.0
    fx["eq"]["bands"][0]["gain_db"] = 3.0
    assert FX_DEFAULTS["comp"]["ratio"] == 3.0 and FX_DEFAULTS["eq"]["bands"][0]["gain_db"] == 0.0


def test_migrate_old_settings():
    fx = migrate_from_settings({"echo_mix": 0.36, "gate_db": -45.0})
    assert fx["reverb"]["mix"] == 0.36 and fx["delay"]["mix"] == 0.0 and fx["gate"]["threshold_db"] == -50.0


def test_migrate_prefers_saved_fx():
    fx = migrate_from_settings({"echo_mix": 0.9, "fx": {"reverb": {"mix": 0.1}}})
    assert fx["reverb"]["mix"] == 0.1


def test_apply_preset_touches_voice_only():
    fx = merge_fx({"input_gain_db": 6.0, "gate": {"threshold_db": -60.0}, "duck": {"amount_db": -10.0}})
    out = apply_preset(fx, BUILTIN_PRESETS["라이브"])
    assert out["input_gain_db"] == 6.0 and out["gate"]["threshold_db"] == -60.0 and out["duck"]["amount_db"] == -10.0
    assert out["reverb"] == merge_fx({"reverb": BUILTIN_PRESETS["라이브"]["reverb"]})["reverb"]
    assert fx["reverb"] == FX_DEFAULTS["reverb"]  # 원래 dict 는 그대로


def test_builtin_presets_have_only_voice_keys():
    assert set(BUILTIN_PRESETS) == {"노래방", "깨끗하게", "라이브"}
    assert all(set(p) <= set(VOICE_PRESET_KEYS) for p in BUILTIN_PRESETS.values())


def test_neutral_turns_everything_off():
    fx = neutral_fx()
    assert fx["input_gain_db"] == 0.0
    for key in ("gate", "hpf", "comp", "delay", "reverb", "level", "voice_space", "duck"):
        assert fx[key]["on"] is False
    assert all(b["gain_db"] == 0.0 for b in fx["eq"]["bands"])
