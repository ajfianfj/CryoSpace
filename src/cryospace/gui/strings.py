"""User-facing GUI text in Simplified Chinese and English."""

from __future__ import annotations

from cryospace.model import Text


def tr(text: Text, lang: str) -> str:
    return text.for_lang(lang)


BACK = Text("← 返回", "← Back")
CLOSE_WHILE_BUSY = Text(
    "还有任务在进行，现在关闭可能让它停在一半。确定要关闭吗？",
    "A task is still running; closing now may stop it halfway. Close anyway?",
)
CLOSE_REFUSED = Text(
    "正在清理或压缩，完成后才能关闭，以免改动停在一半。",
    "Cleaning or compressing is in progress; please wait until it finishes.",
)
BUSY = Text("另一个任务正在进行，请等它完成。", "Another task is running; please wait.")
STEAM_MISSING = Text(
    "没有找到 Steam，所以清单里没有游戏相关的项目，“还能装几款”按常见大作的大小估算。",
    "Steam was not found, so no game items are listed and 'games that fit' uses a typical "
    "game size.",
)
SCANNING = Text("正在扫描……", "Scanning…")
WORKING = Text("正在处理，请稍候……", "Working, please wait…")
FAILED = Text("出错了：", "Something went wrong: ")

# Home
DRIVE = Text("硬盘", "Drive")
USAGE = Text("{drive} 盘 {total} · 已用 {used}", "Drive {drive}: {total} · {used} used")
LEGEND_PARTS = (
    Text("系统和其他 {v}", "System & other {v}"),
    Text("游戏 {v}", "Games {v}"),
    Text("可清理 {v}", "Cleanable {v}"),
    Text("剩余 {v}", "Free {v}"),
)
AFTER_CLEANING = Text("安全腾出空间后", "After safely freeing space")
MORE_GAMES = Text("还能再装约 {n} 款大作", "Room for about {n} more big games")
RECLAIM_BASIS = Text(
    "可腾出 {reclaim}，其中 {gained} 款靠清理（按{basis}换算）",
    "{reclaim} can be freed; {gained} of these games thanks to cleaning (at {basis})",
)
BASIS_YOURS = Text("你的游戏平均大小 {avg}", "your games' average size {avg}")
BASIS_TYPICAL = Text("一款大作约 {avg}", "a typical big game, {avg}")
MAKE_ROOM = Text("装新游戏，帮我腾地方", "Make room for a new game")
FREE_UP = Text("一键瘦身", "Free up space")
COMPRESS = Text("压缩软件和游戏", "Compress programs and games")
TRANSFER = Text("搬到别的盘", "Move to another drive")
SETTINGS = Text("设置", "Settings")
RESCAN = Text("重新扫描", "Rescan")
EMERGENCY_BANNER = Text(
    "{drive} 盘几乎满了（只剩 {free}）。", "Drive {drive}: is almost full ({free} left)."
)
EMERGENCY_BUTTON = Text("紧急释放空间", "Free space now")

# Checklist
TICKED = Text(
    "已勾选可腾出 {reclaim} → 能多装 {n} 款大作",
    "Ticked items free {reclaim} → room for {n} more big games",
)
TICKED_NEED = Text(
    "已勾选可腾出 {reclaim}，还差 {short}", "Ticked items free {reclaim}; {short} still missing"
)
TICKED_ENOUGH = Text(
    "已勾选可腾出 {reclaim}，已经够了", "Ticked items free {reclaim}; that is enough"
)
SELECT_ALL = Text("全选", "Tick all")
SELECT_NONE = Text("全不选", "Untick all")
RUN = Text("清理已勾选的项目", "Clean ticked items")
PERMANENT = Text("[永久]", "[permanent]")
OTHER_DRIVE = Text("腾出的是 {drive} 盘空间", "frees drive {drive}")
LATER = Text("下一版本提供", "coming later")
COMPRESS_SCOPE = Text("选择不压缩的（白名单）…", "Choose what not to compress…")
RESCANNING = Text("白名单改了，正在重新估算……", "The list changed; estimating again…")
RECOMMENDED = Text(
    "只靠已勾选的还不够，还需要你自己决定要不要勾这些（都是永久的）：{names}",
    "Ticked items aren't enough; you may also tick these (all permanent): {names}",
)

# Confirm
CONFIRM_TITLE = Text("确认清理", "Confirm")
ABOUT_TO = Text("将要清理：", "About to clean:")
PERMANENT_LIST = Text("以下项目永久无法撤销：", "These cannot be undone:")
PERMANENT_ACK = Text("我了解这些操作无法撤销", "I understand these can't be undone")
SAVES_ACK = Text("我了解《{game}》的存档可能丢失", "I understand {game}'s saves may be lost")
BACKUP = Text("先把存档复制到 文档\\CryoSpace 存档备份", "Copy the saves to Documents first")
OK = Text("开始", "Start")
CANCEL = Text("取消", "Cancel")
STEAM_DIALOG = Text(
    '已打开 Steam 的卸载窗口，请在 Steam 里确认卸载，完成后点"继续"。',
    "Steam's uninstall dialog is open. Confirm it in Steam, then click Continue.",
)
CONTINUE = Text("继续", "Continue")

# Result
RESULT_TITLE = Text("清理结果", "Result")
DONE_HOME = Text("回到首页", "Back to start")
