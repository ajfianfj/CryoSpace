"""One-click compression of one drive: the checklist row, what it covers, and the action."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import MakeCtx
from test_actions import item, make_env
from test_compress_targets import _game, _hash, _program

from cryospace import steam, wof
from cryospace.clean.actions import Outcome, action_for
from cryospace.compress import folders, scope
from cryospace.compress.folders import folder_key
from cryospace.compress.software import TargetResult, soft_key
from cryospace.compress.state import State
from cryospace.model import Category, Status
from cryospace.settings import Settings
from cryospace.sizer import measure
from cryospace.sources.drive_compress import NOTHING, DriveCompressionSource
from cryospace.sources.software import SOFTWARE_RATIO, SoftwareCompressionEstimateSource
from cryospace.wof import Algo


def _settings(fake_env: dict[str, str]) -> Settings:
    return Settings(path=Path(fake_env["LOCALAPPDATA"]) / "CryoSpace" / "settings.json")


def _scan(ctx: Any) -> list[Any]:
    return list(DriveCompressionSource.load_default().scan(ctx))


def _installed_game(tmp_path: Path) -> steam.SteamGame:
    """A game Steam itself would list (the manifest names its folder)."""
    game = _game(tmp_path)
    (game.library / "steamapps" / "appmanifest_70.acf").write_text(
        '"AppState" { "appid" "70" "name" "G" "installdir" "G" "StateFlags" "4" }', "utf-8"
    )
    assert [g.app_id for g in steam.load_games(game.library)] == [70]
    return game


# --- ids -----------------------------------------------------------------------------------


def test_item_id_names_the_drive() -> None:
    assert scope.item_id("E") == "compress-drive-e"
    assert scope.drive_of_item("compress-drive-e") == "E"


@pytest.mark.parametrize("bad", ["compress-drive-", "compress-drive-ee", "compress-drive-1", "x"])
def test_ids_that_name_no_drive(bad: str) -> None:
    assert scope.drive_of_item(bad) is None


# --- what is on a drive --------------------------------------------------------------------


def test_scope_keeps_only_this_drive() -> None:
    game_e = steam.SteamGame(1, "A", Path("E:\\Steam\\a"), Path("E:\\Steam"), 1, None)
    game_c = steam.SteamGame(2, "B", Path("C:\\Steam\\b"), Path("C:\\Steam"), 1, None)
    found = scope.drive_scope(
        "e",
        [Path("E:\\Program Files\\Tool"), Path("C:\\Program Files\\Other")],
        [game_e, game_c],
        ["E:\\Photos", "D:\\Docs"],
    )
    assert found.drive == "E"
    assert found.programs == [Path("E:\\Program Files\\Tool")]
    assert found.games == [game_e]
    assert found.folders == [Path("E:\\Photos")]


def test_system_drive_has_no_other_program_folders(make_ctx: MakeCtx) -> None:
    ctx = make_ctx()
    source = SoftwareCompressionEstimateSource.load_default()
    assert source.other_drive_folders(ctx.system_drive, ctx) == []


def test_program_folders_under_a_base_skip_excluded_ones(tmp_path: Path) -> None:
    base = tmp_path / "Program Files"
    for name in ("Tool", "Riot Games", "WeGameApps", "WeGame", "EasyAntiCheat"):
        (base / name).mkdir(parents=True)
    source = SoftwareCompressionEstimateSource.load_default()
    assert list(source.folders_under([base])) == [base / "Tool"]


# --- the checklist row ---------------------------------------------------------------------


def test_row_counts_added_folders_and_estimates_them(
    make_ctx: MakeCtx, fake_env: dict[str, str], tmp_path: Path
) -> None:
    photos = _program(tmp_path / "Photos")
    settings = _settings(fake_env)
    settings.extra_folders = [str(photos)]
    settings.save()
    ctx = make_ctx()
    [row] = _scan(ctx)
    assert row.id == scope.item_id(ctx.drive)
    assert row.category is Category.COMPRESSION and row.frees_drive == ctx.drive
    assert row.bytes == int(measure(photos).bytes * SOFTWARE_RATIO)
    assert row.status is Status.ESTIMATED and row.default_checked and not row.permanent
    assert f"一键压缩 {ctx.drive} 盘里的所有软件" == row.title.zh
    assert (
        "0 个软件、0 款 Steam 游戏、1 个你添加的文件夹，白名单里的 0 项不动" in row.explanation.zh
    )


def test_row_leaves_whitelisted_things_out(
    make_ctx: MakeCtx, fake_env: dict[str, str], tmp_path: Path
) -> None:
    photos = _program(tmp_path / "Photos")
    settings = _settings(fake_env)
    settings.extra_folders = [str(photos)]
    settings.overrides[folder_key(photos)] = "never"
    settings.save()
    [row] = _scan(make_ctx())
    assert row.bytes is None and not row.default_checked
    assert "0 个你添加的文件夹，白名单里的 1 项不动" in row.explanation.zh


def test_row_counts_games_but_does_not_guess_their_saving(
    make_ctx: MakeCtx, tmp_path: Path
) -> None:
    game = _installed_game(tmp_path)
    [row] = _scan(make_ctx(steam_root=game.library))
    assert row.bytes is None and row.status is Status.NOT_MEASURED
    assert row.default_checked  # a game that has not been compressed yet
    assert "1 款 Steam 游戏" in row.explanation.zh and "估算不含游戏" in row.explanation.zh
    assert row.caveat is not None and "有 1 款游戏还没压缩过" in row.caveat.zh


def test_row_is_not_pre_ticked_when_every_game_is_done(
    make_ctx: MakeCtx, fake_env: dict[str, str], tmp_path: Path
) -> None:
    from datetime import UTC, datetime

    from cryospace.compress.state import Entry

    game = _installed_game(tmp_path)
    state = State(Path(fake_env["LOCALAPPDATA"]) / "CryoSpace" / "compressed.json")
    state.record(Entry("game:70", str(game.install_path), "XPRESS16K", 10, 5, datetime.now(UTC)))
    state.save()
    [row] = _scan(make_ctx(steam_root=game.library))
    assert not row.default_checked and row.caveat is None
    assert "1 款 Steam 游戏" in row.explanation.zh


def test_row_on_the_system_drive_counts_its_programs(
    make_ctx: MakeCtx, fake_env: dict[str, str]
) -> None:
    _program(Path(fake_env["PROGRAMFILES"]) / "Tool")
    [row] = _scan(make_ctx())
    assert "1 个软件" in row.explanation.zh
    assert row.bytes is None  # the estimate for those is the compress-software item's


def test_empty_drive_still_offers_the_row_unticked(make_ctx: MakeCtx) -> None:
    [row] = _scan(make_ctx())
    assert row.explanation == NOTHING and row.bytes is None and not row.default_checked


def test_software_estimate_only_on_its_own_drive(
    make_ctx: MakeCtx, fake_env: dict[str, str]
) -> None:
    _program(Path(fake_env["PROGRAMFILES"]) / "Tool")
    source = SoftwareCompressionEstimateSource.load_default()
    assert [i.id for i in source.scan(make_ctx())] == ["compress-software"]
    assert list(source.scan(make_ctx(drive="Q"))) == []


def test_software_estimate_skips_the_whitelist(make_ctx: MakeCtx, fake_env: dict[str, str]) -> None:
    tool = _program(Path(fake_env["PROGRAMFILES"]) / "Tool")
    other = _program(Path(fake_env["PROGRAMFILES"]) / "Other")
    settings = _settings(fake_env)
    settings.overrides[soft_key(tool)] = "never"
    settings.save()
    [row] = SoftwareCompressionEstimateSource.load_default().scan(make_ctx())
    assert row.bytes == int(measure(other).bytes * SOFTWARE_RATIO)


# --- running it ----------------------------------------------------------------------------


def _allow(folder: Path, taken: Any) -> None:
    return None


def test_compress_drive_does_programs_new_games_and_folders(tmp_path: Path) -> None:
    program = _program(tmp_path / "Program Files" / "Tool")
    photos = _program(tmp_path / "Photos")
    game = _game(tmp_path)
    done = steam.SteamGame(71, "Done", tmp_path / "Done", game.library, 1, None)
    state = State(tmp_path / "c.json")
    from datetime import UTC, datetime

    from cryospace.compress.state import Entry

    state.record(Entry("game:71", str(done.install_path), "XPRESS16K", 10, 5, datetime.now(UTC)))
    asked: list[int] = []

    def fake_game(g: steam.SteamGame, mode: str, *a: Any, **k: Any) -> TargetResult:
        asked.append(g.app_id)
        return TargetResult(g.install_path, "compressed", Algo.XPRESS16K, 100, 60)

    before = _hash(photos)
    results = scope.compress_drive(
        scope.DriveScope("C", [program], [game, done], [photos]),
        Settings(path=tmp_path / "s.json"),
        state,
        set(),
        _allow,
        compress_game=fake_game,
    )
    assert [r.outcome for r in results] == ["compressed"] * 3
    assert asked == [70]  # the game compressed earlier is not benchmarked again
    assert wof.file_algo(program / "core.dll") is Algo.XPRESS16K
    assert wof.file_algo(photos / "core.dll") is Algo.XPRESS16K
    assert _hash(photos) == before
    assert folder_key(photos) in state.entries and soft_key(program) in state.entries


def test_compress_drive_respects_the_whitelist_and_refusals(tmp_path: Path) -> None:
    keep = _program(tmp_path / "Keep")
    unsafe = _program(tmp_path / "Unsafe")
    settings = Settings(path=tmp_path / "s.json")
    settings.overrides[folder_key(keep)] = "never"

    def refuse(folder: Path, taken: Any) -> Any:
        return folders.SYSTEM if folder == unsafe else None

    results = scope.compress_drive(
        scope.DriveScope("C", [], [], [keep, unsafe]),
        settings,
        State(tmp_path / "c.json"),
        set(),
        refuse,
    )
    assert [r.outcome for r in results] == ["skipped_never", "refused"]
    assert wof.file_algo(keep / "core.dll") is None
    assert wof.file_algo(unsafe / "core.dll") is None


def test_drive_action_needs_no_admin() -> None:
    action = action_for("compress-drive-e")
    assert action is not None and not action.needs_admin
    assert action_for("compress-drive-") is not None  # refused when run, see below


def test_drive_action_uses_the_users_list_not_the_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "Users" / "me"
    photos = _program(tmp_path / "Photos")
    planted = _program(tmp_path / "Elsewhere" / "Victim")  # a tampered plan path
    settings = Settings(path=profile / "AppData" / "Local" / "CryoSpace" / "settings.json")
    settings.extra_folders = [str(photos)]
    settings.save()
    monkeypatch.setattr(folders, "refusal_here", _allow)
    drive = tmp_path.drive[:1]
    env = make_env(profile=profile, is_elevated=False, system_drive=drive.upper())
    result = action_for(scope.item_id(drive)).run(  # type: ignore[union-attr]
        item(scope.item_id(drive), (str(planted),)), env
    )
    assert result.outcome is Outcome.DONE and result.freed_bytes
    assert wof.file_algo(photos / "core.dll") is Algo.XPRESS16K
    assert wof.file_algo(planted / "core.dll") is None
    state = State.load(profile / "AppData" / "Local" / "CryoSpace" / "compressed.json")
    assert folder_key(photos) in state.entries


def test_drive_action_leaves_other_drives_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "Users" / "me"
    photos = _program(tmp_path / "Photos")
    settings = Settings(path=profile / "AppData" / "Local" / "CryoSpace" / "settings.json")
    settings.extra_folders = [str(photos)]
    settings.save()
    monkeypatch.setattr(folders, "refusal_here", _allow)
    env = make_env(profile=profile, is_elevated=False)
    result = action_for("compress-drive-q").run(  # type: ignore[union-attr]
        item("compress-drive-q"), env
    )
    assert result.outcome is Outcome.SKIPPED
    assert wof.file_algo(photos / "core.dll") is None


def test_drive_action_says_when_something_was_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "Users" / "me"
    photos = _program(tmp_path / "Photos")
    settings = Settings(path=profile / "AppData" / "Local" / "CryoSpace" / "settings.json")
    settings.extra_folders = [str(photos)]
    settings.save()
    monkeypatch.setattr(folders, "refusal_here", lambda f, taken: folders.SYSTEM)
    drive = tmp_path.drive[:1]
    result = action_for(scope.item_id(drive)).run(  # type: ignore[union-attr]
        item(scope.item_id(drive)), make_env(profile=profile, is_elevated=False)
    )
    assert result.outcome is Outcome.SKIPPED
    assert result.message is not None and "1 项这次没能压缩" in result.message.zh
    assert wof.file_algo(photos / "core.dll") is None


def test_bad_drive_id_fails_without_touching_anything(tmp_path: Path) -> None:
    result = action_for("compress-drive-").run(  # type: ignore[union-attr]
        item("compress-drive-"), make_env(profile=tmp_path, is_elevated=False)
    )
    assert result.outcome is Outcome.FAILED


# --- the compression page's one click covers them too -------------------------------------


def test_one_click_also_compresses_programs_on_other_drives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cryospace.gui import engine

    tool = _program(tmp_path / "Program Files" / "Tool")
    monkeypatch.setattr(engine, "_other_drive_programs", lambda: [tool])
    monkeypatch.setattr(engine, "_compress_software", lambda progress, lang: ["system"])
    monkeypatch.setattr(engine, "_games", lambda: [])
    monkeypatch.setattr(engine, "app_language", lambda: "zh")  # not the machine's language
    said: list[str] = []
    lines = engine._compress_all(said.append)
    assert lines[0] == "system" and lines[1].startswith("Tool: 已压缩")
    assert wof.file_algo(tool / "core.dll") is Algo.XPRESS16K
    assert soft_key(tool) in State.load().entries


def test_making_room_compresses_such_a_program_without_admin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cryospace.gui import engine

    tool = _program(tmp_path / "Program Files" / "Tool")
    monkeypatch.setattr(engine, "_other_drive_programs", lambda: [tool])
    monkeypatch.setattr(engine, "_programs", lambda: [tool])
    monkeypatch.setattr(engine, "_games", lambda: [])
    monkeypatch.setattr(engine, "_free", lambda drive: 0)

    def no_admin(progress: Any, lang: str) -> list[str]:
        raise AssertionError("asked for admin rights")

    monkeypatch.setattr(engine, "_compress_software", no_admin)
    engine._make_room(tmp_path.drive[:1], 10, lambda text: None)
    assert wof.file_algo(tool / "core.dll") is Algo.XPRESS16K


# --- one line on the result page -----------------------------------------------------------


def _r(item_id: str, outcome: Outcome, freed: int | None = None, note: Any = None) -> Any:
    from cryospace.clean.actions import ActionResult
    from cryospace.model import Text

    message = Text(note, f"en:{note}") if isinstance(note, str) else note
    return ActionResult(item_id, outcome, freed, message)


def _no_software() -> Any:
    from cryospace.model import Text

    return Text("没有需要压缩的软件", "nothing to compress")  # the software action's own words


def test_results_of_the_one_row_are_shown_as_one() -> None:
    temp = _r("user-temp", Outcome.DONE, 5)
    soft = _r("compress-software", Outcome.DONE, 300)
    drive = _r("compress-drive-c", Outcome.SKIPPED, None, scope.NOTHING)
    merged = scope.merge_results([temp, soft, drive])
    assert merged == [temp, _r("compress-drive-c", Outcome.DONE, 300)]


def test_merged_result_adds_up_and_keeps_the_notes() -> None:
    soft = _r("compress-software", Outcome.PARTIAL, 300, "2 个正在运行的软件已跳过")
    drive = _r("compress-drive-c", Outcome.DONE, 200, "1 款游戏压缩后会变慢")
    [one] = scope.merge_results([soft, drive])
    assert one.item_id == "compress-drive-c" and one.outcome is Outcome.PARTIAL
    assert one.freed_bytes == 500
    assert one.message is not None
    assert one.message.zh == "2 个正在运行的软件已跳过；1 款游戏压缩后会变慢"


def test_merged_result_when_admin_was_refused() -> None:
    soft = _r("compress-software", Outcome.SKIPPED_NO_ADMIN, None, "没有获得管理员授权")
    done = _r("compress-drive-c", Outcome.DONE, 200)
    idle = _r("compress-drive-c", Outcome.SKIPPED, None, scope.NOTHING)
    [partly] = scope.merge_results([soft, done])
    assert partly.outcome is Outcome.PARTIAL and partly.freed_bytes == 200
    [refused] = scope.merge_results([soft, idle])
    assert refused.outcome is Outcome.SKIPPED_NO_ADMIN
    assert refused.message is not None and refused.message.zh == "没有获得管理员授权"


def test_nothing_to_do_anywhere_is_one_skipped_line() -> None:
    soft = _r("compress-software", Outcome.SKIPPED, None, _no_software())
    drive = _r("compress-drive-c", Outcome.SKIPPED, None, scope.NOTHING)
    [one] = scope.merge_results([soft, drive])
    assert one.outcome is Outcome.SKIPPED and one.message == scope.NOTHING


def test_a_lone_compression_result_is_left_alone() -> None:
    drive = _r("compress-drive-e", Outcome.DONE, 200)
    soft = _r("compress-software", Outcome.DONE, 300)
    assert scope.merge_results([drive]) == [drive]
    assert scope.merge_results([soft]) == [soft]
