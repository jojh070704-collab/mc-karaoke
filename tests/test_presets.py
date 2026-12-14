import json

import pytest

from karaoke.fxparams import FX_DEFAULTS, merge_fx
from karaoke.presets import PresetStore

BUILTIN = ["노래방", "깨끗하게", "라이브"]


def test_save_get_delete(tmp_path):
    st = PresetStore(tmp_path / "p.json")
    fx = merge_fx({"comp": {"ratio": 6.0}, "duck": {"amount_db": -9}})
    st.save("내 목소리", fx)
    assert st.names()[:3] == BUILTIN and "내 목소리" in st.names()
    assert st.get("내 목소리")["comp"]["ratio"] == 6.0 and "duck" not in st.get("내 목소리")
    assert PresetStore(tmp_path / "p.json").get("내 목소리")["comp"]["ratio"] == 6.0
    assert st.delete("내 목소리") and "내 목소리" not in st.names()


def test_save_same_name_overwrites(tmp_path):
    st = PresetStore(tmp_path / "p.json")
    st.save("내 목소리", merge_fx({"comp": {"ratio": 6.0}}))
    st.save("내 목소리", merge_fx({"comp": {"ratio": 9.0}}))
    assert st.names().count("내 목소리") == 1 and st.get("내 목소리")["comp"]["ratio"] == 9.0
    saved = json.loads((tmp_path / "p.json").read_text(encoding="utf-8"))
    assert list(saved) == ["내 목소리"]


def test_cannot_delete_builtin(tmp_path):
    st = PresetStore(tmp_path / "p.json")
    assert st.delete("노래방") is False
    with pytest.raises(ValueError):
        st.save("라이브", FX_DEFAULTS)


def test_corrupt_presets_file(tmp_path):
    (tmp_path / "p.json").write_text("{깨짐", encoding="utf-8")
    assert PresetStore(tmp_path / "p.json").names() == BUILTIN
