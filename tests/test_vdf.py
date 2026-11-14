from pathlib import Path

import pytest

from cryospace import vdf

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_reads_nested_values() -> None:
    root = vdf.parse((FIXTURES / "libraryfolders.vdf").read_text(encoding="utf-8"))
    assert vdf.get(root, "libraryfolders", "1", "path") == r"E:\Steam"


def test_parse_unescapes_backslashes_and_quotes() -> None:
    root = vdf.parse(r'"a" { "p" "C:\\x\"y" }')
    assert vdf.get(root, "a", "p") == r'C:\x"y'


def test_keys_are_case_insensitive() -> None:
    root = vdf.parse('"AppState" { "Name" "x" }')
    assert vdf.get(root, "appstate", "name") == "x"


def test_ignores_line_comments() -> None:
    assert vdf.get(vdf.parse('// c\n"k" "1"'), "k") == "1"


def test_unquoted_tokens_and_conditionals() -> None:
    root = vdf.parse('k { a 1 b "2" [$WIN32] }')
    assert vdf.get(root, "k", "a") == "1"
    assert vdf.get(root, "k", "b") == "2"


def test_missing_key_returns_none() -> None:
    assert vdf.get(vdf.parse('"a" { }'), "a", "nope") is None
    assert vdf.get(vdf.parse('"a" "1"'), "a", "deeper") is None


def test_unbalanced_braces_raise() -> None:
    with pytest.raises(vdf.VdfError):
        vdf.parse('"a" { "b" "c"')
