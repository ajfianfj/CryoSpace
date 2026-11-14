"""Steam games that haven't been played for a while: candidates to uninstall."""

from __future__ import annotations

from collections.abc import Iterator

from cryospace import steam
from cryospace.model import Category, ScanContext, ScanItem, Status, Text

MIN_IDLE_DAYS = 30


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
                caveat=Text("想再玩时需要重新下载。", "You'll need to download it again to play."),
            )
