"""Uninstalling a game — always through Steam, never by deleting files ourselves.

CryoSpace opens ``steam://uninstall/<appid>``; Steam shows its own confirmation and does
the removal. Afterwards we only check whether Steam removed the app manifest.
"""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path

from cryospace import vdf
from cryospace.clean.actions import ActionResult, ExecEnv, Outcome
from cryospace.clean.plan import PlanItem
from cryospace.model import Text
from cryospace.steam_cloud import save_folders

POLL_SECONDS = 10  # Steam may need a moment to remove the manifest after confirming

NO_STEAM = Text("没有找到 Steam", "Steam was not found")
NOT_INSTALLED = Text("这款游戏不在任何 Steam 库里", "this game is not in any Steam library")
NOT_UNINSTALLED = Text(
    "Steam 还没有卸载这款游戏（如果游戏正在运行或更新，请稍后再试）",
    "Steam has not uninstalled it (if the game is running or updating, try later)",
)
ELEVATED = Text(
    "以管理员身份运行时不卸载游戏，以免 Steam 也以管理员身份启动；"
    "请用普通方式打开 CryoSpace 再卸载",
    "not uninstalling while running as administrator (Steam would start as admin); "
    "run CryoSpace normally to uninstall",
)
WAIT = Text(
    "已打开 Steam 的卸载窗口，请在 Steam 里确认卸载，完成后按回车继续……",
    "Steam's uninstall dialog is open; confirm it in Steam, then press Enter…",
)


def _app_id(item: PlanItem) -> int:
    return int(item.id.removeprefix("uninstall-"))


def find_manifest(env: ExecEnv, app_id: int) -> Path | None:
    for library in env.steam_libraries():
        manifest = library / "steamapps" / f"appmanifest_{app_id}.acf"
        if manifest.is_file():
            return manifest
    return None


def _size(manifest: Path) -> int:
    try:
        data = vdf.parse(manifest.read_text(encoding="utf-8", errors="replace"))
    except (OSError, vdf.VdfError):
        return 0
    raw = vdf.get_str(data, "AppState", "SizeOnDisk") or "0"
    return int(raw) if raw.isdigit() else 0


class UninstallAction:
    needs_admin = False

    def run(self, item: PlanItem, env: ExecEnv) -> ActionResult:
        if env.steam_root is None:
            return ActionResult(item.id, Outcome.FAILED, None, NO_STEAM)
        if env.is_elevated:
            return ActionResult(item.id, Outcome.SKIPPED, None, ELEVATED)
        app_id = _app_id(item)
        manifest = find_manifest(env, app_id)
        if manifest is None:
            return ActionResult(item.id, Outcome.FAILED, None, NOT_INSTALLED)
        size = _size(manifest)
        env.open_url(f"steam://uninstall/{app_id}")
        env.wait_user(WAIT)
        for _ in range(POLL_SECONDS):
            if not manifest.exists():
                return ActionResult(item.id, Outcome.DONE, size)
            env.sleep(1)
        if not manifest.exists():
            return ActionResult(item.id, Outcome.DONE, size)
        return ActionResult(item.id, Outcome.SKIPPED, None, NOT_UNINSTALLED)


def _safe_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "game"


def default_backup_root() -> Path:
    import os

    home = Path(os.environ.get("USERPROFILE", Path.home()))
    return home / "Documents" / "CryoSpace 存档备份"


def backup_saves(steam_root: Path, app_id: int, name: str, dest_root: Path) -> Path | None:
    """Copy (never move) every ``userdata/<user>/<app_id>`` folder to
    ``dest_root/<name>-<time>/<user>``. ``None`` if there is nothing to copy."""
    folders = save_folders(steam_root, app_id)
    if not folders:
        return None
    base = f"{_safe_name(name)}-{app_id}-{datetime.now():%Y%m%d-%H%M%S}"
    dest, n = dest_root / base, 2
    while dest.exists():
        dest, n = dest_root / f"{base}-{n}", n + 1
    for folder in folders:
        shutil.copytree(folder, dest / folder.parent.name, symlinks=True)
    return dest
