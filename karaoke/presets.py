"""효과 프리셋 저장소(presets.json, UTF-8).

- 프리셋은 목소리 소리 다섯 칸(VOICE_PRESET_KEYS)만 담는다.
- 기본 3개(노래방·깨끗하게·라이브)는 코드에 있고 덮어쓰거나 지울 수 없다.
- 파일이 없거나 깨졌으면 사용자 프리셋 0개로 시작한다. 쓰기는 임시 파일 + os.replace 로 한다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .fxparams import BUILTIN_PRESETS, VOICE_PRESET_KEYS, merge_fx


def _voice_part(fx: dict) -> dict:
    """목소리 소리 칸만, 범위를 맞춘 값으로 뽑는다(없는 칸은 기본값)."""
    merged = merge_fx({key: fx[key] for key in VOICE_PRESET_KEYS if key in fx})
    return {key: merged[key] for key in VOICE_PRESET_KEYS}


class PresetStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._user: dict[str, dict] = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            for name, preset in data.items():
                if isinstance(name, str) and name.strip() == name and name and name not in BUILTIN_PRESETS \
                        and isinstance(preset, dict):
                    self._user[name] = _voice_part(preset)

    def names(self) -> list[str]:
        """기본 3개 먼저, 그다음 사용자 프리셋(이름순)."""
        return list(BUILTIN_PRESETS) + sorted(self._user)

    def get(self, name: str) -> dict:
        """목소리 소리 다섯 칸 dict. 없는 이름이면 KeyError."""
        if name in BUILTIN_PRESETS:
            return _voice_part(BUILTIN_PRESETS[name])
        return _voice_part(self._user[name])

    def save(self, name: str, fx: dict) -> None:
        """목소리 소리 칸만 저장한다. 같은 이름은 덮어쓴다. 빈 이름·기본 이름이면 ValueError."""
        name = str(name).strip()
        if not name:
            raise ValueError("프리셋 이름이 비어 있어요")
        if name in BUILTIN_PRESETS:
            raise ValueError(f"'{name}'은(는) 기본 프리셋 이름이라 쓸 수 없어요")
        self._user[name] = _voice_part(fx)
        self._write()

    def delete(self, name: str) -> bool:
        """사용자 프리셋을 지운다. 기본 이름이거나 없는 이름이면 False."""
        if name in BUILTIN_PRESETS or name not in self._user:
            return False
        del self._user[name]
        self._write()
        return True

    def _write(self) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self._user, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
