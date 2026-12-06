"""How much compressing a thing will be felt, in three grades shown next to its name.

Transparent compression never changes what a file contains, and reading a compressed file is
cheap. Writing is the catch: the moment a compressed file is changed, Windows first turns the
whole file back into its full, uncompressed self. For a small file nobody notices. For a
40 GB virtual-machine disk it means minutes of waiting, 40 GB of free space needed on the
spot, and the saving gone again. So the grade comes from what is inside:

* big files that are rewritten in place (virtual-machine disks, databases, mail stores), or
  any very big file that was edited in the last two weeks: **high**;
* games (loading may get a little slower; each is benchmarked first), and folders where a lot
  is edited in place: **medium**;
* everything else: **low**. A folder that mostly gets new files (downloads, caches) is low
  too: new files are simply stored uncompressed, so nothing slows down, the saving just
  shrinks.

"Edited" means changed at least a day after the file was created: a file that was downloaded
or installed last week is new, not edited.
"""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from cryospace import win32
from cryospace.display import gb
from cryospace.model import Text

BIG = 100_000_000  # a rewritten-in-place file this size is felt
VERY_BIG = 1_000_000_000
JUST_NOW_DAYS = 14
RECENT_DAYS = 30
BUSY_SHARE = 0.25  # this much of the folder was edited in place in the last month
NEW_SHARE = 0.50  # this much of the folder is new or replaced in the last month
MEDIA_SHARE = 0.70
EDITED_AFTER = 86400.0  # changed this long after it was created: edited, not just written

# Files programs keep open and rewrite piece by piece.
REWRITTEN = frozenset(
    {
        # virtual-machine disks and memory
        ".vmdk", ".vhd", ".vhdx", ".avhdx", ".vdi", ".qcow2", ".vmem", ".vmss", ".vmsn", ".hdd",
        # databases and mail stores
        ".mdf", ".ldf", ".ndf", ".pst", ".ost", ".edb", ".sqlite", ".sqlite3", ".db", ".mdb",
        ".accdb", ".ibd",
    }
)  # fmt: skip
# Already compressed by their own format: compressing again saves next to nothing.
MEDIA = frozenset(
    {
        ".mp4", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm", ".m4v",
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic",
        ".mp3", ".flac", ".aac", ".m4a", ".ogg", ".wma",
        ".zip", ".7z", ".rar", ".gz", ".xz", ".zst", ".cab",
    }
)  # fmt: skip


