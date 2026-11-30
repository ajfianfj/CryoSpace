"""How much space a Steam game needs, from the public Steam store API.

Only the app id is sent (no user data). Any failure returns ``None`` and the caller asks
the user to type the size instead.
"""

from __future__ import annotations

import json
import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cryospace import __version__

API = "https://store.steampowered.com/api/appdetails?appids={app_id}&l={lang}"
TIMEOUT = 15
UNITS = {"mb": 1_000_000, "gb": 1_000_000_000, "tb": 1_000_000_000_000}

_APP_URL = re.compile(r"(?:store\.steampowered\.com/app/|steam://\w+/)(\d+)", re.IGNORECASE)
_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([mgt])b?\s*$", re.IGNORECASE)
_STORAGE = re.compile(
    r"(?:Storage|Hard\s*Drive|Hard\s*Disk\s*Space|Disk\s*Space)\s*:?\s*(?:</strong>)?\s*"
    r"(\d+(?:[.,]\d+)?)\s*(MB|GB|TB)",
    re.IGNORECASE,
)


Opener = Callable[[str, float], Any]


@dataclass(frozen=True)
class StoreInfo:
    name_zh: str
    name_en: str
    bytes: int


def parse_app_id(text: str) -> int | None:
    text = text.strip()
    if text.isdigit():
        return int(text)
    m = _APP_URL.search(text)
    return int(m.group(1)) if m else None


def parse_size(text: str) -> int | None:
    """``"130G"``, ``"130 GB"``, ``"800MB"``, ``"1T"`` → bytes (decimal units)."""
    m = _SIZE.match(text)
    if not m:
        return None
    value = float(m.group(1)) * UNITS[m.group(2).lower() + "b"]
    return int(value) if value > 0 else None


def parse_storage(html: str) -> int | None:
    sizes = [
        int(float(num.replace(",", ".")) * UNITS[unit.lower()])
        for num, unit in _STORAGE.findall(html)
    ]
    return max(sizes) if sizes else None


def _default_opener(url: str, timeout: float) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": f"CryoSpace/{__version__}"})
    return urllib.request.urlopen(request, timeout=timeout)


def _app_data(app_id: int, lang: str, opener: Opener) -> dict[str, Any] | None:
    try:
        with opener(API.format(app_id=app_id, lang=lang), TIMEOUT) as response:
            raw = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    entry = raw.get(str(app_id)) if isinstance(raw, dict) else None
    if not isinstance(entry, dict) or not entry.get("success"):
        return None
    data = entry.get("data")
    return data if isinstance(data, dict) else None


def fetch_requirement(app_id: int, opener: Opener = _default_opener) -> StoreInfo | None:
    """Name and required disk space (the larger of minimum/recommended), or ``None``."""
    english = _app_data(app_id, "english", opener)
    if english is None:
        return None
    requirements = english.get("pc_requirements")
    if not isinstance(requirements, dict):
        return None
    html = " ".join(str(v) for v in requirements.values())
    size = parse_storage(html)
    if size is None:
        return None
    name_en = str(english.get("name") or app_id)
    chinese = _app_data(app_id, "schinese", opener)
    name_zh = str(chinese.get("name")) if chinese and chinese.get("name") else name_en
    return StoreInfo(name_zh=name_zh, name_en=name_en, bytes=size)
