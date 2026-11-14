from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import FakeRunner, MakeCtx, write_file

from cryospace.model import Category, CommandResult, ScanItem, Status
from cryospace.sources import system

FIXTURES = Path(__file__).parent / "fixtures"


def _sysdrive(env: dict[str, str]) -> Path:
    return Path(env["SYSTEMDRIVE"])


def test_hibernation_full_estimates_saving_against_reduced_size(
    make_ctx: MakeCtx, fake_env: dict[str, str]
) -> None:
    # Scaled down 1000x: RAM 16 GB, hiberfil 6.4 GB -> saves 3.2 GB.
    write_file(_sysdrive(fake_env) / "hiberfil.sys", 6_400_000)
    [item] = system.HibernationSource().scan(make_ctx(total_ram=16_000_000))
    assert item.id == "hiberfil-reduced"
    assert item.bytes == 3_200_000
    assert item.status is Status.ESTIMATED
    assert not item.permanent


@pytest.mark.parametrize("size", [3_200_000, None])
def test_hibernation_already_reduced_or_off_no_item(
    make_ctx: MakeCtx, fake_env: dict[str, str], size: int | None
) -> None:
    if size:
        write_file(_sysdrive(fake_env) / "hiberfil.sys", size)
    assert list(system.HibernationSource().scan(make_ctx(total_ram=16_000_000))) == []


def test_windows_old_measured_and_permanent(make_ctx: MakeCtx, fake_env: dict[str, str]) -> None:
    write_file(_sysdrive(fake_env) / "Windows.old" / "Windows" / "a.dll", 50_000)
    [item] = system.WindowsOldSource().scan(make_ctx())
    assert item.bytes is not None and item.bytes >= 50_000
    assert item.permanent
    assert item.status is Status.MEASURED


def test_windows_old_missing_no_item(make_ctx: MakeCtx) -> None:
    assert list(system.WindowsOldSource().scan(make_ctx())) == []


def test_windows_old_unelevated_needs_admin(
    make_ctx: MakeCtx, fake_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (_sysdrive(fake_env) / "Windows.old").mkdir()
    from cryospace.sizer import SizeResult

    monkeypatch.setattr(system, "measure", lambda *a, **k: SizeResult(0, False, True))
    [item] = system.WindowsOldSource().scan(make_ctx(is_elevated=False))
    assert item.status is Status.NEEDS_ADMIN
    assert item.bytes is None


def test_restore_points_parses_cim_sum(make_ctx: MakeCtx) -> None:
    runner = FakeRunner({"powershell": CommandResult(0, "18253611008\r\n")})
    [item] = system.RestorePointSource().scan(make_ctx(is_elevated=True, runner=runner))
    assert item.bytes == 18253611008
    assert item.permanent


def test_restore_points_unelevated_needs_admin_without_running(make_ctx: MakeCtx) -> None:
    runner = FakeRunner()
    [item] = system.RestorePointSource().scan(make_ctx(is_elevated=False, runner=runner))
    assert item.status is Status.NEEDS_ADMIN
    assert runner.calls == []


def test_restore_points_zero_no_item(make_ctx: MakeCtx) -> None:
    runner = FakeRunner({"powershell": CommandResult(0, "\r\n")})
    assert list(system.RestorePointSource().scan(make_ctx(is_elevated=True, runner=runner))) == []


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("dism-analyze.zh-CN.txt", int(2.62 * 1024**3)),
        ("dism-analyze.en-US.txt", int(1.88 * 1024**3) + int(512.30 * 1024**2)),
    ],
)
def test_component_store_parses_both_locales(
    make_ctx: MakeCtx, fixture: str, expected: int
) -> None:
    out = (FIXTURES / fixture).read_text(encoding="utf-8")
    runner = FakeRunner({"dism": CommandResult(0, out)})
    [item] = system.ComponentStoreSource(deep=True).scan(make_ctx(is_elevated=True, runner=runner))
    assert item.bytes == expected
    assert item.status is Status.MEASURED


def test_component_store_not_deep_is_not_measured(make_ctx: MakeCtx) -> None:
    runner = FakeRunner()
    [item] = system.ComponentStoreSource(deep=False).scan(make_ctx(is_elevated=True, runner=runner))
    assert item.status is Status.NOT_MEASURED
    assert runner.calls == []


def test_compact_os_already_on_no_item(make_ctx: MakeCtx) -> None:
    assert list(system.CompactOsSource(is_external=lambda p: True).scan(make_ctx())) == []


def test_compact_os_off_estimates(make_ctx: MakeCtx) -> None:
    [item] = system.CompactOsSource(is_external=lambda p: False).scan(make_ctx())
    assert item.bytes == 2_500_000_000
    assert item.status is Status.ESTIMATED


def _command_sources() -> Iterator[system.SystemSource]:
    yield system.RestorePointSource()
    yield system.ComponentStoreSource(deep=True)


@pytest.mark.parametrize(
    "result",
    [CommandResult(1, ""), CommandResult(-1, "", timed_out=True), CommandResult(0, "garbage ###")],
)
def test_command_fails_item_not_measured(make_ctx: MakeCtx, result: CommandResult) -> None:
    runner = FakeRunner({"powershell": result, "dism": result})
    for source in _command_sources():
        [item] = source.scan(make_ctx(is_elevated=True, runner=runner))
        assert item.status is Status.NOT_MEASURED, type(source).__name__
        assert item.bytes is None


def test_all_system_items_free_system_drive_and_are_unchecked(
    make_ctx: MakeCtx, fake_env: dict[str, str]
) -> None:
    write_file(_sysdrive(fake_env) / "hiberfil.sys", 6_400_000)
    write_file(_sysdrive(fake_env) / "Windows.old" / "x", 10)
    ctx = make_ctx(drive="Q", total_ram=16_000_000)
    items: list[ScanItem] = []
    for src in system.default_sources(deep=False):
        items.extend(src.scan(ctx))
    assert items
    for item in items:
        assert item.category is Category.SYSTEM
        assert not item.default_checked
        assert item.frees_drive == ctx.system_drive
        assert item.frees_other_drive("Q")
        assert item.title.zh and item.title.en and item.explanation.zh and item.explanation.en
