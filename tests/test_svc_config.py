from pathlib import Path

import pytest

from karaoke.svc_config import (apply_karaoke, close_reminder, escape_value, is_minecraft_client,
                                read_state, restore, unescape_value)

LINES = ["# Simple Voice Chat client config v2.6.25+26.3", "config_version=1",
         "microphone=OpenAL Soft on \\uB9C8\\uC774\\uD06C(USB Advanced Audio Device)",
         "denoiser=true", "automatic_gain_control=true", "voice_activity_detection=true", "muted=true"]


def _write(p, lines):
    p.write_bytes(("\r\n".join(lines) + "\r\n").encode("latin-1"))
    return p


@pytest.fixture
def cfg(tmp_path):
    return _write(tmp_path / "v.properties", LINES)


@pytest.fixture
def cfg_without_vad(tmp_path):
    return _write(tmp_path / "v.properties", [l for l in LINES if not l.startswith("voice_activity")])


NO = lambda: False  # noqa: E731
YES = lambda: True  # noqa: E731


def test_apply_sets_four_keys(cfg, tmp_path):
    assert apply_karaoke(cfg, tmp_path / "b.json", "CABLE Output(VB-Audio Virtual Cable)", NO) == "applied"
    s = read_state(cfg, tmp_path / "b.json")
    assert s.microphone == "OpenAL Soft on CABLE Output(VB-Audio Virtual Cable)"
    assert (s.denoiser, s.agc, s.vad, s.karaoke) == ("false", "false", "false", True)


def test_apply_then_restore_is_byte_identical(cfg, tmp_path):
    before = cfg.read_bytes()
    apply_karaoke(cfg, tmp_path / "b.json", "CABLE Output(VB-Audio Virtual Cable)", NO)
    assert restore(cfg, tmp_path / "b.json", NO) == "restored"
    assert cfg.read_bytes() == before and not (tmp_path / "b.json").exists()


def test_apply_twice_keeps_original_backup(cfg, tmp_path):
    before = cfg.read_bytes()
    b = tmp_path / "b.json"
    apply_karaoke(cfg, b, "CABLE Output(X)", NO)
    assert apply_karaoke(cfg, b, "CABLE Output(X)", NO) == "already"
    restore(cfg, b, NO)
    assert cfg.read_bytes() == before


def test_game_running_blocks_changes(cfg, tmp_path):
    before = cfg.read_bytes()
    assert apply_karaoke(cfg, tmp_path / "b.json", "CABLE Output(X)", YES) == "game-running"
    assert restore(cfg, tmp_path / "b.json", YES) == "game-running"
    assert cfg.read_bytes() == before


def test_missing_key_added_then_removed(cfg_without_vad, tmp_path):
    before = cfg_without_vad.read_bytes()
    b = tmp_path / "b.json"
    apply_karaoke(cfg_without_vad, b, "CABLE Output(X)", NO)
    assert read_state(cfg_without_vad, b).vad == "false"
    restore(cfg_without_vad, b, NO)
    assert cfg_without_vad.read_bytes() == before


CABLE_MIC = "microphone=OpenAL Soft on CABLE Output(VB-Audio Virtual Cable)"


def test_cable_mic_without_backup_counts_as_karaoke(tmp_path):
    # 게임 안에서 직접 CABLE로 바꾼 경우: 백업은 없지만 노래방 설정이 켜진 것이다
    p = _write(tmp_path / "v.properties", [CABLE_MIC if l.startswith("microphone=") else l for l in LINES])
    s = read_state(p, tmp_path / "b.json")
    assert s.karaoke is True and s.has_backup is False
    assert close_reminder(s) == "steps"


def test_stale_backup_is_reapplied(cfg, tmp_path):
    # 노래방 설정 뒤 게임 안에서 원래대로 돌린 경우: 백업이 남아 있어도 다시 바꿀 수 있어야 한다
    before = cfg.read_bytes()
    b = tmp_path / "b.json"
    apply_karaoke(cfg, b, "CABLE Output(X)", NO)
    cfg.write_bytes(before)
    assert read_state(cfg, b).karaoke is False
    assert apply_karaoke(cfg, b, "CABLE Output(X)", NO) == "applied"
    assert read_state(cfg, b).karaoke is True
    restore(cfg, b, NO)
    assert cfg.read_bytes() == before


def test_close_reminder_cases(cfg, tmp_path):
    b = tmp_path / "b.json"
    assert close_reminder(read_state(cfg, b)) == "none"
    apply_karaoke(cfg, b, "CABLE Output(X)", NO)
    assert close_reminder(read_state(cfg, b)) == "restore"


def test_restore_without_backup(cfg, tmp_path):
    assert restore(cfg, tmp_path / "없음.json", NO) == "no-backup"


def test_missing_config_file(tmp_path):
    assert apply_karaoke(tmp_path / "x.properties", tmp_path / "b.json", "C", NO) == "missing-file"


def test_escape_roundtrip():
    assert escape_value("마이크(USB)") == "\\uB9C8\\uC774\\uD06C(USB)"
    assert unescape_value("\\uB9C8\\uC774\\uD06C(USB)") == "마이크(USB)"


def test_read_state_reports_muted(cfg, tmp_path):
    assert read_state(cfg, tmp_path / "b.json").muted is True


MC = Path(r"C:\Users\u\AppData\Roaming\.minecraft")


@pytest.mark.parametrize("cmd,expected", [
    (r'"C:\Java\javaw.exe" -Xmx4G net.fabricmc.loader.impl.launch.knot.KnotClient --gameDir C:\Users\u\AppData\Roaming\.minecraft', True),
    (r'"C:\Java\javaw.exe" net.fabricmc.loader.impl.launch.knot.KnotClient --gameDir "C:\Users\u\AppData\Roaming\.minecraft\"', True),
    (r'"C:\Java\javaw.exe" net.minecraft.client.main.Main --version 26.3', True),
    (r'"C:\Users\user\Documents\Codex\2026-10-24\new-chat-2\java11\bin\java.exe" -jar C:\...\MISSING_COLOR_2_RESET\paper-java11.jar nogui', False),
    (r'"C:\Java\java.exe" -jar some-tool.jar', False),
    # 다른 런처의 마크: 자기 폴더를 써서 기본 .minecraft 설정을 덮어쓰지 않는다
    (r'"C:\Users\u\AppData\Roaming\BuzzBuild\라온위버스-launcher\runtime\java\25\bin\java.exe" -Xmx4096M net.minecraft.client.main.Main --version 26.1.2 --gameDir C:\Users\u\AppData\Roaming\BuzzBuild\라온위버스-launcher\minecraft', False),
])
def test_is_minecraft_client(cmd, expected):
    assert is_minecraft_client(cmd, game_dir=MC) is expected
