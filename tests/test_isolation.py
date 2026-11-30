"""The test suite itself must never touch real files (see conftest)."""

import os
import tempfile
from pathlib import Path

import pytest

from cryospace import win32, wof
from cryospace.clean import files
from cryospace.compress import state
from cryospace.wof import Algo


def test_compressing_a_real_file_is_refused() -> None:
    real = Path(win32.windows_directory()) / "notepad.exe"
    with pytest.raises(AssertionError, match="real file"):
        wof.compress_file(real, Algo.XPRESS16K)
    with pytest.raises(AssertionError, match="real file"):
        wof.decompress_file(real)


def test_deleting_a_real_file_is_refused() -> None:
    with pytest.raises(AssertionError, match="real file"):
        files._unlink(str(Path(os.environ["USERPROFILE"]) / "NTUSER.DAT"))


def test_cryospace_data_goes_to_temp() -> None:
    temp = Path(tempfile.gettempdir()).resolve()
    assert temp in state.default_path().resolve().parents
    assert temp in Path(os.environ["LOCALAPPDATA"]).resolve().parents
