"""Permissions of moved folders: the copy carries what the original had, as its own."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_compress_targets import _program

from cryospace.transfer import acl

EVERYONE_FULL = "D:P(A;OICI;FA;;;WD)"


def test_own_copy_of_inherited_permissions() -> None:
    inherited = "D:AI(A;ID;FA;;;BA)(A;OICIIOID;GA;;;BA)(A;ID;0x1301bf;;;AU)"
    assert acl.as_own(inherited) == "D:P(A;;FA;;;BA)(A;OICIIO;GA;;;BA)(A;;0x1301bf;;;AU)"
    assert acl.is_protected(acl.as_own(inherited)) and not acl.is_protected(inherited)


def test_what_an_item_adds_to_what_it_inherits() -> None:
    assert acl.own_entries("D:AI(A;ID;FA;;;BA)") is None
    assert acl.own_entries("D:AI(A;;FR;;;BU)(A;ID;FA;;;BA)") == "D:(A;;FR;;;BU)"
    assert acl.own_entries("D:PAI(A;;FA;;;BA)") == "D:P(A;;FA;;;BA)"


def test_set_and_read_back(tmp_path: Path) -> None:
    folder = tmp_path / "f"
    folder.mkdir()
    assert not acl.is_protected(acl.dacl(folder))  # a new folder inherits
    acl.set_dacl(folder, EVERYONE_FULL)
    text = acl.dacl(folder)
    assert acl.is_protected(text) and "(A;OICI;FA;;;WD)" in text
    (folder / "new.txt").write_bytes(b"x")
    assert "(A;ID;FA;;;WD)" in acl.dacl(folder / "new.txt")  # passed on to what is inside
    assert acl.owner(folder).startswith("S-1-")


def test_copy_gets_the_originals_permissions(tmp_path: Path) -> None:
    src = _program(tmp_path / "src")
    acl.set_dacl(src, EVERYONE_FULL)
    acl.set_dacl(src / "res", "D:(A;OICI;FR;;;BU)")  # one folder inside has an extra entry
    dst = tmp_path / "elsewhere" / "dst"
    shutil.copytree(src, dst)
    assert "WD" not in acl.dacl(dst)  # a plain copy just inherits from its new parent
    acl.copy_permissions(src, dst)
    assert acl.dacl(dst) == acl.dacl(src)
    assert acl.dacl(dst / "core.dll") == acl.dacl(src / "core.dll")
    assert acl.dacl(dst / "res") == acl.dacl(src / "res")
    assert "(A;OICI;FR;;;BU)" in acl.dacl(dst / "res")
    assert acl.dacl(dst / "res" / "strings.dat") == acl.dacl(src / "res" / "strings.dat")


def test_inheriting_original_becomes_self_contained(tmp_path: Path) -> None:
    src = _program(tmp_path / "src")
    dst = tmp_path / "dst"
    shutil.copytree(src, dst)
    acl.copy_permissions(src, dst)
    assert acl.dacl(dst) == acl.as_own(acl.dacl(src)).replace("D:P", "D:PAI")


def test_errors_are_oserrors(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        acl.dacl(tmp_path / "missing")
    with pytest.raises(OSError):
        acl.set_dacl(tmp_path, "not sddl")
