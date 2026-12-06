"""Moving, as the app does it: check again right before, move, tidy the records, and say
what happened in plain words. Used both by the window and by the elevated copy."""

from __future__ import annotations

import contextlib
import os
import secrets
from collections.abc import Callable, Sequence
from pathlib import Path

from cryospace import win32, wof
from cryospace.compress.folders import _inside, _norm
from cryospace.compress.state import State
from cryospace.display import gb
from cryospace.model import Text
from cryospace.sources.software import SoftwareCompressionEstimateSource
from cryospace.transfer import acl, candidates, mover
from cryospace.transfer.candidates import Places
from cryospace.transfer.mover import Journal, MoveResult

Progress = Callable[[str], None]

BAD_TARGET = Text(
    "目标盘不能用（要选另一个本地硬盘，而且格式要支持链接）",
    "that drive can't be used (pick another local hard drive whose format supports links)",
)
ROOT_TAKEN = Text(
    "目标盘上存放的文件夹不是管理员建的，为了安全不使用它",
    "the folder for moved programs on that drive was not made by an administrator",
)
NOT_OURS = Text("这不是 CryoSpace 搬走的", "not moved by CryoSpace")
OUTCOMES = {
    "no_space": Text("目标盘放不下", "not enough room on the other drive"),
    "in_use": Text(
        "里面有文件正在被使用，请先关掉相关的软件再试",
        "something in it is in use; close the programs using it and try again",
    ),
    "changed": Text(
        "搬的过程中里面的文件有变动，请先关掉正在用它的软件再试",
        "files in it changed during the move; close what is using it and try again",
    ),
    "has_links": candidates.LINKS_INSIDE,
    "copy_failed": Text("复制没有成功", "copying failed"),
    "verify_failed": Text(
        "复制出来的文件和原来的不完全一样，已放弃", "the copy was not identical, so it was dropped"
    ),
}


def describe(result: MoveResult, lang: str, detail: Text | None = None) -> str:
    """One line for the person: what happened to this folder."""
    zh = lang == "zh"
    name = result.src.name
    if result.outcome == "moved":
        line = (
            f"{name}：已搬走（{gb(result.bytes)}）" if zh else f"{name}: moved ({gb(result.bytes)})"
        )
    elif result.outcome == "returned":
        line = f"{name}：已搬回来" if zh else f"{name}: moved back"
    else:
        why = detail or OUTCOMES.get(result.outcome)
        text = why.for_lang(lang) if why else result.detail
        if zh:
            return f"{name}：没有搬——{text}。文件都还在原来的地方，没有动。"
        return f"{name}: not moved — {text}. Everything is still where it was."
    if result.leftover:
        line += (
            f"；旧的一份里有文件还被占用，暂时没删干净（{result.leftover}）。"
            "重启电脑后再打开这个页面会自动清掉，也可以手动删"
            if zh
            else f"; some old files are still in use and were left ({result.leftover}). They "
            "are removed when this page is opened after a restart, or delete them by hand"
        )
    return line


def free_bytes(drive: str) -> int:
    import shutil

    return shutil.disk_usage(f"{drive[:1]}:\\").free


def usable_target(src: Path, target: str) -> bool:
    letter = target[:1].upper()
    return (
        len(target) >= 1
        and letter.isalpha()
        and letter != src.drive[:1].upper()
        and letter in win32.fixed_drives()
        and wof.supported(f"{letter}:\\")
    )


def _probe(folder: Path) -> bool:
    """Can a folder be made here without admin rights? (Makes one and removes it at once.)"""
    probe = folder / f".cryospace-{secrets.token_hex(4)}"
    try:
        probe.mkdir()
    except OSError:
        return False
    with contextlib.suppress(OSError):
        probe.rmdir()
    return True


def root_path(target: str, *, admin: bool = False) -> Path:
    """The folder on ``target`` that holds moved things (or moved programs)."""
    name = mover.ADMIN_ROOT_NAME if admin else mover.ROOT_NAME
    return Path(f"{target[:1].upper()}:\\") / name


def user_root_ready(target: str) -> bool:
    """True if moved things can be put on ``target`` without admin rights."""
    root = root_path(target)
    if root.is_dir():
        return not mover.is_link(root) and _probe(root)
    return _probe(root.parent)


