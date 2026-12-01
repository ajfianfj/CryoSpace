"""The drive picker offers every local hard drive, not only Steam's."""

from __future__ import annotations

import os

import pytest

from cryospace import steam, win32
from cryospace.gui import engine


def test_drive_list_offers_every_local_hard_drive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SYSTEMDRIVE", "C:")
    monkeypatch.setattr(win32, "fixed_drives", lambda: ["C", "D", "E", "F"])
    monkeypatch.setattr(steam, "find_steam_root", lambda: None)
    assert engine._drives() == ["C", "D", "E", "F"]


def test_drive_list_always_has_the_system_drive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SYSTEMDRIVE", "C:")
    monkeypatch.setattr(win32, "fixed_drives", lambda: ["D"])
    monkeypatch.setattr(steam, "find_steam_root", lambda: None)
    assert engine._drives() == ["C", "D"]


def test_fixed_drives_lists_real_local_disks() -> None:
    # Read-only query of this PC's drive letters.
    drives = win32.fixed_drives()
    assert drives and drives == sorted(drives)
    for letter in drives:
        assert len(letter) == 1 and letter.isupper() and os.path.exists(f"{letter}:\\")
