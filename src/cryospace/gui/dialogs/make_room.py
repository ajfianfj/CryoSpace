""" "装新游戏，帮我腾地方": which game (store link / app id) or how much space."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from cryospace.display import gb
from cryospace.gui import strings
from cryospace.gui.strings import tr
from cryospace.gui.worker import run_in_background
from cryospace.model import Text
from cryospace.store import parse_size

Lookup = Callable[[str], "tuple[str, int] | None"]

PROMPT = Text(
    "粘贴 Steam 商店链接、输入游戏编号，或者直接输入需要的大小（例如 130G）：",
    "Paste a Steam store link, type an app id, or the size you need (e.g. 130G):",
)
FIND = Text("查询", "Find")
LOOKING = Text("正在查询 Steam 商店……", "Asking the Steam store…")
FOUND = Text("《{name}》需要 {size}", "{name} needs {size}")
NOT_FOUND = Text(
    "查不到这款游戏需要多大空间，请在下面直接填写：", "Couldn't get the size; enter it below:"
)
GB_SUFFIX = " GB"


class MakeRoomDialog(QDialog):
    def __init__(self, lang: str, lookup: Lookup) -> None:
        super().__init__()
        self.lang = lang
        self.lookup = lookup
        self.value: tuple[str, int] | None = None
        self.setWindowTitle(tr(strings.MAKE_ROOM, lang))
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        prompt = QLabel(tr(PROMPT, lang))
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setAccessibleName(tr(PROMPT, lang))
        self.input.returnPressed.connect(self.look_up)
        self.find_button = QPushButton(tr(FIND, lang))
        self.find_button.clicked.connect(self.look_up)
        row.addWidget(self.input, 1)
        row.addWidget(self.find_button)
        layout.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.size_box = QSpinBox()
        self.size_box.setRange(0, 2000)
        self.size_box.setSuffix(GB_SUFFIX)
        self.size_box.setVisible(False)
        self.size_box.valueChanged.connect(self._typed_size)
        layout.addWidget(self.size_box)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr(strings.CANCEL, lang))
        cancel.clicked.connect(self.reject)
        self.ok_button = QPushButton(tr(strings.OK, lang))
        self.ok_button.setObjectName("primary")
        self.ok_button.setEnabled(False)
        self.ok_button.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok_button)
        layout.addLayout(buttons)

    def look_up(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        size = parse_size(text)
        if size is not None:
            self._resolved((text, size))
            return
        self.find_button.setEnabled(False)
        self.status.setText(tr(LOOKING, self.lang))

        def job(progress: Any) -> tuple[str, int] | None:
            return self.lookup(text)

        run_in_background(job, self._looked_up, lambda message: self._looked_up(None))

    def _looked_up(self, value: tuple[str, int] | None) -> None:
        self.find_button.setEnabled(True)
        if value is None:
            self.value = None
            self.status.setText(tr(NOT_FOUND, self.lang))
            self.size_box.setVisible(True)
            self.size_box.setFocus()
            self.ok_button.setEnabled(False)
            return
        self._resolved(value)

    def _resolved(self, value: tuple[str, int]) -> None:
        self.value = value
        self.size_box.setVisible(False)
        self.status.setText(tr(FOUND, self.lang).format(name=value[0], size=gb(value[1])))
        self.ok_button.setEnabled(True)

    def _typed_size(self, gigabytes: int) -> None:
        if gigabytes <= 0:
            self.value = None
            self.ok_button.setEnabled(False)
            return
        self.value = (self.input.text().strip() or "?", gigabytes * 1_000_000_000)
        self.ok_button.setEnabled(True)
