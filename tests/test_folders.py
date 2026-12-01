"""Folders the user adds to one-click compression: remembered, and only safe ones accepted."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cryospace.compress import folders
from cryospace.settings import Settings


def test_extra_folders_are_remembered(tmp_path: Path) -> None:
    s = Settings(path=tmp_path / "s.json")
    s.extra_folders = ["D:\\资料", "D:\\素材"]
    s.save()
    assert Settings.load(tmp_path / "s.json").extra_folders == ["D:\\资料", "D:\\素材"]


@pytest.mark.parametrize("content", ['{"extra_folders": "D:\\\\x"}', '{"extra_folders": [1, 2]}'])
def test_bad_extra_folders_are_ignored(tmp_path: Path, content: str) -> None:
    path = tmp_path / "s.json"
    path.write_text(content, encoding="utf-8")
    assert Settings.load(path).extra_folders == []


@pytest.fixture
def layout(tmp_path: Path) -> dict[str, Path]:
    names = {
        "windows": "Windows",
        "program_files": "Program Files",
        "program_data": "ProgramData",
        "profile": "Users/me",
        "appdata": "Users/me/AppData",
        "local": "Users/me/AppData/Local",
        "library": "Games/Steam",
        "data": "Users/me/AppData/Local/CryoSpace",
        "docs": "Users/me/Documents/资料",
        "media": "Media/素材",
        "app": "Program Files/Tool",
    }
    made = {k: tmp_path / v for k, v in names.items()}
    for p in made.values():
        p.mkdir(parents=True, exist_ok=True)
    return made


def refusal(layout: dict[str, Path], folder: Path, taken: list[Path] | None = None) -> str | None:
    text = folders.folder_refusal(
        folder,
        taken or [],
        windows=layout["windows"],
        system_dirs=[layout["program_files"], layout["program_data"]],
        broad=[layout["profile"], layout["appdata"], layout["local"]],
        libraries=[layout["library"]],
        data_dir=layout["data"],
    )
    return text.zh if text else None


def test_ordinary_folders_are_accepted(layout: dict[str, Path]) -> None:
    assert refusal(layout, layout["docs"]) is None
    assert refusal(layout, layout["media"]) is None


def test_missing_folder_refused(layout: dict[str, Path], tmp_path: Path) -> None:
    assert "不存在" in (refusal(layout, tmp_path / "nope") or "")


def test_drive_root_refused(layout: dict[str, Path]) -> None:
    root = Path(Path(layout["docs"]).anchor)
    assert "整个盘" in (refusal(layout, root) or "")


@pytest.mark.parametrize("key", ["windows", "program_files", "program_data", "app"])
def test_system_and_program_folders_refused(layout: dict[str, Path], key: str) -> None:
    assert "系统或软件" in (refusal(layout, layout[key]) or "")


def test_folder_containing_windows_refused(layout: dict[str, Path], tmp_path: Path) -> None:
    assert "系统或软件" in (refusal(layout, tmp_path) or "")


@pytest.mark.parametrize("key", ["profile", "appdata", "local"])
def test_too_broad_folders_refused(layout: dict[str, Path], key: str) -> None:
    assert "范围太大" in (refusal(layout, layout[key]) or "")


def test_steam_library_inside_and_around_refused(layout: dict[str, Path]) -> None:
    inner = layout["library"] / "steamapps" / "common" / "G"
    inner.mkdir(parents=True)
    for folder in (layout["library"], inner, layout["library"].parent):
        assert "Steam" in (refusal(layout, folder) or ""), folder


def test_cryospace_own_folder_refused(layout: dict[str, Path]) -> None:
    assert "CryoSpace" in (refusal(layout, layout["data"]) or "")


def test_overlap_with_listed_folder_refused(layout: dict[str, Path]) -> None:
    inner = layout["docs"] / "子文件夹"
    inner.mkdir()
    assert "已经在" in (refusal(layout, layout["docs"], [layout["docs"]]) or "")
    assert "已经在" in (refusal(layout, inner, [layout["docs"]]) or "")
    assert "已经在" in (refusal(layout, layout["docs"], [inner]) or "")


def test_junction_in_path_refused(layout: dict[str, Path], tmp_path: Path) -> None:
    link = tmp_path / "link"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(layout["media"].parent)],
        check=True,
        capture_output=True,
    )
    assert "链接" in (refusal(layout, link / "素材") or "")


# --- one-click compression of added folders -----------------------------------------------

DATA = b"notes that compress nicely\n" * 50_000


def _folder(root: Path) -> Path:
    for name in ("a.txt", "sub/b.txt"):
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(DATA)
    return root


def test_added_folders_are_compressed_and_recorded(tmp_path: Path) -> None:
    import hashlib

    from cryospace import wof
    from cryospace.compress.state import State
    from cryospace.wof import Algo

    keep, skip, bad = (_folder(tmp_path / n) for n in ("资料", "白名单", "坏"))
    before = hashlib.sha256((keep / "a.txt").read_bytes()).hexdigest()
    state = State(tmp_path / "c.json")
    modes = {folders.folder_key(skip): "never"}
    results = folders.compress_folders(
        [keep, skip, bad],
        lambda key: modes.get(key, "faster"),
        state,
        set(),
        lambda f: folders.TAKEN if f == bad else None,
    )
    assert [r.outcome for r in results] == ["compressed", "skipped_never", "refused"]
    assert wof.file_algo(keep / "sub" / "b.txt") is Algo.XPRESS16K
    assert hashlib.sha256((keep / "a.txt").read_bytes()).hexdigest() == before
    assert wof.file_algo(skip / "a.txt") is None and wof.file_algo(bad / "a.txt") is None
    assert set(state.entries) == {folders.folder_key(keep)}
