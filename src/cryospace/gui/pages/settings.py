"""Settings (spec §6A/§6B): language, compression mode, rebound margin, protection, undo."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from cryospace.gui import worker
from cryospace.gui.worker import run_in_background
from cryospace.model import Text
from cryospace.settings import Settings

T = {
    "language": Text("界面语言", "Language"),
    "restart": Text(
        "重新打开 CryoSpace 后换成新的语言。", "The new language is used after reopening CryoSpace."
    ),
    "auto": Text("跟随系统", "Follow Windows"),
    "mode": Text("压缩模式", "Compression mode"),
    "faster": Text("更快（软件和游戏都不会变慢）", "Faster (nothing gets slower)"),
    "smaller": Text(
        "更小（多省约 10%，游戏加载最多慢 10%）",
        "Smaller (about 10% more saved; games load at most 10% slower)",
    ),
    "margin": Text(
        "预留更新反弹余量（更新可能让压缩过的东西变大）",
        "Keep room for updates (they can make compressed things grow back)",
    ),
    "margin_risk": Text(
        '关闭后，"还能装几款"会多算，更新时可能突然空间不足。',
        "If off, 'games that fit' counts higher and updates may run out of space.",
    ),
    "protection": Text("每天检查空间", "Daily space check"),
    "on": Text(
        "已开启：空间快满时自动压缩你自己文件夹里不常用的软件，从不删除东西。",
        "On: when space runs low, rarely used programs in your folders get compressed; "
        "nothing is ever deleted.",
    ),
    "off": Text("未开启。", "Off."),
    "turn_on": Text("开启", "Turn on"),
    "turn_off": Text("关闭", "Turn off"),
    "turn_on_failed": Text(
        "没能开启每天检查（可能无法创建计划任务），可以再试一次。",
        "The daily check could not be turned on (the scheduled task was not created); try again.",
    ),
    "turn_off_failed": Text(
        "没能关闭每天检查，可以再试一次。", "The daily check could not be turned off; try again."
    ),
    "emergency_ok": Text(
        "1G 救急空间：已就位（不能关闭，磁盘满时第一个释放）",
        "1 GB emergency space: in place (always on; released first when full)",
    ),
    "emergency_missing": Text(
        "1G 救急空间：还没建立（剩余空间不足时不会建立）",
        "1 GB emergency space: not created yet (needs free room)",
    ),
    "undo": Text("可以撤销的系统改动", "System changes you can undo"),
    "undo_button": Text("撤销", "Undo"),
    "nothing": Text("没有可以撤销的改动。", "Nothing to undo."),
    "undo_failed": Text(
        "没有撤销成功（可能没有获得管理员授权），可以再试一次。",
        "The undo did not complete (perhaps no administrator permission); try again.",
    ),
}


def t(key: str, lang: str) -> str:
    return T[key].for_lang(lang)


@dataclass
class ProtectionServices:
    daily_on: Callable[[], bool]
    emergency_in_place: Callable[[], bool]
    turn_on: Callable[[], bool]
    turn_off: Callable[[], None]
    undoable: Callable[[], list[tuple[str, str]]]  # (item id, title)
    undo: Callable[[str], bool]


class SettingsPage(QWidget):
    def __init__(self, lang: str, services: ProtectionServices) -> None:
        super().__init__()
        self.lang = lang
        self.services = services
        self.undo_buttons: dict[str, QPushButton] = {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.language_box = QComboBox()
        self.language_box.addItem(t("auto", lang), "auto")
        self.language_box.addItem("简体中文", "zh")
        self.language_box.addItem("English", "en")
        self.mode_box = QComboBox()
        self.mode_box.addItem(t("faster", lang), "faster")
        self.mode_box.addItem(t("smaller", lang), "smaller")
        self.margin_box = QCheckBox(t("margin", lang))
        margin_risk = QLabel(t("margin_risk", lang))
        margin_risk.setObjectName("muted")
        margin_risk.setWordWrap(True)
        form.addRow(t("language", lang), self.language_box)
        self.language_note = QLabel()
        self.language_note.setObjectName("muted")
        self.language_note.setWordWrap(True)
        form.addRow("", self.language_note)
        form.addRow(t("mode", lang), self.mode_box)
        form.addRow("", self.margin_box)
        form.addRow("", margin_risk)
        layout.addLayout(form)

        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        head = QHBoxLayout()
        title = QLabel(t("protection", lang))
        title.setStyleSheet("font-weight: 600;")
        self.protect_button = QPushButton()
        self.protect_button.clicked.connect(self._toggle)
        head.addWidget(title, 1)
        head.addWidget(self.protect_button)
        box.addLayout(head)
        self.protection_label = QLabel()
        self.protection_label.setWordWrap(True)
        self.protect_status = QLabel()
        self.protect_status.setObjectName("badge")
        self.protect_status.setWordWrap(True)
        self.emergency_label = QLabel()
        self.emergency_label.setObjectName("muted")
        box.addWidget(self.protection_label)
        box.addWidget(self.protect_status)
        box.addWidget(self.emergency_label)
        layout.addWidget(card)

        undo_title = QLabel(t("undo", lang))
        undo_title.setStyleSheet("font-weight: 600; margin-top: 8px;")
        layout.addWidget(undo_title)
        self.undo_area = QVBoxLayout()
        layout.addLayout(self.undo_area)
        self.undo_status = QLabel()
        self.undo_status.setObjectName("badge")
        self.undo_status.setWordWrap(True)
        layout.addWidget(self.undo_status)
        layout.addStretch(1)

        self.language_box.currentIndexChanged.connect(self._save)
        self.mode_box.currentIndexChanged.connect(self._save)
        self.margin_box.toggled.connect(self._save)
        self._loading = False

    def reload(self) -> None:
        self._loading = True
        s = Settings.load()
        self.language_box.setCurrentIndex(max(0, self.language_box.findData(s.language)))
        self.mode_box.setCurrentIndex(max(0, self.mode_box.findData(s.mode)))
        self.margin_box.setChecked(s.rebound_margin)
        self._loading = False
        self._show_language_note()
        self._show_protection()
        while self.undo_area.count():
            entry = self.undo_area.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.deleteLater()
        self.undo_buttons.clear()
        entries = self.services.undoable()
        if not entries:
            self.undo_area.addWidget(QLabel(t("nothing", self.lang)))
        for item_id, title in entries:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            button = QPushButton(t("undo_button", self.lang))
            button.clicked.connect(lambda _c=False, i=item_id: self._undo(i))
            self.undo_buttons[item_id] = button
            line.addWidget(QLabel(title), 1)
            line.addWidget(button)
            self.undo_area.addWidget(row)

    def _show_protection(self) -> None:
        on = self.services.daily_on()
        self.protection_label.setText(t("on" if on else "off", self.lang))
        self.protect_button.setText(t("turn_off" if on else "turn_on", self.lang))
        key = "emergency_ok" if self.services.emergency_in_place() else "emergency_missing"
        self.emergency_label.setText(t(key, self.lang))

    def _toggle(self) -> None:
        """Creating or deleting the scheduled task runs schtasks: keep it off the UI thread."""
        turning_on = not self.services.daily_on()
        self.protect_button.setEnabled(False)
        self.protect_status.setText("")

        def job(progress: Any) -> bool:
            if turning_on:
                return self.services.turn_on()
            self.services.turn_off()
            return True

        run_in_background(
            job,
            lambda ok: self._toggled(bool(ok), turning_on),
            lambda _m: self._toggled(False, turning_on),
        )

    def _toggled(self, ok: bool, turning_on: bool) -> None:
        self.protect_button.setEnabled(True)
        self._show_protection()
        failed = "turn_on_failed" if turning_on else "turn_off_failed"
        self.protect_status.setText("" if ok else t(failed, self.lang))

    def _show_language_note(self) -> None:
        from cryospace import cli

        chosen = str(self.language_box.currentData())
        shown = chosen if chosen in ("zh", "en") else cli.default_lang()
        self.language_note.setText(t("restart", self.lang) if shown != self.lang else "")

    def _save(self) -> None:
        if self._loading:
            return
        s = Settings.load()
        s.language = str(self.language_box.currentData())
        s.mode = str(self.mode_box.currentData())
        s.rebound_margin = self.margin_box.isChecked()
        s.save()
        self._show_language_note()

    def _undo(self, item_id: str) -> None:
        if not worker.begin_exclusive():
            return
        for button in self.undo_buttons.values():
            button.setEnabled(False)
        self.undo_status.setText("")

        def job(progress: Any) -> bool:
            return self.services.undo(item_id)

        run_in_background(job, self._undone, lambda _m: self._undone(False))

    def _undone(self, ok: bool) -> None:
        worker.end_exclusive()
        self.reload()
        self.undo_status.setText("" if ok else t("undo_failed", self.lang))

    def visible_text(self) -> str:
        return "\n".join(w.text() for w in self.findChildren(QLabel) if w.text())
