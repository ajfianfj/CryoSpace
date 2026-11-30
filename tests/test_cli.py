import json
from pathlib import Path

import pytest
from conftest import MakeCtx
from test_scanner import GB, FixedSource, _item

from cryospace import cli
from cryospace.model import Category, ScanContext, ScanItem, Status, Text
from cryospace.scanner import DriveSummary, Scanner, ScanReport


def _report(make_ctx: MakeCtx, *items: ScanItem, elevated: bool = False) -> ScanReport:
    drive = DriveSummary("C", 238 * GB, 27 * GB, 0, 0)
    return Scanner([FixedSource(*items)]).run_with_drive(
        make_ctx(drive="C", is_elevated=elevated), drive
    )


def test_render_zh_shows_categories_items_and_capacity(make_ctx: MakeCtx) -> None:
    caveat_item = ScanItem(
        "shader",
        Category.SHADER_CACHE,
        Text("着色器缓存", "Shader cache"),
        Text("会重新生成。", "Rebuilt."),
        2 * GB,
        Status.MEASURED,
        False,
        False,
        "C",
        Text("首次启动会卡顿。", "Stutters once."),
    )
    report = _report(
        make_ctx,
        _item("a", Category.SAFE_DELETE, 40 * GB, True),
        caveat_item,
        _item("winold", Category.SYSTEM, None, False),
    )
    out = cli.render(report, "zh")
    assert "放心删" in out and "着色器缓存" in out and "系统级" in out
    assert "☑" in out and "☐" in out
    assert "40.0 G" in out
    assert "首次启动会卡顿" in out
    assert "需要管理员权限" in out
    assert "还能再装 1 款" in out
    assert "参考值" in out  # fallback average
    assert "以管理员身份运行" in out


def test_render_marks_permanent_and_other_drive(make_ctx: MakeCtx) -> None:
    perm = ScanItem(
        "rp",
        Category.SYSTEM,
        Text("还原点", "Restore points"),
        Text("x", "x"),
        GB,
        Status.MEASURED,
        False,
        True,
        "D",
    )
    out = cli.render(_report(make_ctx, perm), "zh")
    assert "[永久]" in out
    assert "[腾出的是 D 盘]" in out
    out_en = cli.render(_report(make_ctx, perm), "en")
    assert "[permanent]" in out_en and "frees drive D" in out_en


def test_render_elevated_has_no_admin_hint(make_ctx: MakeCtx) -> None:
    out = cli.render(_report(make_ctx, elevated=True), "zh")
    assert "以管理员身份运行" not in out


@pytest.fixture
def fake_scan(monkeypatch: pytest.MonkeyPatch, make_ctx: MakeCtx) -> None:
    ctx = make_ctx(drive="C")
    report = _report(make_ctx, _item("a", Category.SAFE_DELETE, GB, True))
    monkeypatch.setattr(ScanContext, "for_current_machine", staticmethod(lambda d: ctx))

    class FakeScanner:
        def run(self, ctx: ScanContext, progress: object = None) -> ScanReport:
            return report

    monkeypatch.setattr(Scanner, "create_default", staticmethod(lambda deep: FakeScanner()))
    monkeypatch.setattr(cli, "drive_exists", lambda d: d.upper() in "CE")


def test_scan_writes_json(
    fake_scan: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "r.json"
    assert cli.main(["scan", "--drive", "C", "--lang", "en", "--json", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["items"][0]["id"] == "a"
    assert "Safe to delete" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [["scan", "--drive", "Q"], ["scan", "--lang", "fr"], ["nope"], ["scan", "--drive", "CC"]],
)
def test_usage_errors_exit_1(fake_scan: None, argv: list[str]) -> None:
    assert cli.main(argv) == 1


def test_default_drive_prefers_first_steam_library(monkeypatch: pytest.MonkeyPatch) -> None:
    from cryospace import steam

    monkeypatch.setattr(steam, "find_steam_root", lambda: Path("E:\\Steam"))
    monkeypatch.setattr(steam, "load_library_paths", lambda r: [Path("E:\\Steam")])
    assert cli.default_drive() == "E"
    monkeypatch.setattr(steam, "find_steam_root", lambda: None)
    monkeypatch.setenv("SYSTEMDRIVE", "C:")
    assert cli.default_drive() == "C"


@pytest.mark.parametrize(
    ("n", "text"),
    [(0, "0.0 G"), (300_000, "1 MB"), (42_000_000, "42 MB"), (1_250_000_000, "1.2 G")],
)
def test_gb_formatting(n: int, text: str) -> None:
    assert cli.gb(n) == text


def test_render_lists_failed_checks(make_ctx: MakeCtx) -> None:
    from test_scanner import BrokenSource, _drive

    report = Scanner([BrokenSource()]).run_with_drive(make_ctx(drive="C"), _drive(0))
    assert "BrokenSource" in cli.render(report, "zh")
    assert "failed" in cli.render(report, "en")


def test_unwritable_json_path_exits_1_without_traceback(
    fake_scan: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "no" / "such" / "dir" / "r.json"
    assert cli.main(["scan", "--drive", "C", "--lang", "en", "--json", str(bad)]) == 1
    assert "r.json" in capsys.readouterr().err


def test_no_arguments_scans_system_drive_saves_report_and_waits(
    fake_scan: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[str] = []

    answers = iter(["q", ""])

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(cli, "report_dir", lambda: tmp_path)
    monkeypatch.setenv("SYSTEMDRIVE", "C:")
    assert cli.main([]) == 0
    saved = list(tmp_path.glob("CryoSpace-*.txt"))
    assert len(saved) == 1
    assert "CryoSpace" in saved[0].read_text(encoding="utf-8")
    assert len(list(tmp_path.glob("CryoSpace-*.json"))) == 1
    assert prompts  # window stays open until Enter
