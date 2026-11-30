import json
from pathlib import Path
from urllib.error import URLError

import pytest

from cryospace import store

FIXTURES = Path(__file__).parent / "fixtures"
GB = 1_000_000_000


@pytest.mark.parametrize(
    ("text", "app_id"),
    [
        ("2358720", 2358720),
        ("https://store.steampowered.com/app/2358720/_/", 2358720),
        ("store.steampowered.com/app/2358720", 2358720),
        ("steam://store/2358720", 2358720),
        ("steam://run/2358720", 2358720),
        ("  2358720 \n", 2358720),
        ("130G", None),
        ("hello", None),
        ("", None),
    ],
)
def test_parse_app_id(text: str, app_id: int | None) -> None:
    assert store.parse_app_id(text) == app_id


@pytest.mark.parametrize(
    ("text", "size"),
    [
        ("130G", 130 * GB),
        ("130 GB", 130 * GB),
        ("12.5g", 12_500_000_000),
        ("800MB", 800_000_000),
        ("1T", 1_000 * GB),
        ("2358720", None),
        ("abc", None),
        ("0G", None),
    ],
)
def test_parse_size(text: str, size: int | None) -> None:
    assert store.parse_size(text) == size


@pytest.mark.parametrize(
    ("html", "size"),
    [
        ("<li><strong>Storage:</strong> 130 GB available space</li>", 130 * GB),
        ("<li><strong>Hard Drive:</strong> 500 MB available space</li>", 500_000_000),
        ("<li><strong>Hard Disk Space:</strong> 1.5 GB</li>", 1_500_000_000),
        ("<li><strong>Disk Space:</strong> 2 TB</li>", 2_000 * GB),
        ("<li>Memory: 16 GB RAM</li><li>Graphics: GTX 1060 6GB</li>", None),
        ("", None),
    ],
)
def test_parse_storage(html: str, size: int | None) -> None:
    assert store.parse_storage(html) == size


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _opener(by_lang: dict[str, bytes | Exception]) -> store.Opener:
    def open_(url: str, timeout: float) -> FakeResponse:
        lang = "schinese" if "l=schinese" in url else "english"
        value = by_lang[lang]
        if isinstance(value, Exception):
            raise value
        return FakeResponse(value)

    return open_


def test_fetch_real_black_myth_fixture() -> None:
    opener = _opener(
        {
            "english": (FIXTURES / "store-2358720-en.json").read_bytes(),
            "schinese": (FIXTURES / "store-2358720-zh.json").read_bytes(),
        }
    )
    info = store.fetch_requirement(2358720, opener)
    assert info is not None
    assert info.bytes == 130 * GB
    assert info.name_en == "Black Myth: Wukong"
    assert "黑神话" in info.name_zh


def test_parse_variants_and_failures() -> None:
    assert (
        store.fetch_requirement(
            1, _opener({"english": URLError("offline"), "schinese": URLError("offline")})
        )
        is None
    )
    assert (
        store.fetch_requirement(
            1, _opener({"english": b"<html>rate limited</html>", "schinese": b"x"})
        )
        is None
    )
    not_found = json.dumps({"1": {"success": False}}).encode()
    assert (
        store.fetch_requirement(1, _opener({"english": not_found, "schinese": not_found})) is None
    )
    no_storage = json.dumps(
        {
            "1": {
                "success": True,
                "data": {"name": "X", "pc_requirements": {"minimum": "<li>RAM</li>"}},
            }
        }
    ).encode()
    assert (
        store.fetch_requirement(1, _opener({"english": no_storage, "schinese": no_storage})) is None
    )


def test_chinese_name_failure_falls_back_to_english() -> None:
    opener = _opener(
        {
            "english": (FIXTURES / "store-2358720-en.json").read_bytes(),
            "schinese": TimeoutError("slow"),
        }
    )
    info = store.fetch_requirement(2358720, opener)
    assert info is not None and info.name_zh == "Black Myth: Wukong"


def test_pc_requirements_may_be_a_list() -> None:
    # The store API returns [] instead of {} for games without requirements.
    body = json.dumps({"1": {"success": True, "data": {"name": "X", "pc_requirements": []}}})
    assert (
        store.fetch_requirement(1, _opener({"english": body.encode(), "schinese": body.encode()}))
        is None
    )
