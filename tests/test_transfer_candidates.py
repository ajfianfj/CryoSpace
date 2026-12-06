"""What is offered for moving, and the reasons for what isn't."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from test_compress_targets import _program

from cryospace.sources.software import SoftwareCompressionEstimateSource
from cryospace.transfer import candidates as c
from cryospace.transfer import mover


@pytest.fixture
def pc(tmp_path: Path) -> c.Places:
    """A small pretend PC inside the temp folder."""
    root = tmp_path / "pc"
    profile = root / "Users" / "me"
    for folder in (
        root / "Windows" / "System32",
        root / "Program Files",
        root / "Program Files (x86)",
        root / "ProgramData" / "Vendor",
        profile / "AppData" / "Local" / "Programs",
        profile / "AppData" / "Roaming" / "App",
        profile / "OneDrive" / "Docs",
        root / "Users" / "other" / "Documents",
        root / "Steam" / "steamapps" / "common" / "Game",
    ):
        folder.mkdir(parents=True)
    return c.Places(
        system_drive=tmp_path.drive[:1].upper(),
        windows=root / "Windows",
        program_roots=(root / "Program Files", root / "Program Files (x86)"),
        local_programs=profile / "AppData" / "Local" / "Programs",
        program_data=root / "ProgramData",
        profile=profile,
        onedrive=(profile / "OneDrive",),
        libraries=(root / "Steam",),
        own=(profile / "AppData" / "Local" / "CryoSpace",),
    )


def _root(pc: c.Places) -> Path:
    return pc.windows.parent


def _profile(pc: c.Places) -> Path:
    assert pc.profile is not None
    return pc.profile


EXCLUDED = SoftwareCompressionEstimateSource.load_default().is_excluded


def test_ordinary_folders_can_be_moved(pc: c.Places) -> None:
    for folder in (
        _program(_root(pc) / "Program Files" / "Tool"),
        _program(_profile(pc) / "Downloads"),
        _program(_profile(pc) / "AppData" / "Local" / "Programs" / "Editor"),
        _program(_root(pc) / "Data"),
    ):
        assert c.refusal(folder, pc, excluded=EXCLUDED) is None, folder


@pytest.mark.parametrize(
    ("where", "reason"),
    [
        ("Windows", c.SYSTEM),
        ("Windows/System32", c.SYSTEM),
        ("ProgramData/Vendor", c.SYSTEM),
        ("Program Files", c.TOO_BROAD),
        ("Users", c.TOO_BROAD),
        ("Users/me", c.TOO_BROAD),
        ("Users/other/Documents", c.OTHER_USER),
        ("Users/me/AppData", c.TOO_BROAD),  # it holds the per-user programs folder
        ("Users/me/AppData/Roaming/App", c.APPDATA),
        ("Users/me/AppData/Local/Programs", c.TOO_BROAD),
        ("Users/me/OneDrive/Docs", c.ONEDRIVE),
        ("Users/me/OneDrive", c.ONEDRIVE),
        ("Steam", c.STEAM),
        ("Steam/steamapps/common/Game", c.STEAM),
        ("nope", c.MISSING),
    ],
)
def test_places_that_are_never_moved(pc: c.Places, where: str, reason: object) -> None:
    assert c.refusal(_root(pc) / where, pc, excluded=EXCLUDED) == reason


def test_whole_drive_is_refused(pc: c.Places, tmp_path: Path) -> None:
    assert c.refusal(Path(tmp_path.anchor), pc) == c.DRIVE_ROOT


def test_links_are_refused(pc: c.Places) -> None:
    real = _program(_root(pc) / "Real")
    mover._make_junction(_root(pc) / "Alias", real)
    assert c.refusal(_root(pc) / "Alias", pc) == c.LINK
    assert c.refusal(_root(pc) / "Alias" / "res", pc) == c.LINK


def test_excluded_programs_and_vendor_folders(pc: c.Places) -> None:
    files = _root(pc) / "Program Files"
    for name in ("Windows Defender", "EasyAntiCheat", "Microsoft/Edge", "Microsoft/Teams"):
        (files / name).mkdir(parents=True)
    assert c.refusal(files / "Windows Defender", pc, excluded=EXCLUDED) == c.COMPONENT
    assert c.refusal(files / "EasyAntiCheat", pc, excluded=EXCLUDED) == c.COMPONENT
    assert c.refusal(files / "Microsoft" / "Edge", pc, excluded=EXCLUDED) == c.COMPONENT
    assert c.refusal(files / "Microsoft" / "Teams", pc, excluded=EXCLUDED) is None
    assert c.refusal(files / "Microsoft", pc, excluded=EXCLUDED) == c.TOO_BROAD


def test_services_and_running_programs(pc: c.Places) -> None:
    tool = _program(_root(pc) / "Program Files" / "Tool")
    other = _program(_root(pc) / "Program Files" / "Tool2")
    services = [f"{str(tool).lower()}\\svc.exe -k run"]
    assert c.refusal(tool, pc, services=services) == c.SERVICE
    assert c.refusal(other, pc, services=services) is None  # "Tool" is not "Tool2"
    running = {os.path.normcase(str(other / "app.exe"))}
    assert c.refusal(other, pc, running=running) == c.RUNNING


def test_real_service_list_is_readable() -> None:
    paths = c.service_paths()
    assert paths and all(p == p.lower() for p in paths)
    assert any("system32" in p for p in paths)


def test_discover_lists_programs_personal_and_other_folders(pc: c.Places) -> None:
    root = _root(pc)
    for folder in (
        root / "Program Files" / "Tool",
        root / "Program Files" / "Microsoft" / "Teams",
        root / "Program Files (x86)" / "Old",
        _profile(pc) / "AppData" / "Local" / "Programs" / "Editor",
        _profile(pc) / "Downloads",
        _profile(pc) / ".conda",
    ):
        folder.mkdir(parents=True, exist_ok=True)
    found = c.discover(pc.system_drive, pc)
    under = {
        str(p.relative_to(root)).replace("\\", "/"): kind for p, kind in found if root in p.parents
    }
    assert under == {
        "Program Files/Tool": "program",
        "Program Files/Microsoft/Teams": "program",
        "Program Files (x86)/Old": "program",
        "Users/me/AppData/Local/Programs/Editor": "program",
        "Users/me/Downloads": "personal",
        "Users/me/OneDrive": "personal",
        "Users/me/.conda": "personal",
    }


def test_folders_helper_skips_links_and_windows_own(tmp_path: Path) -> None:
    import ctypes

    base = tmp_path / "drive"
    for name in ("Data", "$Recycle.Bin", "Hidden System"):
        (base / name).mkdir(parents=True)
    ctypes.windll.kernel32.SetFileAttributesW(str(base / "Hidden System"), 0x2 | 0x4)
    mover._make_junction(base / "Alias", base / "Data")
    (base / "file.txt").write_bytes(b"x")
    assert [p.name for p in c._folders(base)] == ["Data"]


def test_find_puts_movable_first_biggest_first_and_explains_the_rest(pc: c.Places) -> None:
    root = _root(pc)
    small = _program(root / "Program Files" / "Small")
    big = _program(root / "Program Files" / "Big")
    (big / "more.bin").write_bytes(b"x" * 500_000)
    linked = _program(root / "Program Files" / "Linked")
    try:
        os.symlink(small / "core.dll", linked / "alias.dll")
    except OSError:
        pytest.skip("this account may not create symlinks")
    (root / "Program Files" / "Windows Defender").mkdir()
    downloads = _program(_profile(pc) / "Downloads")
    (downloads / "tiny.txt").write_bytes(b"x")
    rows = [r for r in c.find(pc.system_drive, pc) if root in r.path.parents]
    assert [r.name for r in rows[:3]] == ["Big", "下载（Downloads）", "Small"]
    by_name = {r.name: r for r in rows}
    assert by_name["Big"].movable and by_name["Big"].needs_admin
    assert by_name["Big"].bytes > by_name["Small"].bytes > 0
    assert not by_name["下载（Downloads）"].needs_admin
    assert by_name["Linked"].reason == c.LINKS_INSIDE
    assert by_name["Windows Defender"].reason == c.COMPONENT
    assert by_name["OneDrive"].reason == c.ONEDRIVE
    assert all(not r.movable for r in rows[3:])


def test_personal_folders_get_plain_names() -> None:
    assert c.display_name(Path("C:\\Users\\me\\Downloads"), "personal", "zh") == "下载（Downloads）"
    assert c.display_name(Path("C:\\Users\\me\\Downloads"), "personal", "en") == "Downloads"
    assert c.display_name(Path("C:\\Downloads"), "other", "zh") == "Downloads"
