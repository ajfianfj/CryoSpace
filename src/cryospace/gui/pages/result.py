"""What a clean really did: per item outcome, actual space freed, games gained."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from cryospace import checklist
from cryospace.clean.actions import Outcome
from cryospace.clean.executor import RunResult
from cryospace.display import gb
from cryospace.gui import strings
from cryospace.gui.strings import tr
from cryospace.model import Text
from cryospace.scanner import games_gained


class ResultPage(QWidget):
    home_clicked = Signal()

    def __init__(self, lang: str) -> None:
        super().__init__()
        self.lang = lang
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        self.card = QFrame()
        self.card.setObjectName("success")
        card = QVBoxLayout(self.card)
        card.setContentsMargins(20, 16, 20, 16)
        self.headline = QLabel()
        self.headline.setObjectName("headline")
        self.subline = QLabel()
        self.subline.setWordWrap(True)
        card.addWidget(self.headline)
        card.addWidget(self.subline)
        layout.addWidget(self.card)
        self.items = QVBoxLayout()
        layout.addLayout(self.items)
        layout.addStretch(1)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.home_button = QPushButton(tr(strings.DONE_HOME, lang))
        self.home_button.setObjectName("primary")
        self.home_button.clicked.connect(self.home_clicked)
        bottom.addWidget(self.home_button)
        layout.addLayout(bottom)

    def show_result(
        self, run: RunResult, titles: Mapping[str, Text], average_game_bytes: int
    ) -> None:
        lang = self.lang
        while self.items.count():
            entry = self.items.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.deleteLater()
        freed = run.freed_on(run.drive)
        more = games_gained(run.free_before.get(run.drive, 0), freed, average_game_bytes)
        if lang == "zh":
            self.headline.setText(f"实际腾出 {gb(freed)}")
            self.subline.setText(f"{run.drive} 盘，比清理前多装 {more} 款大作")
        else:
            self.headline.setText(f"Actually freed {gb(freed)}")
            self.subline.setText(f"on {run.drive}:, room for {more} more big games")
        for r in run.results:
            title = titles.get(r.item_id, Text(r.item_id, r.item_id)).for_lang(lang)
            mark = checklist.OUTCOME_MARK.get(r.outcome, "·")
            detail = gb(r.freed_bytes) if r.freed_bytes else ""
            if r.message:
                detail = (detail + "  " if detail else "") + r.message.for_lang(lang)
            outcome = checklist.OUTCOME_TEXT[r.outcome].for_lang(lang)
            row = QLabel(f"{mark}  {title}　{outcome}　{detail}".rstrip())
            row.setWordWrap(True)
            if r.outcome in (Outcome.FAILED, Outcome.SKIPPED_NO_ADMIN):
                row.setObjectName("badge")
            self.items.addWidget(row)
        if any(r.undo and r.outcome in (Outcome.DONE, Outcome.PARTIAL) for r in run.results):
            hint = QLabel(
                "可以在 设置 → 撤销 里恢复缩小休眠文件和压缩系统文件。"
                if lang == "zh"
                else "Hibernation and CompactOS changes can be undone in Settings → Undo."
            )
            hint.setObjectName("muted")
            self.items.addWidget(hint)

    def visible_text(self) -> str:
        return "\n".join(w.text() for w in self.findChildren(QLabel) if w.text())
