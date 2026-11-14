"""Find Steam, its library folders, installed games and when each was last played."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryospace import vdf

# Steam installs these as "apps" but they are runtimes, not games.
NON_GAME_APP_IDS = frozenset({228980, 1070560, 1391110, 1628350, 1493710, 1826330})


@dataclass(frozen=True)
class SteamGame:
    app_id: int
    name: str
    install_path: Path
    library: Path
    size_on_disk: int
    last_played: datetime | None

    @property
    def drive(self) -> str:
        """Upper-case drive letter of the install folder, e.g. ``"E"``."""
        return drive_letter(self.install_path)


def drive_letter(path: Path) -> str:
    return path.drive[:1].upper()


def find_steam_root() -> Path | None:
    """Steam's install folder from the registry, or ``None`` if Steam isn't installed."""
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            value, _ = winreg.QueryValueEx(key, "SteamPath")
    except OSError:
        return None
    root = Path(str(value).replace("/", "\\"))
    return root if root.is_dir() else None


def _read_vdf(path: Path) -> vdf.VdfDict | None:
    try:
        return vdf.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, vdf.VdfError):
        return None


def load_library_paths(steam_root: Path) -> list[Path]:
    """All library folders, Steam's own folder first. Duplicates removed."""
    paths = [steam_root]
    data = _read_vdf(steam_root / "steamapps" / "libraryfolders.vdf")
    for entry in vdf.get_dict(data, "libraryfolders").values():
        raw = vdf.get_str(entry, "path")
        if raw:
            p = Path(raw)
            if not any(_same_path(p, known) for known in paths):
                paths.append(p)
    return paths


def _same_path(a: Path, b: Path) -> bool:
    return str(a).rstrip("\\/").lower() == str(b).rstrip("\\/").lower()


def _load_last_played(steam_root: Path) -> dict[int, datetime]:
    """Newest ``LastPlayed`` per app across every local Steam user."""
    result: dict[int, datetime] = {}
    userdata = steam_root / "userdata"
    if not userdata.is_dir():
        return result
    for cfg in userdata.glob("*/config/localconfig.vdf"):
        data = _read_vdf(cfg)
        apps = vdf.get_dict(data, "UserLocalConfigStore", "Software", "Valve", "Steam", "apps")
        for app_id, info in apps.items():
            raw = vdf.get_str(info, "LastPlayed")
            if not (app_id.isdigit() and raw and raw.isdigit() and int(raw) > 0):
                continue
            try:
                when = datetime.fromtimestamp(int(raw), UTC)
            except (ValueError, OverflowError, OSError):
                continue  # corrupt timestamp
            if int(app_id) not in result or when > result[int(app_id)]:
                result[int(app_id)] = when
    return result


def load_games(steam_root: Path) -> list[SteamGame]:
    """Installed games across all libraries. Manifests without a folder are skipped."""
    last_played = _load_last_played(steam_root)
    games: list[SteamGame] = []
    for library in load_library_paths(steam_root):
        steamapps = library / "steamapps"
        if not steamapps.is_dir():
            continue
        for manifest in sorted(steamapps.glob("appmanifest_*.acf")):
            state = vdf.get_dict(_read_vdf(manifest), "AppState")
            app_id = vdf.get_str(state, "appid") or ""
            installdir = vdf.get_str(state, "installdir")
            if not app_id.isdigit() or not installdir or int(app_id) in NON_GAME_APP_IDS:
                continue
            install_path = steamapps / "common" / installdir
            if not install_path.is_dir():
                continue
            size = vdf.get_str(state, "SizeOnDisk") or "0"
            games.append(
                SteamGame(
                    app_id=int(app_id),
                    name=vdf.get_str(state, "name") or installdir,
                    install_path=install_path,
                    library=library,
                    size_on_disk=int(size) if size.isdigit() else 0,
                    last_played=last_played.get(int(app_id)),
                )
            )
    return games