class Level(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


LABELS = {
    Level.LOW: Text("影响小", "Low impact"),
    Level.MEDIUM: Text("有些影响", "Some impact"),
    Level.HIGH: Text("影响大", "High impact"),
}
PENDING = Text("评估中…", "checking…")


@dataclass(frozen=True)
class Impact:
    level: Level
    detail: Text  # what the person will notice, in plain words

    @property
    def label(self) -> Text:
        return LABELS[self.level]

    @property
    def worth_reading(self) -> bool:
        """Does the detail say more than "nothing changes"? (Then it is shown under the row;
        otherwise it stays in the badge's tooltip.)"""
        return self.level is not Level.LOW or self.detail not in (PROGRAM.detail, QUIET.detail)


@dataclass
class Survey:
    """What a look through a folder found."""

    bytes: int = 0
    new_bytes: int = 0  # written in the last month (new, replaced or edited)
    edited_bytes: int = 0  # edited in place in the last month
    media_bytes: int = 0
    rewritten: list[tuple[str, int]] = field(default_factory=list)  # (file name, size)
    edited_giants: list[tuple[str, int]] = field(default_factory=list)  # very big, just edited


def survey(folder: Path | str, now: float | None = None) -> Survey:
    """Look at every file's name, size and date (never its contents). Links are not entered."""
    now = time.time() if now is None else now
    found = Survey()
    stack = [win32.long_path(folder)]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            if stat.S_ISDIR(info.st_mode):
                stack.append(entry.path)
                continue
            size, age = info.st_size, (now - info.st_mtime) / 86400
            created = getattr(info, "st_birthtime", info.st_ctime)  # creation time on Windows
            edited = info.st_mtime - created >= EDITED_AFTER
            suffix = os.path.splitext(entry.name)[1].lower()
            found.bytes += size
            if age <= RECENT_DAYS:
                found.new_bytes += size
                if edited:
                    found.edited_bytes += size
            if suffix in MEDIA:
                found.media_bytes += size
            if suffix in REWRITTEN and size >= BIG:
                found.rewritten.append((entry.name, size))
            elif size >= VERY_BIG and age <= JUST_NOW_DAYS and edited:
                found.edited_giants.append((entry.name, size))
    found.rewritten.sort(key=lambda pair: -pair[1])
    found.edited_giants.sort(key=lambda pair: -pair[1])
    return found


def _examples(files: list[tuple[str, int]], lang: str) -> str:
    shown = [
        f"{name}（{gb(size)}）" if lang == "zh" else f"{name} ({gb(size)})"
        for name, size in files[:2]
    ]
    more = len(files) - len(shown)
    joined = ("、" if lang == "zh" else ", ").join(shown)
    if more > 0:
        joined += f" 等 {len(files)} 个" if lang == "zh" else f" and {more} more"
    return joined


def _high(files: list[tuple[str, int]], rewritten: bool) -> Impact:
    biggest = gb(files[0][1])
    what_zh = (
        "虚拟机磁盘、数据库这类会被不断改写的大文件"
        if rewritten
        else "最近两周还被改写过的超大文件"
    )
    what_en = (
        "big files that are rewritten all the time (virtual-machine disks, databases)"
        if rewritten
        else "very big files that were edited in the last two weeks"
    )
    zh = (
        f"里面有{what_zh}：{_examples(files, 'zh')}。这类文件只要被改动一下，Windows 就得先把"
        f"整个文件解压回原样：打开或保存时会卡很久，还要当场腾出和文件一样大的空间"
        f"（最大的一个要 {biggest}），省下的空间也马上还回去。建议不要压缩它。"
    )
    en = (
        f"It holds {what_en}: {_examples(files, 'en')}. As soon as such a file is changed, "
        f"Windows first turns the whole file back to full size: opening or saving stalls for a "
        f"long time, that much free space is needed on the spot (up to {biggest}), and the "
        f"saving is gone again. Better not to compress it."
    )
    return Impact(Level.HIGH, Text(zh, en))


GAME = Impact(
    Level.MEDIUM,
    Text(
        "游戏加载可能慢一点。压缩前会先在你的电脑上测速，会明显变慢的不压；"
        "以后游戏更新下来的新文件不会自动压缩。",
        "Loading may get a little slower. Each game is benchmarked on this PC first and left "
        "alone if it would be noticeably slower; files from later updates are not compressed.",
    ),
)
PROGRAM = Impact(
    Level.LOW,
    Text(
        "用起来和以前一样，实测大多数软件启动反而更快。",
        "Works as before; most programs even start faster in our tests.",
    ),
)
QUIET = Impact(
    Level.LOW,
    Text("里面的文件很少改动，用起来和以前一样。", "Its files rarely change; it works as before."),
)
MEDIA_NOTE = Text(
    "不过里面大多是视频、图片、音乐或压缩包，本来就压过，基本省不了空间。",
    "But it is mostly video, pictures, music or archives, which are compressed already: "
    "there is next to nothing to save.",
)


def grade(kind: str, found: Survey | None) -> Impact:
    """``kind``: programs / games / folders (as the compression page names them). Games are
    graded without a look inside (``found`` may be None)."""
    if found is not None and found.rewritten:
        return _high(found.rewritten, rewritten=True)
    if found is not None and found.edited_giants:
        return _high(found.edited_giants, rewritten=False)
    if kind == "games":
        return GAME
    base = PROGRAM if kind == "programs" else QUIET
    if found is None or not found.bytes:
        return base
    edited = found.edited_bytes / found.bytes
    if found.bytes >= BIG and edited >= BUSY_SHARE:
        percent = round(edited * 100)
        return Impact(
            Level.MEDIUM,
            Text(
                f"里面的文件经常被改写（最近一个月改写过的约占 {percent}%）。文件一改写就会变回"
                "不压缩：保存比较大的文件时会慢一点，省下的空间也会慢慢还回去。",
                f"Its files are edited a lot (about {percent}% in the last month). An edited "
                "file goes back to uncompressed: saving bigger files is a little slower and the "
                "saving shrinks over time.",
            ),
        )
    notes = []
    if kind == "folders" and found.bytes >= BIG and found.new_bytes / found.bytes >= NEW_SHARE:
        percent = round(found.new_bytes / found.bytes * 100)
        notes.append(
            Text(
                f"用起来没有影响。不过里面的东西更新得很勤（最近一个月新增或换过的约占 "
                f"{percent}%），新文件不会自动压缩，所以省下的空间会慢慢变少。",
                f"Nothing gets slower. But its contents turn over quickly (about {percent}% is "
                "new or replaced in the last month) and new files are not compressed, so the "
                "saving shrinks over time.",
            )
        )
    if found.media_bytes / found.bytes >= MEDIA_SHARE:
        notes.append(MEDIA_NOTE)
    if not notes:
        return base
    first = (
        notes[0]
        if notes[0] is not MEDIA_NOTE
        else Text(base.detail.zh + MEDIA_NOTE.zh, f"{base.detail.en} {MEDIA_NOTE.en}")
    )
    rest = notes[1:] if notes[0] is not MEDIA_NOTE else []
    zh = first.zh + "".join(n.zh for n in rest)
    en = " ".join([first.en, *(n.en for n in rest)])
    return Impact(Level.LOW, Text(zh, en))


def grade_path(path: Path | str, kind: str, now: float | None = None) -> Impact:
    return grade(kind, None if kind == "games" else survey(path, now))
