"""The "腾空间清单" (spec §4): tick items, see the total live, start the clean.

Uses exactly the same rules as the terminal checklist: default ticks, shader caches and
uninstalls never in "tick all", unavailable rows disabled.

Compression is one row here: everything that compresses things on this drive (programs,
Steam games, the user's added folders) sits behind a single tick, with a button under it
to choose what must not be compressed.
"""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from cryospace import checklist
from cryospace.display import CATEGORY_NAMES, ESTIMATE, gb, size_text
from cryospace.gui import strings, worker
from cryospace.gui.strings import tr
from cryospace.model import Category, ScanItem, Status
from cryospace.scanner import ScanReport

NEVER_IN_TICK_ALL = (Category.SHADER_CACHE, Category.UNINSTALL)


def _total_text(items: list[ScanItem], lang: str) -> str:
    """The size shown for several items behind one tick."""
    known = [i for i in items if i.bytes is not None]
    if not known:
        return size_text(items[0], lang)
    size = gb(sum(i.bytes or 0 for i in known))
    if any(i.status is Status.ESTIMATED for i in known):
        size += (
            f"（{ESTIMATE.for_lang(lang)}）" if lang == "zh" else f" ({ESTIMATE.for_lang(lang)})"
        )
    return size


class ChecklistPage(QWidget):
    run_requested = Signal(list)
    scope_requested = Signal()  # "choose what not to compress" was clicked

    def __init__(self, lang: str) -> None:
        super().__init__()
        self.lang = lang
        self.report: ScanReport | None = None
        self.rows: list[ScanItem] = []
        self.boxes: dict[str, QCheckBox] = {}
        self.need_bytes: int | None = None
        self.recommended_ids: list[str] = []
        self.scope_button: QPushButton | None = None

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        self.summary_frame = QFrame()
        self.summary_frame.setObjectName("warning")
        frame = QVBoxLayout(self.summary_frame)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("font-weight: 600;")
        self.recommended = QLabel()
        self.recommended.setWordWrap(True)
        self.recommended.setVisible(False)
        frame.addWidget(self.summary)
        frame.addWidget(self.recommended)
        layout.addWidget(self.summary_frame)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        layout.addWidget(self.scroll_area, 1)

        buttons = QHBoxLayout()
        self.all_button = QPushButton(tr(strings.SELECT_ALL, lang))
        self.none_button = QPushButton(tr(strings.SELECT_NONE, lang))
        self.run_button = QPushButton(tr(strings.RUN, lang))
        self.run_button.setObjectName("primary")
        self.all_button.clicked.connect(self.tick_all)
        self.none_button.clicked.connect(self.tick_none)
        self.run_button.clicked.connect(lambda: self.run_requested.emit(self.ticked()))
        buttons.addWidget(self.all_button)
        buttons.addWidget(self.none_button)
        buttons.addStretch(1)
        buttons.addWidget(self.run_button)
        layout.addLayout(buttons)

    def load(
        self,
        report: ScanReport,
        preselect: Iterable[str] | None = None,
        need_bytes: int | None = None,
        recommended: Iterable[str] = (),
    ) -> None:
        lang = self.lang
        self.report = report
        self.need_bytes = need_bytes
        self.recommended_ids = list(recommended)
        self.rows = checklist.ordered(report)
        available = {i.id for i in self.rows if checklist.is_available(i)}
        start = checklist.default_ids(report) if preselect is None else list(preselect)
        ticked = {i for i in start if i in available}

        body = QWidget()
        rows = QVBoxLayout(body)
        rows.setSpacing(10)
        self.boxes = {}
        self.scope_button = None
        compression = [
            i
            for i in self.rows
            if i.category is Category.COMPRESSION and not i.frees_other_drive(report.drive.drive)
        ]
        category: Category | None = None
        for item in self.rows:
            if item.category is not category:
                category = item.category
                header = QLabel(CATEGORY_NAMES[category].for_lang(lang))
                header.setStyleSheet("font-weight: 600; margin-top: 8px;")
                rows.addWidget(header)
            if item in compression:
                if item is compression[0]:
                    rows.addWidget(self._compress_row(compression, ticked, available))
                continue
            rows.addWidget(self._row(item, item.id in ticked, item.id in available))
        rows.addStretch(1)
        self.scroll_area.setWidget(body)

        names = [i.title.for_lang(lang) for i in self.rows if i.id in set(recommended)]
        self.recommended.setText(
            tr(strings.RECOMMENDED, lang).format(
                names="、".join(names) if lang == "zh" else ", ".join(names)
            )
        )
        self.recommended.setVisible(bool(names))
        self._update()

    def _row(self, item: ScanItem, ticked: bool, available: bool) -> QWidget:
        lang = self.lang
        row = QFrame()
        row.setObjectName("card")
        layout = QVBoxLayout(row)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        top = QHBoxLayout()
        box = QCheckBox(item.title.for_lang(lang))
        box.setChecked(ticked and available)
        box.setEnabled(available)
        box.toggled.connect(self._update)
        self.boxes[item.id] = box
        top.addWidget(box, 1)
        size = QLabel(size_text(item, lang))
        top.addWidget(size)
        if item.permanent:
            badge = QLabel(tr(strings.PERMANENT, lang))
            badge.setObjectName("badge")
            top.addWidget(badge)
        layout.addLayout(top)
        notes = [item.explanation.for_lang(lang)]
        if self.report is not None and item.frees_other_drive(self.report.drive.drive):
            notes.append(tr(strings.OTHER_DRIVE, lang).format(drive=item.frees_drive))
        if not available:
            notes.append(tr(strings.LATER, lang))
        explanation = QLabel("　".join(notes) if lang == "zh" else "  ".join(notes))
        explanation.setObjectName("muted")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        if item.caveat:
            caveat = QLabel("⚠ " + item.caveat.for_lang(lang))
            caveat.setObjectName("badge")
            caveat.setWordWrap(True)
            layout.addWidget(caveat)
        return row

    def _compress_row(
        self, items: list[ScanItem], ticked: set[str], available: set[str]
    ) -> QWidget:
        """One tick for every compression item of this drive, and the whitelist button."""
        lang = self.lang
        usable = [i for i in items if i.id in available]
        # The row speaks for the whole drive when the drive item is there.
        lead = next((i for i in items if i.id.startswith("compress-drive-")), items[0])
        row = QFrame()
        row.setObjectName("card")
        layout = QVBoxLayout(row)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)
        top = QHBoxLayout()
        box = QCheckBox(lead.title.for_lang(lang))
        box.setChecked(any(i.id in ticked for i in usable))
        box.setEnabled(bool(usable))
        box.toggled.connect(self._update)
        for item in usable or items:
            self.boxes[item.id] = box
        top.addWidget(box, 1)
        top.addWidget(QLabel(_total_text(usable or items, lang)))
        layout.addLayout(top)
        notes = [lead.explanation.for_lang(lang)]
        if not usable:
            notes.append(tr(strings.LATER, lang))
        explanation = QLabel("　".join(notes) if lang == "zh" else "  ".join(notes))
        explanation.setObjectName("muted")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        for item in usable:
            if item.caveat:
                caveat = QLabel("⚠ " + item.caveat.for_lang(lang))
                caveat.setObjectName("badge")
                caveat.setWordWrap(True)
                layout.addWidget(caveat)
        if usable:
            self.scope_button = QPushButton(tr(strings.COMPRESS_SCOPE, lang))
            self.scope_button.clicked.connect(self.scope_requested)
            bottom = QHBoxLayout()
            bottom.addWidget(self.scope_button)
            bottom.addStretch(1)
            layout.addLayout(bottom)
        return row

    def ticked(self) -> list[str]:
        return [i.id for i in self.rows if i.id in self.boxes and self.boxes[i.id].isChecked()]

    def tick_all(self) -> None:
        for item in self.rows:
            box = self.boxes.get(item.id)
            if box is not None and box.isEnabled():
                box.setChecked(item.category not in NEVER_IN_TICK_ALL)

    def tick_none(self) -> None:
        for box in self.boxes.values():
            box.setChecked(False)

    def set_rescanning(self) -> None:
        """The whitelist changed: the numbers are stale until the new scan arrives."""
        self.summary.setText(tr(strings.RESCANNING, self.lang))
        self.run_button.setEnabled(False)
        if self.scope_button is not None:
            self.scope_button.setEnabled(False)

    def reload(self, report: ScanReport) -> None:
        """Show a fresh scan, keeping the ticks and the make-room target."""
        self.load(report, self.ticked(), self.need_bytes, self.recommended_ids)

    def _update(self) -> None:
        if self.report is None:
            return
        text = checklist.summary(
            self.report, self.rows, set(self.ticked()), self.lang, self.need_bytes
        )
        self.summary.setText(text)
        self.run_button.setEnabled(bool(self.ticked()) and not worker.exclusive_running())

    def visible_text(self) -> str:
        return (
            "\n".join(w.text() for w in self.findChildren(QLabel) if w.text())
            + "\n"
            + "\n".join(b.text() for b in self.findChildren(QCheckBox))
        )
