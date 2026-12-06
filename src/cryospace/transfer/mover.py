"""Move one folder to another drive and leave a junction where it was.

Design: docs/superpowers/specs/2026-12-06-transfer-design.md. The order is what keeps files
safe: copy, compare every file, and only then swap the original for a link. Until the swap,
any failure leaves the original untouched and removes the partial copy.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import stat
import sys
from collections.abc import Callable, Iterator, Sequence, Set
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryospace import win32
from cryospace.compress.software import is_running
from cryospace.model import CommandRunner, ProcessCommandRunner

ROOT_NAME = "CryoSpace Moved"
ADMIN_ROOT_NAME = "CryoSpace Moved Programs"  # written only by the elevated copy
HOLD_SUFFIX = ".cryospace-old"
BACK_SUFFIX = ".cryospace-back"
HEADROOM = 1_000_000_000  # left free on the receiving drive
COPY_TIMEOUT = 6 * 3600
HASH_WORKERS = max(2, min(8, os.cpu_count() or 2))

Progress = Callable[[str], None]


class CopyError(Exception):
    pass


def default_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return base / "CryoSpace" / "transfers.json"


def destination(src: Path | str, target_drive: str, *, admin: bool = False) -> Path:
    """Where ``src`` goes on ``target_drive``.

    User moves mirror the original path, so the folder is easy to recognise. Moves made with
    admin rights go one level under a root only administrators can write to, so nobody else
    can swap what a program's link points at."""
    full = Path(os.path.abspath(src))
    letter, parts = full.drive[:1].upper(), full.parts[1:]
    root = Path(f"{target_drive[:1].upper()}:\\")
    if admin:
        return root / ADMIN_ROOT_NAME / " - ".join([letter, *parts])
    return root.joinpath(ROOT_NAME, letter, *parts)


# --- the journal -----------------------------------------------------------------------------


@dataclass
class Entry:
    src: str
    dst: str
    bytes: int
    state: str  # copying / swapping / moved / returning
    when: datetime


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


@dataclass
class Journal:
    """What has been moved, and what was being moved if a run was cut short."""

    path: Path = field(default_factory=default_path)
    entries: dict[str, Entry] = field(default_factory=dict)

    @staticmethod
    def load(path: Path | None = None) -> Journal:
        journal = Journal(path or default_path())
        try:
            raw: Any = json.loads(journal.path.read_text(encoding="utf-8"))
            for item in raw["entries"]:
                entry = Entry(
                    str(item["src"]),
                    str(item["dst"]),
                    int(item["bytes"]),
                    str(item["state"]),
                    datetime.fromisoformat(item["when"]),
                )
                journal.entries[_key(entry.src)] = entry
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return journal

    def save(self) -> None:
        data = {
            "entries": [
                {
                    "src": e.src,
                    "dst": e.dst,
                    "bytes": e.bytes,
                    "state": e.state,
                    "when": e.when.isoformat(),
                }
                for e in self.entries.values()
            ]
        }
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, src: Path | str) -> Entry | None:
        return self.entries.get(_key(src))

    def put(self, entry: Entry) -> None:
        self.entries[_key(entry.src)] = entry
        self.save()

    def remove(self, src: Path | str) -> None:
        if self.entries.pop(_key(src), None) is not None:
            self.save()


# --- looking at folders ----------------------------------------------------------------------


def is_link(path: Path | str) -> bool:
    try:
        attrs = os.lstat(win32.long_path(path)).st_file_attributes
    except OSError:
        return False
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def link_target(link: Path | str) -> str | None:
    try:
        raw = os.readlink(str(link))
    except OSError:
        return None
    return _key(raw[4:] if raw.startswith("\\\\?\\") else raw)


def _is_junction(path: Path | str) -> bool:
    try:
        return os.lstat(win32.long_path(path)).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def _raw_target(link: Path | str) -> str | None:
    """Where a junction points, as written in it."""
    try:
        raw = os.readlink(str(link))
    except OSError:
        return None
    return raw[4:] if raw.startswith("\\\\?\\") else raw


def is_junction_to(link: Path | str, target: Path | str) -> bool:
    return is_link(link) and link_target(link) == _key(target)


