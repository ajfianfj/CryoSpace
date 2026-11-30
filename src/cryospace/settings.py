"""User settings (spec §6A/§6B): compression mode, per-item overrides, rebound margin.

Unreadable or invalid settings never stop CryoSpace: they fall back to the defaults.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MODES = ("faster", "smaller")
OVERRIDES = ("faster", "smaller", "never")


def default_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return base / "CryoSpace" / "settings.json"


@dataclass
class Settings:
    mode: str = "faster"
    overrides: dict[str, str] = field(default_factory=dict)
    rebound_margin: bool = True
    path: Path = field(default_factory=default_path, repr=False, compare=False)

    @staticmethod
    def load(path: Path | None = None) -> Settings:
        s = Settings(path=path or default_path())
        try:
            raw: Any = json.loads(s.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return s
        if not isinstance(raw, dict):
            return s
        if raw.get("mode") in MODES:
            s.mode = raw["mode"]
        overrides = raw.get("overrides")
        if isinstance(overrides, dict):
            s.overrides = {
                str(k): v for k, v in overrides.items() if isinstance(v, str) and v in OVERRIDES
            }
        if isinstance(raw.get("rebound_margin"), bool):
            s.rebound_margin = raw["rebound_margin"]
        return s

    def save(self) -> bool:
        data = {
            "mode": self.mode,
            "overrides": self.overrides,
            "rebound_margin": self.rebound_margin,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            return False
        return True

    def mode_for(self, key: str) -> str:
        """The mode for one game/program: "faster", "smaller" or "never"."""
        return self.overrides.get(key, self.mode)
