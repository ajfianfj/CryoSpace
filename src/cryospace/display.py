"""Shared wording and size formatting for the terminal output."""

from __future__ import annotations

from cryospace.model import Category, ScanItem, Status, Text

CATEGORY_NAMES = {
    Category.SAFE_DELETE: Text("放心删", "Safe to delete"),
    Category.SHADER_CACHE: Text("着色器缓存", "Shader caches"),
    Category.SYSTEM: Text("系统级", "System"),
    Category.GAME_CONTENT: Text("游戏内容", "Game content"),
    Category.UNINSTALL: Text("可以卸载的游戏", "Games you could uninstall"),
    Category.COMPRESSION: Text("透明压缩", "Transparent compression"),
}

STATUS_TEXT = {
    Status.NEEDS_ADMIN: Text("需要管理员权限", "needs admin"),
    Status.NOT_MEASURED: Text("未测量", "not measured"),
}

ESTIMATE = Text("估算", "estimate")
PERMANENT = Text("[永久]", "[permanent]")


def gb(n: int) -> str:
    """Decimal gigabytes, as Steam and drive labels show them; small sizes in MB."""
    if 0 < n < 100_000_000:
        return f"{max(1, round(n / 1_000_000))} MB"
    return f"{n / 1_000_000_000:.1f} G"


def size_text(item: ScanItem, lang: str) -> str:
    if item.bytes is None:
        return STATUS_TEXT.get(item.status, STATUS_TEXT[Status.NOT_MEASURED]).for_lang(lang)
    size = gb(item.bytes)
    if item.status is Status.ESTIMATED:
        size += (
            f"（{ESTIMATE.for_lang(lang)}）" if lang == "zh" else f" ({ESTIMATE.for_lang(lang)})"
        )
    elif item.status is Status.PARTIAL:
        size += "+"
    return size
