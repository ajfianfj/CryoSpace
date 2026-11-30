"""GitHub workflows: a failing command must fail its step."""

from __future__ import annotations

from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def test_every_run_step_is_a_single_command() -> None:
    # A multi-line `run: |` under `shell: cmd` only reports the last line's exit code, so an
    # earlier failure (say, pip install) would be ignored.
    files = sorted(WORKFLOWS.glob("*.yml"))
    assert files
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not line.strip().startswith("- run: |"), f"{path.name}:{number}"
            assert line.strip() != "run: |", f"{path.name}:{number}"
