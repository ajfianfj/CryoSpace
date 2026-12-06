"""Home page (spec §4, layout A): drive, usage bar, "room for N more games", actions."""

from __future__ import annotations

import os
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from cryospace.display import gb
from cryospace.guard.emergency import EMERGENCY_BYTES
from cryospace.gui import strings, theme
from cryospace.gui.strings import tr
from cryospace.scanner import ScanReport


@dataclass(frozen=True)
class Segments:
    system: int
    games: int
    cleanable: int
    free: int


def usage_segments(report: ScanReport) -> Segments:
    d = report.drive
    cleanable = report.capacity.reclaim_default_bytes
    games = d.steam_games_bytes
    system = max(0, d.total_bytes - d.free_bytes - games - cleanable)
    return Segments(system, games, cleanable, d.free_bytes)


class UsageBar(QWidget):
    """Stacked horizontal bar. Colour is never the only signal: a text legend sits below."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(22)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._parts: list[tuple[int, str]] = []

    def set_parts(self, parts: list[tuple[int, str]], description: str) -> None:
        self._parts = parts
        self.setAccessibleName(description)
        self.setToolTip(description)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        total = sum(v for v, _ in self._parts) or 1
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setClipPath(clip)
        x = rect.left()
        for value, color in self._parts:
            width = rect.width() * value / total
            painter.fillRect(QRectF(x, rect.top(), width, rect.height()), QColor(color))
            x += width
        painter.end()


class HomePage(QWidget):
    make_room_clicked = Signal()
    free_up_clicked = Signal()
    compress_clicked = Signal()
    transfer_clicked = Signal()
    settings_clicked = Signal()
    emergency_clicked = Signal()
    rescan_clicked = Signal()
    drive_changed = Signal(str)

    def __init__(self, lang: str, dark: bool = False) -> None:
        super().__init__()
        self.lang = lang
        self.colors = theme.palette(dark)
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        self.emergency = QFrame()
        self.emergency.setObjectName("warning")
        banner = QHBoxLayout(self.emergency)
        self.emergency_label = QLabel()
        self.emergency_button = QPushButton(tr(strings.EMERGENCY_BUTTON, lang))
        self.emergency_button.setObjectName("primary")
        self.emergency_button.clicked.connect(self.emergency_clicked)
        banner.addWidget(self.emergency_label, 1)
        banner.addWidget(self.emergency_button)
        self.emergency.setVisible(False)
        layout.addWidget(self.emergency)

        top = QHBoxLayout()
        self.usage_label = QLabel()
        self.usage_label.setObjectName("title")
        self.drive_box = QComboBox()
        self.drive_box.setAccessibleName(tr(strings.DRIVE, lang))
        self.drive_box.currentTextChanged.connect(self._drive_picked)
        self.drive_box.setVisible(False)
        self.drive_box.setMinimumWidth(90)
        top.addWidget(self.usage_label, 1)
        top.addWidget(self.drive_box)
        layout.addLayout(top)

        self.bar = UsageBar()
        layout.addWidget(self.bar)
        self.legend = QLabel()
        self.legend.setObjectName("muted")
        self.legend.setWordWrap(True)
        layout.addWidget(self.legend)
        self.steam_note = QLabel()
        self.steam_note.setObjectName("muted")
        self.steam_note.setWordWrap(True)
        self.steam_note.setVisible(False)
        layout.addWidget(self.steam_note)

        self.card = QFrame()
        self.card.setObjectName("success")
        card = QVBoxLayout(self.card)
        card.setContentsMargins(20, 16, 20, 16)
        self.card_intro = QLabel(tr(strings.AFTER_CLEANING, lang))
        self.headline = QLabel()
        self.headline.setObjectName("headline")
        self.basis = QLabel()
        self.basis.setWordWrap(True)
        for w in (self.card_intro, self.headline, self.basis):
            card.addWidget(w)
        layout.addWidget(self.card)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.progress_label = QLabel(tr(strings.SCANNING, lang))
        self.progress_label.setObjectName("muted")
        self.progress_label.setVisible(False)
        layout.addWidget(self.progress_label)
        layout.addWidget(self.progress)

        actions = QHBoxLayout()
        self.make_room_button = QPushButton(tr(strings.MAKE_ROOM, lang))
        self.make_room_button.setObjectName("primary")
        self.free_up_button = QPushButton(tr(strings.FREE_UP, lang))
        self.compress_button = QPushButton(tr(strings.COMPRESS, lang))
        self.transfer_button = QPushButton(tr(strings.TRANSFER, lang))
        for button, signal in (
            (self.make_room_button, self.make_room_clicked),
            (self.free_up_button, self.free_up_clicked),
            (self.compress_button, self.compress_clicked),
            (self.transfer_button, self.transfer_clicked),
        ):
            button.clicked.connect(signal)
            button.setMinimumHeight(48)
            actions.addWidget(button, 1)
        layout.addLayout(actions)
        self.make_room_button.setDefault(True)
        self.setFocusProxy(self.make_room_button)

        bottom = QHBoxLayout()
        self.rescan_button = QPushButton(tr(strings.RESCAN, lang))
        self.rescan_button.clicked.connect(self.rescan_clicked)
        self.settings_button = QPushButton(tr(strings.SETTINGS, lang))
        self.settings_button.clicked.connect(self.settings_clicked)
        bottom.addStretch(1)
        bottom.addWidget(self.rescan_button)
        bottom.addWidget(self.settings_button)
        layout.addLayout(bottom)
        layout.addStretch(1)
        self._setting_drives = False

    def _drive_picked(self, text: str) -> None:
        if text and not self._setting_drives:
            self.drive_changed.emit(text[:1])

    def set_busy(self, busy: bool, message: str | None = None) -> None:
        self.progress.setVisible(busy)
        self.progress_label.setVisible(busy)
        if message:
            self.progress_label.setText(message)
        for button in (
            self.make_room_button,
            self.free_up_button,
            self.compress_button,
            self.transfer_button,
            self.rescan_button,
            self.drive_box,
        ):
            button.setEnabled(not busy)

    def show_report(
        self, report: ScanReport, drives: list[str], system_free: int, steam_found: bool = True
    ) -> None:
        lang = self.lang
        self.steam_note.setText("" if steam_found else tr(strings.STEAM_MISSING, lang))
        self.steam_note.setVisible(not steam_found)
        d = report.drive
        seg = usage_segments(report)
        self._setting_drives = True
        self.drive_box.clear()
        self.drive_box.addItems([f"{x}:" for x in drives])
        self.drive_box.setCurrentText(f"{d.drive}:")
        self._setting_drives = False
        self.drive_box.setVisible(len(drives) > 1)

        used = d.total_bytes - d.free_bytes
        self.usage_label.setText(
            tr(strings.USAGE, lang).format(drive=d.drive, total=gb(d.total_bytes), used=gb(used))
        )
        c = self.colors
        keys = ("bar_system", "bar_games", "bar_cleanable", "bar_free")
        values = (seg.system, seg.games, seg.cleanable, seg.free)
        plain = "  ".join(
            tr(part, lang).format(v=gb(v))
            for part, v in zip(strings.LEGEND_PARTS, values, strict=True)
        )
        self.legend.setText(
            "&nbsp;&nbsp;&nbsp;".join(
                f'<span style="color:{c[k]}">■</span> {tr(part, lang).format(v=gb(v))}'
                for k, part, v in zip(keys, strings.LEGEND_PARTS, values, strict=True)
            )
        )
        self.bar.set_parts([(v, c[k]) for k, v in zip(keys, values, strict=True)], plain)
        cap = report.capacity
        usable = max(0, d.free_bytes - cap.reserved_bytes)
        total_games = (usable + cap.reclaim_default_bytes) // cap.average_game_bytes
        self.headline.setText(tr(strings.MORE_GAMES, lang).format(n=total_games))
        basis_text = strings.BASIS_TYPICAL if cap.average_is_fallback else strings.BASIS_YOURS
        basis = tr(basis_text, lang).format(avg=gb(cap.average_game_bytes))
        self.basis.setText(
            tr(strings.RECLAIM_BASIS, lang).format(
                reclaim=gb(cap.reclaim_default_bytes), gained=cap.more_games_default, basis=basis
            )
        )
        low = system_free < EMERGENCY_BYTES
        if low:
            self.emergency_label.setText(
                tr(strings.EMERGENCY_BANNER, lang).format(
                    drive=os.environ.get("SYSTEMDRIVE", "C:")[:1], free=gb(system_free)
                )
            )
        self.emergency.setVisible(low)

    def visible_text(self) -> str:
        """Everything a user can read on the page (for tests and accessibility checks)."""
        labels = [w.text() for w in self.findChildren(QLabel)]
        return "\n".join(t for t in labels if t)
