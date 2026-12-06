"""What can be moved off a drive, and why the rest can't.

Everything found is listed. A folder that can't be moved keeps its row and says why, in
words anyone can follow.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterator, Sequence, Set
from dataclasses import dataclass
from pathlib import Path

from cryospace import wof
from cryospace.compress.folders import _inside, _linked, _norm, _overlaps
from cryospace.compress.software import is_running
from cryospace.model import Text
from cryospace.sources.software import VENDOR_FOLDERS, SoftwareCompressionEstimateSource
from cryospace.transfer import mover

MISSING = Text("这个文件夹不存在", "this folder does not exist")
LINK = Text("它本身是个链接，或者路径里有链接", "it is a link, or its path goes through one")
LINKS_INSIDE = Text(
    "里面有特殊的链接或云端文件，搬走可能会断",
    "it has special links or cloud files that could break",
)
DRIVE_ROOT = Text("不能搬整个盘，请选里面的文件夹", "not a whole drive; pick a folder in it")
SYSTEM = Text("这是 Windows 自己要用的位置", "Windows itself needs this place")
TOO_BROAD = Text(
    "范围太大（里面有系统要用的东西），请选里面具体的文件夹",
    "too broad (it holds things Windows needs); pick a folder inside it",
)
APPDATA = Text(
    "这是软件运行时随时在读写的数据，搬走容易出问题",
    "programs read and write this all the time; moving it causes trouble",
)
OTHER_USER = Text("这是别的用户的文件夹", "this belongs to another user")
STEAM = Text(
    "这是 Steam 游戏库。请在 Steam 里搬：右键游戏 → 属性 → 已安装文件 → 移动安装文件夹",
    "a Steam library. Move games in Steam: right-click the game → Properties → "
    "Installed Files → Move install folder",
)
ONEDRIVE = Text("由 OneDrive 同步，它有自己的规则", "synced by OneDrive, which has its own rules")
OURS = Text("这是 CryoSpace 自己的文件夹", "this is CryoSpace's own folder")
MOVED_AREA = Text("这里放的就是搬过来的东西", "this is where moved things are kept")
COMPONENT = Text(
    "系统组件、驱动、安全或反作弊软件、游戏平台和它的游戏库，或者会自己频繁更新的软件，"
    "搬走容易出问题",
    "a Windows component, driver, security or anti-cheat software, a game launcher or its "
    "game library, or something that updates itself constantly; moving it causes trouble",
)
SERVICE = Text(
    "它带有开机就启动的后台服务，搬走后可能启动不了",
    "it has a background service that starts with Windows and might not find it",
)
RUNNING = Text("正在运行，先把它关掉", "it is running; close it first")
UNREADABLE = Text("里面有读不了的文件", "some files in it can't be read")
NOT_NTFS = Text("这个盘的格式不支持链接", "this drive's format does not support links")

PERSONAL_NAMES = {
    "desktop": "桌面",
    "documents": "文档",
    "downloads": "下载",
    "pictures": "图片",
    "music": "音乐",
    "videos": "视频",
    "saved games": "游戏存档",
    "favorites": "收藏夹",
    "contacts": "联系人",
}
# Folders directly on a drive that belong to Windows: never offered, never listed.
ROOT_SKIP = frozenset(
    {
        "windows",
        "program files",
        "program files (x86)",
        "programdata",
        "users",
        "perflogs",
        "recovery",
        "system volume information",
        "documents and settings",
        "config.msi",
        "msocache",
        "windowsapps",
        "wpsystem",
        "deliveryoptimization",
        "wudownloadcache",
        "windows.old",
        "onedrivetemp",
        mover.ROOT_NAME.lower(),
        mover.ADMIN_ROOT_NAME.lower(),
    }
)


@dataclass(frozen=True)
class Places:
    """This PC's special locations."""

    system_drive: str
    windows: Path
    program_roots: tuple[Path, ...]
    local_programs: Path | None = None
    program_data: Path | None = None
    profile: Path | None = None
    onedrive: tuple[Path, ...] = ()
    libraries: tuple[Path, ...] = ()
    own: tuple[Path, ...] = ()

    @staticmethod
    def here(profile: Path | None = None) -> Places:
        """The real ones. ``profile``: the user they are for (the elevated copy may run as
        another administrator account)."""
        import sys

        from cryospace import steam, win32

        env = os.environ
        home = profile or Path(env.get("USERPROFILE", Path.home()))
        own_profile = profile is None or _norm(profile) == _norm(env.get("USERPROFILE", ""))
        local = Path(env["LOCALAPPDATA"]) if own_profile and env.get("LOCALAPPDATA") else None
        local = local or home / "AppData" / "Local"
        roots = [env.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432")]
        cloud = [env.get(k) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")]
        steam_root = steam.find_steam_root()
        libraries = steam.load_library_paths(steam_root) if steam_root else []
        own = [local / "CryoSpace"]
        if getattr(sys, "frozen", False):
            own.append(Path(sys.executable).resolve().parent)
        return Places(
            system_drive=env.get("SYSTEMDRIVE", "C:")[:1].upper(),
            windows=Path(win32.windows_directory()),
            program_roots=tuple(dict.fromkeys(Path(r) for r in roots if r)),
            local_programs=local / "Programs",
            program_data=Path(env["PROGRAMDATA"]) if env.get("PROGRAMDATA") else None,
            profile=home,
            onedrive=tuple(dict.fromkeys(Path(c) for c in cloud if c and own_profile)),
            libraries=tuple(libraries),
            own=tuple(own),
        )

    def under_program_root(self, folder: Path | str) -> bool:
        path = _norm(folder)
        return any(_inside(path, _norm(r)) and path != _norm(r) for r in self.program_roots)

    def program_bases(self, drive: str) -> list[Path]:
        """The folders whose children are programs, on ``drive``."""
        letter = drive[:1].upper()
        bases = [*self.program_roots]
        if self.local_programs is not None:
            bases.append(self.local_programs)
        if letter != self.system_drive:
            bases += [Path(f"{letter}:\\Program Files"), Path(f"{letter}:\\Program Files (x86)")]
        return [b for b in dict.fromkeys(bases) if mover_drive(b) == letter]


def mover_drive(path: Path | str) -> str:
    return Path(path).drive[:1].upper()


@dataclass(frozen=True)
class Candidate:
    path: Path
    name: str
    kind: str  # program / personal / other / added
    bytes: int = 0
    reason: Text | None = None  # None: it can be moved
    needs_admin: bool = False

    @property
    def movable(self) -> bool:
        return self.reason is None


Excluded = Callable[[str], bool]


def _program_rel(folder: Path, places: Places, drive_bases: Sequence[Path]) -> str | None:
    """``folder`` relative to the program folder it sits in ("Microsoft/Edge"), else None."""
    path = _norm(folder)
    for base in drive_bases:
        root = _norm(base)
        if _inside(path, root) and path != root:
            return path[len(root) + 1 :].replace("\\", "/")
    return None


def refusal(
    folder: Path,
    places: Places,
    *,
    excluded: Excluded = lambda rel: False,
    services: Sequence[str] = (),
    running: Set[str] = frozenset(),
) -> Text | None:
    """Why ``folder`` can't be moved, judged without reading what is inside; None if it can."""
    if not folder.is_dir():
        return MISSING
    if _linked(folder):
        return LINK
    path = _norm(folder)
    if Path(path) == Path(Path(path).anchor):
        return DRIVE_ROOT
    parts = [p.lower() for p in Path(path).parts]
    if len(parts) > 1 and parts[1] in (mover.ROOT_NAME.lower(), mover.ADMIN_ROOT_NAME.lower()):
        return MOVED_AREA
    if _overlaps(path, _norm(places.windows)):
        return SYSTEM
    if places.program_data is not None and _overlaps(path, _norm(places.program_data)):
        return SYSTEM
    bases = places.program_bases(mover_drive(folder))
    if any(_inside(_norm(b), path) for b in bases):
        return TOO_BROAD  # a program folder root itself, or something containing it
    if places.profile is not None:
        profile, users = _norm(places.profile), _norm(places.profile.parent)
        appdata = _norm(places.profile / "AppData")
        if _inside(profile, path):
            return TOO_BROAD  # the user folder, C:\Users, …
        if _inside(path, users) and not _inside(path, profile):
            return OTHER_USER
        local_programs = _norm(places.local_programs) if places.local_programs else None
        if _inside(path, appdata) and not (
            local_programs and _inside(path, local_programs) and path != local_programs
        ):
            return APPDATA
    if any(_overlaps(path, _norm(lib)) for lib in places.libraries):
        return STEAM
    if any(_overlaps(path, _norm(c)) for c in places.onedrive):
        return ONEDRIVE
    if any(_overlaps(path, _norm(o)) for o in places.own):
        return OURS
    rel = _program_rel(folder, places, bases)
    if rel is not None:
        first = rel.split("/")[0]
        if "/" not in rel and first in VENDOR_FOLDERS:
            return TOO_BROAD  # a vendor folder holding several products
        if excluded(rel) or excluded(first):
            return COMPONENT
    elif Path(path).parent == Path(Path(path).anchor) and excluded(folder.name):
        return COMPONENT  # e.g. a launcher's game library directly on a drive
    if has_service(folder, services):
        return SERVICE
    if is_running(folder, running):
        return RUNNING
    if not wof.supported(folder):
        return NOT_NTFS
    return None


def service_paths() -> list[str]:
    """Where every Windows service and driver lives (lower case), from the registry."""
    import winreg

    found: list[str] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services")
    except OSError:
        return found
    with root:
        index = 0
        while True:
            try:
                name = winreg.EnumKey(root, index)
            except OSError:
                break
            index += 1
            try:
                with winreg.OpenKey(root, name) as key:
                    raw, _kind = winreg.QueryValueEx(key, "ImagePath")
            except OSError:
                continue
            if isinstance(raw, str) and raw:
                text = os.path.expandvars(raw).replace('"', "").replace("\\??\\", "")
                found.append(text.lower())
    return found


def has_service(folder: Path, services: Sequence[str]) -> bool:
    needle = _norm(folder).lower() + "\\"
    return any(needle in path for path in services)


def _folders(base: Path) -> Iterator[Path]:
    """The plain folders directly inside ``base`` (links and Windows' hidden ones left out)."""
    try:
        with os.scandir(base) as entries:
            found = sorted(entries, key=lambda e: e.name.lower())
    except OSError:
        return
    for entry in found:
        try:
            attrs = entry.stat(follow_symlinks=False).st_file_attributes
        except OSError:
            continue
        if not stat.S_ISDIR(entry.stat(follow_symlinks=False).st_mode):
            continue
        if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue
        hidden_system = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
        if attrs & hidden_system == hidden_system or entry.name.startswith("$"):
            continue
        yield Path(entry.path)


def discover(drive: str, places: Places) -> list[tuple[Path, str]]:
    """Every folder on ``drive`` worth offering, with its kind."""
    letter = drive[:1].upper()
    found: list[tuple[Path, str]] = []
    for base in places.program_bases(letter):
        for child in _folders(base):
            if child.name.lower() in VENDOR_FOLDERS:
                found += [(product, "program") for product in _folders(child)]
            else:
                found.append((child, "program"))
    if places.profile is not None and mover_drive(places.profile) == letter:
        found += [
            (child, "personal")
            for child in _folders(places.profile)
            if child.name.lower() != "appdata"
        ]
    for child in _folders(Path(f"{letter}:\\")):
        if child.name.lower() not in ROOT_SKIP and _norm(child) != _norm(places.windows):
            found.append((child, "other"))
    unique: dict[str, tuple[Path, str]] = {}
    for path, kind in found:
        unique.setdefault(_norm(path), (path, kind))
    return list(unique.values())


def display_name(path: Path, kind: str, lang: str) -> str:
    known = PERSONAL_NAMES.get(path.name.lower()) if kind == "personal" else None
    return f"{known}（{path.name}）" if known and lang == "zh" else path.name


def examine(
    path: Path,
    kind: str,
    places: Places,
    *,
    excluded: Excluded = lambda rel: False,
    services: Sequence[str] = (),
    running: Set[str] = frozenset(),
    lang: str = "zh",
) -> Candidate:
    """One row of the list: can it be moved, and how big is it."""
    name = display_name(path, kind, lang)
    reason = refusal(path, places, excluded=excluded, services=services, running=running)
    if reason is not None:
        return Candidate(path, name, kind, 0, reason)
    found = mover.inspect(path)
    if found.unreadable:
        reason = UNREADABLE
    elif found.has_links:
        reason = LINKS_INSIDE
    return Candidate(path, name, kind, found.bytes, reason, places.under_program_root(path))


def find(
    drive: str,
    places: Places,
    *,
    source: SoftwareCompressionEstimateSource | None = None,
    services: Sequence[str] = (),
    running: Set[str] = frozenset(),
    lang: str = "zh",
    progress: Callable[[str], None] | None = None,
) -> list[Candidate]:
    """Everything on ``drive``: what can be moved first, biggest first."""
    source = source or SoftwareCompressionEstimateSource.load_default()
    rows = []
    for path, kind in discover(drive, places):
        if progress is not None:
            progress(str(path))
        rows.append(
            examine(
                path,
                kind,
                places,
                excluded=source.is_excluded,
                services=services,
                running=running,
                lang=lang,
            )
        )
    return sorted(rows, key=lambda c: (not c.movable, -c.bytes, c.name.lower()))