def _walk(root: Path | str) -> Iterator[tuple[str, os.DirEntry[str]]]:
    """Every entry under ``root`` as (path relative to root, entry). Links are reported but
    never entered."""
    base = win32.long_path(root)
    stack = [""]
    while stack:
        rel = stack.pop()
        with os.scandir(os.path.join(base, rel) if rel else base) as entries:
            for entry in entries:
                child = os.path.join(rel, entry.name) if rel else entry.name
                yield child, entry
                if entry.is_dir(follow_symlinks=False) and not _entry_is_link(entry):
                    stack.append(child)


def _entry_is_link(entry: os.DirEntry[str]) -> bool:
    attrs = entry.stat(follow_symlinks=False).st_file_attributes
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


@dataclass(frozen=True)
class Inspection:
    bytes: int  # the files' own lengths: what the copy will take
    files: int
    has_links: bool  # links that can't be re-made at the new place (symlinks, cloud files…)
    unreadable: bool = False
    # Junctions inside, as (path relative to the folder, where it points). They are made again
    # in the copy. They keep working: what they point to is still reachable by its old path.
    junctions: tuple[tuple[str, str], ...] = ()


def inspect(root: Path | str) -> Inspection:
    total = files = 0
    links = False
    junctions: list[tuple[str, str]] = []
    try:
        for rel, entry in _walk(root):
            if _entry_is_link(entry):
                target = _raw_target(entry.path) if _is_junction(entry.path) else None
                if target is None:
                    links = True
                else:
                    junctions.append((rel, target))
            elif entry.is_file(follow_symlinks=False):
                files += 1
                total += entry.stat(follow_symlinks=False).st_size
    except OSError:
        return Inspection(total, files, links, unreadable=True)
    return Inspection(total, files, links, junctions=tuple(junctions))


def _same_junction(a: str, b: str) -> bool:
    target = _raw_target(a)
    return _is_junction(a) and _is_junction(b) and target is not None and target == _raw_target(b)


