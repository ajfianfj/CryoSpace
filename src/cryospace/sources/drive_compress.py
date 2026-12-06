"""The checklist row "compress everything on this drive" (see ``compress.scope``)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from cryospace import steam, wof
from cryospace.compress import impact, scope
from cryospace.compress.folders import folder_key
from cryospace.compress.games import game_key
from cryospace.compress.software import soft_key
from cryospace.compress.state import State
from cryospace.model import Category, ScanContext, ScanItem, Status, Text
from cryospace.settings import Settings
from cryospace.sizer import measure
from cryospace.sources.software import (
    ALREADY_COMPRESSED,
    SOFTWARE_RATIO,
    SoftwareCompressionEstimateSource,
)

NOTHING = Text(
    "这个盘上还没有找到可以压缩的软件或 Steam 游戏。可以点下面的按钮，把想压缩的文件夹加进来。",
    "No programs or Steam games found on this drive yet. Use the button below to add folders.",
)


def _explanation(programs: int, games: int, folders: int, never: int) -> Text:
    zh = (
        f"会压缩这个盘上的 {programs} 个软件、{games} 款 Steam 游戏、{folders} 个你添加的文件夹，"
        f"白名单里的 {never} 项不动。用的是 Windows 自带的透明压缩：打开方式不变，随时可以解压；"
        "游戏会先测速，会变慢的不压。"
    )
    en = (
        f"Compresses {programs} programs, {games} Steam games and {folders} added folders on "
        f"this drive; the {never} items on the do-not-compress list are left alone. Windows' "
        "built-in transparent compression: everything opens the same way and can be undone; "
        "games are benchmarked first and skipped if they would load slower."
    )
    if games:
        zh += "估算不含游戏（要测速后才知道）。"
        en += " The estimate leaves games out (known only after the benchmark)."
    return Text(zh, en)


def _slow(new_games: int) -> Text:
    return Text(
        f"有 {new_games} 款游戏还没压缩过，每款都要先测速再压缩，游戏大的话可能要几十分钟。",
        f"{new_games} games have not been compressed yet; each is benchmarked first, which "
        "can take tens of minutes for big games.",
    )


def _caveat(new_games: int, hard: list[str]) -> Text | None:
    parts = []
    if hard:
        names_zh, names_en = "、".join(hard[:3]), ", ".join(hard[:3])
        parts.append(
            Text(
                f"有 {len(hard)} 项压缩后影响大（{names_zh}）：里面有会被不断改写的大文件，"
                "压缩后打开和保存会卡很久。建议点下面的按钮把它们去掉。",
                f"{len(hard)} would be hit hard by compression ({names_en}): they hold big "
                "files that are rewritten all the time, and opening or saving would stall. "
                "Use the button below to leave them out.",
            )
        )
    if new_games:
        parts.append(_slow(new_games))
    if not parts:
        return None
    return Text("".join(p.zh for p in parts), " ".join(p.en for p in parts))


class DriveCompressionSource:
    def __init__(self, software: SoftwareCompressionEstimateSource) -> None:
        self.software = software

    @staticmethod
    def load_default() -> DriveCompressionSource:
        return DriveCompressionSource(SoftwareCompressionEstimateSource.load_default())

    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        drive = ctx.drive.upper()
        if not wof.supported(f"{drive}:\\"):
            return
        local = ctx.expand("%LOCALAPPDATA%")
        data = (local or Path.home()) / "CryoSpace"
        settings = Settings.load(data / "settings.json")
        state = State.load(data / "compressed.json")
        games = steam.load_games(ctx.steam_root) if ctx.steam_root else []
        here = scope.drive_scope(
            drive,
            self.software.other_drive_folders(drive, ctx),
            games,
            [f for f in settings.extra_folders if Path(f).is_dir()],
        )
        # The system drive's own program folders belong to "compress-software"; they are
        # only counted here so the row describes everything it will compress.
        steam_root = str(ctx.steam_root).lower() if ctx.steam_root else None
        system = (
            [f for f in self.software.program_folders(ctx) if str(f).lower() != steam_root]
            if drive == ctx.system_drive
            else []
        )

        def wanted(key: str) -> bool:
            return settings.mode_for(key) != "never"

        measured = [
            *(p for p in here.programs if wanted(soft_key(p))),
            *(f for f in here.folders if wanted(folder_key(f))),
        ]
        total = 0
        hard: list[str] = []  # would be hit hard by compression (see compress.impact)
        own_programs = {str(p) for p in here.programs}
        for folder in measured:
            r = measure(folder)
            if not (r.logical_bytes and r.bytes < ALREADY_COMPRESSED * r.logical_bytes):
                total += r.bytes
            kind = "programs" if str(folder) in own_programs else "folders"
            if impact.grade_path(folder, kind).level is impact.Level.HIGH:
                hard.append(folder.name)
        estimate = int(total * SOFTWARE_RATIO)
        game_keys = [game_key(g.app_id) for g in here.games]
        new_games = [k for k in game_keys if wanted(k) and k not in state.entries]
        keys = [
            *(soft_key(p) for p in [*system, *here.programs]),
            *game_keys,
            *(folder_key(f) for f in here.folders),
        ]
        yield ScanItem(
            id=scope.item_id(drive),
            category=Category.COMPRESSION,
            title=Text(
                f"一键压缩 {drive} 盘里的所有软件", f"Compress everything on drive {drive}:"
            ),
            explanation=(
                _explanation(
                    sum(wanted(soft_key(p)) for p in [*system, *here.programs]),
                    sum(wanted(k) for k in game_keys),
                    sum(wanted(folder_key(f)) for f in here.folders),
                    sum(not wanted(k) for k in keys),
                )
                if keys
                else NOTHING
            ),
            bytes=estimate or None,
            status=Status.ESTIMATED if estimate else Status.NOT_MEASURED,
            default_checked=bool(estimate or new_games),
            permanent=False,
            frees_drive=drive,
            caveat=_caveat(len(new_games), hard),
        )