def prepare_user_root(target: str) -> bool:
    """Elevated: make the folder for moved things on a drive whose top level only
    administrators may write to, and let signed-in users use it."""
    root = root_path(target)
    if mover.is_link(root):
        return False
    try:
        root.mkdir(exist_ok=True)
        acl.set_dacl(root, acl.USER_ROOT)
    except OSError:
        return False
    return True


def prepare_admin_root(target: str) -> bool:
    """Elevated: the folder for moved programs, writable by administrators only. One that
    somebody else made beforehand is not trusted."""
    root = root_path(target, admin=True)
    try:
        if os.path.lexists(root):
            if mover.is_link(root) or not root.is_dir():
                return False
            if acl.owner(root) not in (acl.ADMINS, acl.SYSTEM):
                return False
        else:
            root.mkdir()
        acl.set_dacl(root, acl.ADMIN_ROOT)
    except OSError:
        return False
    return True


def needs_admin(src: Path, places: Places) -> bool:
    """Program Files, or any folder whose parent the user may not change."""
    return places.under_program_root(src) or not _probe(src.parent)


def forget_compression(src: Path, state_path: Path | None = None) -> None:
    """A moved folder's copy is stored uncompressed: drop its compression records."""
    state = State.load(state_path) if state_path else State.load()
    root = _norm(src)
    gone = [k for k, e in state.entries.items() if _inside(_norm(e.path), root)]
    for key in gone:
        state.remove(key)
    if gone:
        state.save()


def move_out(
    src: Path,
    target: str,
    places: Places,
    journal: Journal,
    *,
    elevated: bool = False,
    lang: str = "zh",
    progress: Progress | None = None,
    state_path: Path | None = None,
    services: Sequence[str] | None = None,
) -> tuple[MoveResult, Text | None]:
    """Move one folder to ``target``. Returns the result and, if it was refused before
    anything was tried, why (pass both to ``describe``)."""
    src = Path(os.path.abspath(src))
    source = SoftwareCompressionEstimateSource.load_default()
    reason = candidates.refusal(
        src,
        places,
        excluded=source.is_excluded,
        services=candidates.service_paths() if services is None else services,
        running=win32.running_exe_paths(),
    )
    if reason is None and not usable_target(src, target):
        reason = BAD_TARGET
    program = places.under_program_root(src)
    if reason is None and program and not (elevated and prepare_admin_root(target)):
        reason = ROOT_TAKEN
    if reason is not None:
        return MoveResult(src, "refused"), reason
    dst = mover.destination(src, target, admin=program)
    result = mover.move(
        src, dst, journal, win32.running_exe_paths(), free_bytes, progress=progress, lang=lang
    )
    if result.ok:
        forget_compression(src, state_path)
    return result, None


def expected_destination(src: Path, dst: Path) -> bool:
    """Is ``dst`` where CryoSpace itself would have put ``src``? (A journal is a file anyone
    could edit; the elevated copy only trusts entries that fit.)"""
    drive = dst.drive[:1]
    return any(_norm(dst) == _norm(mover.destination(src, drive, admin=a)) for a in (True, False))


def move_home(
    src: Path,
    places: Places,
    journal: Journal,
    *,
    lang: str = "zh",
    progress: Progress | None = None,
) -> tuple[MoveResult, Text | None]:
    """Bring a moved folder back."""
    src = Path(os.path.abspath(src))
    entry = journal.get(src)
    if entry is None or not expected_destination(src, Path(entry.dst)):
        return MoveResult(src, "refused"), NOT_OURS
    admin_copy = _norm(Path(entry.dst)) == _norm(mover.destination(src, entry.dst[:1], admin=True))
    if admin_copy and not places.under_program_root(src):
        return MoveResult(src, "refused"), candidates.SYSTEM
    result = mover.move_back(
        src, journal, win32.running_exe_paths(), free_bytes, progress=progress, lang=lang
    )
    return result, None


def back_needs_admin(src: Path, journal: Journal, places: Places) -> bool:
    entry = journal.get(src)
    if entry is None:
        return False
    return places.under_program_root(src) or not _probe(Path(src).parent)


def moved_entries(journal: Journal, drive: str | None = None) -> list[mover.Entry]:
    """What is moved right now (optionally: only what came from ``drive``)."""
    return [
        e
        for e in journal.entries.values()
        if e.state == "moved" and (drive is None or e.src[:1].upper() == drive[:1].upper())
    ]
