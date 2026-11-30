"""Steam games that haven't been played for a while: candidates to uninstall."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from cryospace import steam
from cryospace.model import Category, ScanContext, ScanItem, Status, Text
from cryospace.steam_cloud import CloudStatus, cloud_status

MIN_IDLE_DAYS = 30
ASSUMED_BITS_PER_SECOND = 100_000_000  # no reliable download history in Steam's files

CLOUD_TEXT = {
    CloudStatus.SYNCED: ("云存档已同步（{n} 个文件）", "cloud saves synced ({n} files)"),
    CloudStatus.NONE: ("没有云存档，卸载前请确认存档", "no cloud saves; check your saves first"),
    CloudStatus.UNKNOWN: ("云存档可能没同步完", "cloud saves may not be fully synced"),
}


def redownload_minutes(size: int) -> int:
    return max(1, round(size * 8 / ASSUMED_BITS_PER_SECOND / 60))


def caveat_for(steam_root: Path, game: steam.SteamGame) -> Text:
    status, n = cloud_status(steam_root, game.app_id)
    zh, en = CLOUD_TEXT[status]
    minutes = redownload_minutes(game.size_on_disk)
    return Text(
        f"{zh.format(n=n)}；想再玩需要重新下载，约 {minutes} 分钟（按 100 Mbps 估算）。",
        f"{en.format(n=n)}; re-downloading takes about {minutes} min (at 100 Mbps).",
    )


class UninstallCandidateSource:
    def scan(self, ctx: ScanContext) -> Iterator[ScanItem]:
        if ctx.steam_root is None:
            return
        candidates = []
        for game in steam.load_games(ctx.steam_root):
            if game.drive != ctx.drive.upper():
                continue
            if game.last_played is None:
                days = None
            else:
                days = (ctx.now - game.last_played).days
                if days < MIN_IDLE_DAYS:
                    continue
            candidates.append((game, days))
        candidates.sort(key=lambda gd: gd[0].size_on_disk, reverse=True)
        for game, days in candidates:
            if days is None:
                explanation = Text("从未玩过。", "Never played.")
            else:
                explanation = Text(f"已经 {days} 天没玩了。", f"Not played for {days} days.")
            yield ScanItem(
                id=f"uninstall-{game.app_id}",
                category=Category.UNINSTALL,
                title=Text(game.name, game.name),
                explanation=explanation,
                bytes=game.size_on_disk,
                status=Status.MEASURED,
                default_checked=False,
                permanent=True,
                frees_drive=game.drive,
                caveat=caveat_for(ctx.steam_root, game),
            )