def _digest(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def difference(src: Path | str, dst: Path | str) -> str | None:
    """None if ``dst`` holds exactly the folders and files of ``src`` with identical contents;
    otherwise the first thing that differs."""
    a, b = win32.long_path(src), win32.long_path(dst)
    files: list[str] = []
    seen = 0
    try:
        for rel, entry in _walk(src):
            seen += 1
            other = os.path.join(b, rel)
            if _entry_is_link(entry):
                if not _same_junction(entry.path, other):
                    return f"link: {rel}"
                continue
            if entry.is_dir(follow_symlinks=False):
                if not os.path.isdir(other) or is_link(other):
                    return f"missing folder: {rel}"
            else:
                try:
                    same_size = os.lstat(other).st_size == entry.stat(follow_symlinks=False).st_size
                except OSError:
                    return f"missing file: {rel}"
                if not same_size or is_link(other):
                    return f"different size: {rel}"
                files.append(rel)
        if sum(1 for _ in _walk(dst)) != seen:
            return "extra files in the copy"
        with ThreadPoolExecutor(HASH_WORKERS) as pool:
            left = pool.map(_digest, (os.path.join(a, rel) for rel in files))
            right = pool.map(_digest, (os.path.join(b, rel) for rel in files))
            for rel, x, y in zip(files, left, right, strict=True):
                if x != y:
                    return f"different contents: {rel}"
    except OSError as exc:
        return f"unreadable: {exc}"
    return None


def changed_since_copy(original: Path | str, copy: Path | str) -> str | None:
    """A quick second look once nothing can touch ``original`` any more: None if every file
    still has the size and time its copy has, and nothing was added or removed."""
    b = win32.long_path(copy)
    seen = 0
    try:
        for rel, entry in _walk(original):
            seen += 1
            other = os.path.join(b, rel)
            if _entry_is_link(entry):
                if not _same_junction(entry.path, other):
                    return f"changed link: {rel}"
                continue
            if entry.is_dir(follow_symlinks=False):
                if not os.path.isdir(other):
                    return f"new folder: {rel}"
                continue
            mine = entry.stat(follow_symlinks=False)
            try:
                theirs = os.lstat(other)
            except OSError:
                return f"new file: {rel}"
            if (mine.st_size, mine.st_mtime_ns) != (theirs.st_size, theirs.st_mtime_ns):
                return f"changed: {rel}"
        if sum(1 for _ in _walk(copy)) != seen:
            return "something was deleted"
    except OSError as exc:
        return f"unreadable: {exc}"
    return None


# --- the steps that change things (tests guard these) ----------------------------------------


def _system32(name: str) -> str:
    return str(Path(win32.system_directory(), name))


def _copy_tree(src: Path, dst: Path, runner: CommandRunner | None = None) -> None:
    """Copy contents, times and attributes with robocopy, then give the copy the permissions
    the original has. (robocopy can copy permissions itself only with admin rights; without
    them it copies nothing and still reports success.)"""
    from cryospace.transfer import acl

    dst.parent.mkdir(parents=True, exist_ok=True)
    args = [str(src), str(dst), "/E", "/COPY:DAT", "/DCOPY:DAT", "/XJ", "/MT:8"]
    args += ["/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]
    result = (runner or ProcessCommandRunner()).run(_system32("robocopy.exe"), args, COPY_TIMEOUT)
    if result.timed_out or not 0 <= result.exit_code < 8:  # robocopy: 8 and above are errors
        raise CopyError(f"robocopy {result.exit_code}: {result.stdout.strip()[-300:]}")
    if not dst.is_dir():
        raise CopyError(f"robocopy copied nothing: {result.stdout.strip()[-300:]}")
    try:
        acl.copy_permissions(src, dst)
    except OSError as exc:
        raise CopyError(f"permissions: {exc}") from exc


def _copy_junctions(junctions: Sequence[tuple[str, str]], dst: Path) -> None:
    """Make the folder's inner junctions again in its copy (robocopy leaves them out)."""
    for rel, target in junctions:
        _make_junction(dst / rel, Path(target))


def _rename(old: Path, new: Path) -> None:
    os.rename(old, new)


def _make_junction(link: Path, target: Path) -> None:
    if sys.platform != "win32":  # pragma: no cover
        raise OSError("junctions need Windows")
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


def _remove_junction(link: Path) -> None:
    os.rmdir(link)  # removes the link itself, never what it points to


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)  # read-only files
        os.unlink(path)


def _rmdir(path: str) -> None:
    try:
        os.rmdir(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        os.rmdir(path)


def _delete_tree(root: Path) -> bool:
    """Delete a folder CryoSpace made or has just replaced. Links inside are removed as links,
    never followed. True if nothing is left."""
    base = win32.long_path(root)
    if not os.path.lexists(base):
        return True
    if is_link(base):
        with contextlib.suppress(OSError):
            _rmdir(base)
        return not os.path.lexists(base)
    folders: list[str] = []
    try:
        for rel, entry in _walk(root):
            full = os.path.join(base, rel)
            if entry.is_dir(follow_symlinks=False):
                folders.append(full)
            else:
                with contextlib.suppress(OSError):
                    _unlink(full)
    except OSError:
        pass
    for folder in sorted([*folders, base], key=len, reverse=True):
        with contextlib.suppress(OSError):
            _rmdir(folder)
    return not os.path.lexists(base)


def _prune_empty_parents(path: Path) -> None:
    """Remove the now-empty folders CryoSpace created above a deleted copy."""
    for parent in path.parents:
        if parent.name in (ROOT_NAME, ADMIN_ROOT_NAME) or parent == Path(parent.anchor):
            return
        try:
            os.rmdir(parent)  # only succeeds when empty
        except OSError:
            return


def _discard_copy(dst: Path) -> None:
    _delete_tree(dst)
    _prune_empty_parents(dst)


# --- moving ----------------------------------------------------------------------------------


@dataclass
class MoveResult:
    src: Path
    # moved / returned / no_space / in_use / changed / has_links / refused / copy_failed /
    # verify_failed
    outcome: str
    bytes: int = 0
    detail: str = ""
    leftover: str = ""  # an old copy that could not be deleted completely

    @property
    def ok(self) -> bool:
        return self.outcome in ("moved", "returned")


def _say(progress: Progress | None, text: str) -> None:
    if progress is not None:
        progress(text)


def move(
    src: Path | str,
    dst: Path | str,
    journal: Journal,
    running: Set[str],
    free: Callable[[str], int],
    *,
    progress: Progress | None = None,
    lang: str = "zh",
    now: datetime | None = None,
) -> MoveResult:
    """Move ``src`` to ``dst`` (see ``destination``) and leave a junction at ``src``."""
    zh = lang == "zh"
    src, dst = Path(os.path.abspath(src)), Path(os.path.abspath(dst))
    if not src.is_dir() or is_link(src) or src == Path(src.anchor):
        return MoveResult(src, "refused", detail="not a plain folder")
    hold = src.with_name(src.name + HOLD_SUFFIX)
    if os.path.lexists(dst) or os.path.lexists(hold) or journal.get(src) is not None:
        return MoveResult(src, "refused", detail="an earlier move of this folder is unfinished")
    found = inspect(src)
    if found.unreadable:
        return MoveResult(src, "refused", detail="some of it can't be read")
    if found.has_links:
        return MoveResult(src, "has_links")
    if free(dst.drive[:1]) < found.bytes + HEADROOM:
        return MoveResult(src, "no_space", found.bytes)
    if is_running(src, running):
        return MoveResult(src, "in_use")

    journal.put(Entry(str(src), str(dst), found.bytes, "copying", now or datetime.now(UTC)))
    _say(progress, f"{src.name}：正在复制……" if zh else f"{src.name}: copying…")
    try:
        _copy_tree(src, dst)
        _copy_junctions(found.junctions, dst)
        _say(progress, f"{src.name}：正在逐个比对文件……" if zh else f"{src.name}: comparing…")
        diff = difference(src, dst)
    except (CopyError, OSError) as exc:
        _discard_copy(dst)
        journal.remove(src)
        return MoveResult(src, "copy_failed", found.bytes, detail=str(exc))
    if diff is not None:
        _discard_copy(dst)
        journal.remove(src)
        return MoveResult(src, "verify_failed", found.bytes, detail=diff)

    entry = journal.get(src)
    assert entry is not None
    entry.state = "swapping"
    journal.put(entry)
    try:
        _rename(src, hold)
    except OSError:  # something inside is open: nothing has changed
        _discard_copy(dst)
        journal.remove(src)
        return MoveResult(src, "in_use", found.bytes)
    # Nothing can open or change the original now. If a file changed while it was being
    # copied, the copy is stale: put the folder back and give up.
    changed = changed_since_copy(hold, dst)
    problem = ""
    if changed is None:
        try:
            _make_junction(src, dst)
        except OSError as exc:
            problem = f"no link: {exc}"
    if changed is not None or problem:
        _put_back(hold, src)
        _discard_copy(dst)
        journal.remove(src)
        if changed is not None:
            return MoveResult(src, "changed", found.bytes, detail=changed)
        return MoveResult(src, "refused", found.bytes, detail=problem)
    entry.state = "moved"
    journal.put(entry)
    gone = _delete_tree(hold)
    return MoveResult(src, "moved", found.bytes, leftover="" if gone else str(hold))


def _put_back(held: Path, place: Path) -> None:
    """Rename a folder that was set aside back to its place. If a program re-created an empty
    folder there in the meantime, that one is removed first."""
    if os.path.lexists(place):
        with contextlib.suppress(OSError):
            os.rmdir(place)  # only succeeds when empty (or a link)
    _rename(held, place)


def move_back(
    src: Path | str,
    journal: Journal,
    running: Set[str],
    free: Callable[[str], int],
    *,
    progress: Progress | None = None,
    lang: str = "zh",
) -> MoveResult:
    """Bring a moved folder back to where it was."""
    zh = lang == "zh"
    src = Path(os.path.abspath(src))
    entry = journal.get(src)
    if entry is None or entry.state != "moved":
        return MoveResult(src, "refused", detail="not moved by CryoSpace")
    dst = Path(entry.dst)
    linked = is_junction_to(src, dst)
    if not dst.is_dir() or is_link(dst):
        return MoveResult(src, "refused", detail="the moved copy is gone")
    if os.path.lexists(src) and not linked:
        return MoveResult(src, "refused", detail="something else is at the original place now")
    found = inspect(dst)
    if found.unreadable or found.has_links:
        return MoveResult(src, "refused", detail="the moved copy can't be read completely")
    if free(src.drive[:1]) < found.bytes + HEADROOM:
        return MoveResult(src, "no_space", found.bytes)
    if is_running(src, running) or is_running(dst, running):
        return MoveResult(src, "in_use")

    back = src.with_name(src.name + BACK_SUFFIX)
    _delete_tree(back)  # left by an earlier attempt
    entry.state = "returning"
    journal.put(entry)
    _say(progress, f"{src.name}：正在复制回来……" if zh else f"{src.name}: copying back…")
    try:
        _copy_tree(dst, back)
        _copy_junctions(found.junctions, back)
        _say(progress, f"{src.name}：正在逐个比对文件……" if zh else f"{src.name}: comparing…")
        diff = difference(dst, back)
    except (CopyError, OSError) as exc:
        diff = str(exc)
    if diff is not None:
        _delete_tree(back)
        entry.state = "moved"
        journal.put(entry)
        return MoveResult(src, "copy_failed", found.bytes, detail=diff)
    # Swap. First cut the copy off: remove the link and rename the moved folder, which fails
    # if any program still has a file in it open.
    held = dst.with_name(dst.name + HOLD_SUFFIX)

    def undo(outcome: str, detail: str = "") -> MoveResult:
        if os.path.isdir(held) and not os.path.lexists(dst):
            _rename(held, dst)
        if linked and not os.path.lexists(src):
            _make_junction(src, dst)
        _delete_tree(back)
        entry.state = "moved"
        journal.put(entry)
        return MoveResult(src, outcome, found.bytes, detail=detail)

    try:
        if linked:
            _remove_junction(src)
        _rename(dst, held)
    except OSError:
        return undo("in_use")
    changed = changed_since_copy(held, back)
    if changed is not None:
        return undo("changed", changed)
    try:
        _rename(back, src)
    except OSError:
        return undo("in_use")
    journal.remove(src)
    gone = _delete_tree(held)
    _prune_empty_parents(dst)
    return MoveResult(src, "returned", found.bytes, leftover="" if gone else str(held))


def recover(journal: Journal) -> None:
    """Put right whatever an interrupted run left behind (power loss, crash)."""
    for entry in list(journal.entries.values()):
        src, dst = Path(entry.src), Path(entry.dst)
        hold = src.with_name(src.name + HOLD_SUFFIX)
        back = src.with_name(src.name + BACK_SUFFIX)
        linked = is_junction_to(src, dst)
        if entry.state in ("copying", "swapping"):
            if linked:  # the swap had happened
                entry.state = "moved"
                journal.put(entry)
                _delete_tree(hold)
                continue
            if not os.path.lexists(src) and os.path.isdir(hold):
                _rename(hold, src)
            if src.is_dir() and not is_link(src):
                _discard_copy(dst)
                journal.remove(src)
        elif entry.state == "moved":
            if os.path.lexists(hold) and linked:
                _delete_tree(hold)  # old files that were still in use last time
            drive_there = os.path.isdir(dst.anchor)  # not just unplugged or locked
            if drive_there and not os.path.lexists(dst):
                # The moved copy was deleted since (the program was uninstalled, say): there
                # is nothing to bring back. A link left pointing at nothing goes too.
                if linked:
                    _remove_junction(src)
                journal.remove(src)
        elif entry.state == "returning":
            held = dst.with_name(dst.name + HOLD_SUFFIX)
            if src.is_dir() and not linked:  # back in place; only the old copy is left
                journal.remove(src)
                _delete_tree(held)
                _discard_copy(dst)
                continue
            if os.path.isdir(held) and not os.path.lexists(dst):
                _rename(held, dst)  # cut between the two renames
            if not linked and not os.path.lexists(src) and dst.is_dir():
                if os.path.isdir(back) and difference(dst, back) is None:
                    _rename(back, src)
                    journal.remove(src)
                    _discard_copy(dst)
                    continue
                _make_junction(src, dst)
            _delete_tree(back)
            entry.state = "moved"
            journal.put(entry)
