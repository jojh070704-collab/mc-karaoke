from karaoke.settings import default_settings, load_settings, save_settings


def test_settings_roundtrip(tmp_path):
    s = default_settings()
    s.voice_vol = 1.3
    s.comp_ms = 42.0
    save_settings(tmp_path / "s.json", s)
    assert load_settings(tmp_path / "s.json") == s


def test_live_fields_roundtrip(tmp_path):
    s = default_settings()
    s.live_comp_ms = -12.0
    s.browser = "msedge.exe"
    save_settings(tmp_path / "s.json", s)
    assert load_settings(tmp_path / "s.json") == s


def test_fx_roundtrip_and_old_file(tmp_path):
    s = default_settings()
    s.fx["comp"]["ratio"] = 5.0
    save_settings(tmp_path / "s.json", s)
    assert load_settings(tmp_path / "s.json").fx["comp"]["ratio"] == 5.0
    (tmp_path / "o.json").write_text('{"echo_mix": 0.36, "gate_db": -45}', encoding="utf-8")
    assert load_settings(tmp_path / "o.json").fx["reverb"]["mix"] == 0.36


def test_corrupt_settings_gives_defaults(tmp_path):
    (tmp_path / "s.json").write_text("{깨짐", encoding="utf-8")
    assert load_settings(tmp_path / "s.json") == default_settings()


def test_partial_settings_merge_defaults(tmp_path):
    (tmp_path / "s.json").write_text('{"voice_vol": 0.5, "모르는키": 1}', encoding="utf-8")
    s = load_settings(tmp_path / "s.json")
    assert s.voice_vol == 0.5 and s.mr_send_vol == 0.6
