"""Render README screenshots and the demo GIF offscreen, from made-up example data.

    python scripts/make_screenshots.py

Writes docs/images/*.png and docs/images/demo.gif. No real paths, games or user data are
used: every number and name below is an example.
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

# Settings and records go to a throw-away folder, never the real ones.
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="cryospace-shots-")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from cryospace import steam
from cryospace.clean.actions import ActionResult, Outcome
from cryospace.clean.executor import RunResult
from cryospace.compress import impact
from cryospace.compress.impact import Impact
from cryospace.compress.state import Entry, State
from cryospace.gui import theme
from cryospace.gui.dialogs.make_room import MakeRoomDialog
from cryospace.gui.engine import Engine
from cryospace.gui.pages.compress import CompressServices
from cryospace.gui.pages.transfer import TransferPage, TransferServices
from cryospace.gui.shell import Shell
from cryospace.model import Category, CommandResult, ScanContext, ScanItem, Status, Text
from cryospace.scanner import DriveSummary, Scanner, ScanReport
from cryospace.settings import Settings
from cryospace.transfer import candidates
from cryospace.transfer.candidates import Candidate
from cryospace.transfer.mover import Entry as TransferEntry

GB = 1_000_000_000
OUT = Path(__file__).resolve().parent.parent / "docs" / "images"
SIZE = (960, 620)


class _NoRunner:
    def run(self, exe: str, args: object, timeout: float) -> CommandResult:
        return CommandResult(1, "")


def _item(
    item_id: str,
    category: Category,
    title: tuple[str, str],
    explanation: tuple[str, str],
    size: int,
    checked: bool,
    *,
    permanent: bool = False,
    status: Status = Status.MEASURED,
    caveat: tuple[str, str] | None = None,
) -> ScanItem:
    return ScanItem(
        item_id,
        category,
        Text(*title),
        Text(*explanation),
        size,
        status,
        checked,
        permanent,
        "C",
        Text(*caveat) if caveat else None,
    )


def example_report() -> tuple[ScanContext, ScanReport]:
    items = [
        _item(
            "user-temp",
            Category.SAFE_DELETE,
            ("用户临时文件", "Your temporary files"),
            (
                "程序运行时留下的临时文件，只算一天以上没动过的。",
                "Leftovers programs write while running; only files untouched for a day.",
            ),
            6_400_000_000,
            True,
        ),
        _item(
            "wu-download",
            Category.SAFE_DELETE,
            ("已安装更新的下载包", "Downloaded updates"),
            (
                "Windows 更新装好后留下的安装包，需要时会重新下载。",
                "Update packages kept after installing; downloaded again if needed.",
            ),
            2_100_000_000,
            True,
        ),
        _item(
            "installer-leftovers",
            Category.SAFE_DELETE,
            ("安装程序残留", "Installer leftovers"),
            ("软件装好后没清掉的安装文件。", "Setup files installers didn't clean up."),
            1_300_000_000,
            True,
        ),
        _item(
            "shader-nvidia",
            Category.SHADER_CACHE,
            ("NVIDIA 着色器缓存", "NVIDIA shader cache"),
            (
                "显卡为游戏预先编译好的画面程序，会自动重新生成。",
                "Graphics programs your GPU compiled for games; rebuilt automatically.",
            ),
            2_800_000_000,
            False,
            caveat=("清理后游戏首次启动会卡顿。", "Games stutter on their first launch."),
        ),
        _item(
            "hiberfil-reduced",
            Category.SYSTEM,
            ("缩小休眠文件", "Shrink the hibernation file"),
            ("改成精简模式后快速启动仍然可用。", "Fast startup keeps working."),
            3_200_000_000,
            False,
            status=Status.ESTIMATED,
        ),
        _item(
            "restore-points",
            Category.SYSTEM,
            ("系统还原点", "System restore points"),
            ("保留最新的一个，删除更早的。", "Keeps the newest one, deletes older ones."),
            11_500_000_000,
            False,
            permanent=True,
        ),
        _item(
            "windows-old",
            Category.SYSTEM,
            ("旧版 Windows（Windows.old）", "Previous Windows (Windows.old)"),
            (
                "升级时留下的旧系统备份，删掉后不能退回旧版本。",
                "Your old Windows kept after an upgrade; no rollback afterwards.",
            ),
            18_900_000_000,
            False,
            permanent=True,
        ),
        _item(
            "compress-software",
            Category.COMPRESSION,
            ("压缩已安装的软件", "Compress installed software"),
            (
                "透明压缩，打开方式不变，大多数软件反而更快。",
                "Transparent compression; most programs open faster.",
            ),
            9_600_000_000,
            True,
            status=Status.ESTIMATED,
        ),
        _item(
            "compress-drive-c",
            Category.COMPRESSION,
            ("一键压缩 C 盘里的所有软件", "Compress everything on drive C:"),
            (
                "会压缩这个盘上的 34 个软件、2 款 Steam 游戏、1 个你添加的文件夹，"
                "白名单里的 1 项不动。打开方式不变，随时可以解压；游戏会先测速，会变慢的不压。",
                "Compresses 34 programs, 2 Steam games and 1 added folder on this drive; the "
                "1 item on the do-not-compress list is left alone. Everything opens the same "
                "way and can be undone; games are benchmarked first.",
            ),
            1_900_000_000,
            True,
            status=Status.ESTIMATED,
        ),
        _item(
            "uninstall-1",
            Category.UNINSTALL,
            ("Starfall Odyssey", "Starfall Odyssey"),
            ("已经 142 天没玩了。", "Not played for 142 days."),
            78_000_000_000,
            False,
            permanent=True,
            caveat=(
                "云存档已同步（12 个文件）；重新下载约 104 分钟（按 100 Mbps 估算）。",
                "Cloud saves synced (12 files); re-download about 104 min at 100 Mbps.",
            ),
        ),
        _item(
            "uninstall-2",
            Category.UNINSTALL,
            ("Iron Valley Racing", "Iron Valley Racing"),
            ("已经 61 天没玩了。", "Not played for 61 days."),
            34_000_000_000,
            False,
            permanent=True,
            caveat=(
                "没有云存档，卸载前请确认存档；重新下载约 45 分钟。",
                "No cloud saves - check your saves first; re-download about 45 min.",
            ),
        ),
    ]
    ctx = ScanContext("C", {"SYSTEMDRIVE": "C:"}, False, _NoRunner(), datetime.now(UTC))
    drive = DriveSummary("C", 238 * GB, 21 * GB, 112_000_000_000, 4)

    class Fixed:
        def scan(self, c: ScanContext) -> list[ScanItem]:
            return items

    return ctx, Scanner([Fixed()]).run_with_drive(ctx, drive)


def example_engine() -> Engine:
    ctx, report = example_report()

    def clean(report_: object, ctx_: object, selected: list[str], *rest: object) -> RunResult:
        sizes = {i.id: i.bytes or 0 for i in report.items}
        results = [ActionResult(i, Outcome.DONE, sizes[i]) for i in selected]
        freed = sum(sizes[i] for i in selected)
        return RunResult("C", results, {"C": 21 * GB}, {"C": 21 * GB + freed}, True)

    return Engine(
        scan=lambda d: (ctx, report),
        drives=lambda: ["C"],
        system_free=lambda: 21 * GB,
        default_drive=lambda: "C",
        clean=clean,
        cloud_statuses=lambda r, c: {},
        lookup=lambda text: ("Starfall Odyssey II", 95 * GB),
    )


def example_impact(path: Path, kind: str) -> Impact:
    """Made-up grades for the screenshots: a folder of virtual machines is the hard case."""
    if path.name == "VMs":
        return impact.grade(
            kind, impact.Survey(bytes=130 * GB, rewritten=[("Win11.vmdk", 80 * GB)])
        )
    if path.name == "2019":
        return impact.grade(kind, impact.Survey(bytes=40 * GB, media_bytes=38 * GB))
    return impact.grade(kind, impact.Survey(bytes=5 * GB) if kind != "games" else None)


def example_compress() -> CompressServices:
    state = State(Path(os.environ.get("TEMP", ".")) / "cryospace-screenshot-state.json")
    state.entries.clear()
    state.record(
        Entry(
            "soft:C:\\Program Files\\Office Suite",
            "C:\\Program Files\\Office Suite",
            "XPRESS16K",
            4_700_000_000,
            2_070_000_000,
            datetime.now(UTC),
        )
    )
    return CompressServices(
        programs=lambda: [
            Path("C:\\Program Files\\Office Suite"),
            Path("C:\\Program Files\\Photo Studio"),
            Path("C:\\Users\\you\\AppData\\Local\\Programs\\Code Editor"),
        ],
        games=lambda: [
            steam.SteamGame(
                1, "Starfall Odyssey", Path("C:\\Games\\SO"), Path("C:\\Games"), 78 * GB, None
            ),
            steam.SteamGame(
                2, "Pixel Farm", Path("C:\\Games\\PF"), Path("C:\\Games"), 2 * GB, None
            ),
        ],
        state=lambda: state,
        compress_all=lambda progress: [],
        decompress=lambda key, progress: None,
        impact=example_impact,
    )


def example_transfer(lang: str) -> TransferServices:
    zh = lang == "zh"

    def row(
        path: str, kind: str, size: int, *, admin: bool = False, zh_name: str = ""
    ) -> Candidate:
        name = Path(path).name
        shown = f"{zh_name}（{name}）" if zh and zh_name else name
        return Candidate(Path(path), shown, kind, size, None, admin)

    rows = [
        row("C:\\Program Files\\Photo Studio", "program", 4 * GB, admin=True),
        row("C:\\Users\\you\\AppData\\Local\\Programs\\Code Editor", "program", 1 * GB),
        row("C:\\Users\\you\\Downloads", "personal", 23 * GB, zh_name="下载"),
        row("C:\\Users\\you\\Videos", "personal", 12 * GB, zh_name="视频"),
        row("C:\\Users\\you\\Documents", "personal", 3 * GB, zh_name="文档"),
        row("C:\\Recordings", "other", 8 * GB),
        Candidate(Path("C:\\Program Files\\Guard"), "Guard", "program", 0, candidates.SERVICE),
        Candidate(Path("C:\\Users\\you\\OneDrive"), "OneDrive", "personal", 0, candidates.ONEDRIVE),
        Candidate(Path("C:\\Steam"), "Steam", "other", 0, candidates.STEAM),
    ]
    moved = [
        TransferEntry(
            "C:\\Games\\Old Launcher",
            "E:\\CryoSpace Moved\\C\\Games\\Old Launcher",
            3 * GB,
            "moved",
            datetime.now(UTC),
        )
    ]
    return TransferServices(
        scan=lambda drive, progress: rows,
        targets=lambda drive: [("E", 120 * GB), ("D", 30 * GB)],
        moved=lambda drive: moved,
        move=lambda paths, target, progress: [],
        move_back=lambda src, progress: "",
        check=lambda folder: Candidate(folder, folder.name, "added", GB),
    )


def _settle(app: QApplication) -> None:
    for _ in range(40):
        app.processEvents()


def shoot(app: QApplication, lang: str, dark: bool) -> list[Path]:
    app.setStyleSheet(theme.stylesheet(dark))
    shell = Shell(lang, example_engine())
    shell.home.colors = theme.palette(dark)
    shell.compress_services = example_compress()
    shell.window.resize(*SIZE)
    shell.window.show()
    shell.start()
    while shell.report is None:
        app.processEvents()
    suffix = f"{lang}-{'dark' if dark else 'light'}"
    shots = []

    def save(name: str) -> None:
        _settle(app)
        path = OUT / f"{name}-{suffix}.png"
        shell.window.grab().save(str(path))
        shots.append(path)

    save("home")

    # "Install a new game, make room": the store lookup, then the checklist it opens.
    dialog = MakeRoomDialog(lang, shell.engine.lookup)
    dialog.input.setText("https://store.steampowered.com/app/1/")
    dialog.look_up()
    while dialog.value is None:
        app.processEvents()
    dialog.resize(560, dialog.sizeHint().height())
    dialog.show()
    _settle(app)
    path = OUT / f"make-room-{suffix}.png"
    dialog.grab().save(str(path))
    dialog.close()

    class Answered:
        def __init__(self, *args: object) -> None:
            self.value = dialog.value

        def exec(self) -> int:
            return 1

    shell.make_room_factory = Answered
    shell.make_room()
    save("make-room-checklist")
    shell.window.home()
    shell.open_checklist()
    save("checklist")
    ctx, report = example_report()
    shell.checklist.boxes["hiberfil-reduced"].setChecked(True)
    run = example_engine().clean(report, ctx, shell.checklist.ticked())
    shell._cleaned(run, report)
    save("result")
    shell.window.home()
    settings = Settings.load()
    settings.extra_folders = [r"D:\Photos\2019", r"D:\VMs"]
    settings.overrides = {"game:2": "never"}
    settings.save()
    shell.open_compress()
    save("compress")
    shell.window.home()
    shell.transfer_services = example_transfer(lang)
    shell.open_transfer()
    page = shell.window.stack.currentWidget()
    assert isinstance(page, TransferPage)
    while page.tabs.count() != 3:
        app.processEvents()
    page.boxes["C:\\Users\\you\\Downloads"].setChecked(True)
    page.boxes["C:\\Recordings"].setChecked(True)
    save("transfer")
    shell.window.close()
    return shots


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv[:1])
    font = QFont()
    font.setFamilies(theme.FONT_FAMILIES)
    font.setPointSizeF(theme.BODY_PT)
    app.setFont(font)
    frames: list[Path] = []
    for lang in ("zh", "en"):
        for dark in (False, True):
            shots = shoot(app, lang, dark)
            if lang == "en" and not dark:
                frames = shots
    from PIL import Image

    images = [Image.open(p).convert("P", palette=Image.Palette.ADAPTIVE) for p in frames]
    images[0].save(
        OUT / "demo.gif",
        save_all=True,
        append_images=images[1:],
        duration=2200,
        loop=0,
        optimize=True,
    )
    print(f"wrote {len(list(OUT.glob('*.png')))} screenshots and demo.gif to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
