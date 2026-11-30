"""Emergency mode (spec §6B): the disk is full — free space step by step.

Steps (in order): release the emergency space → clear safe-to-delete caches → compress
rarely used programs → the user decides on system items / idle games → re-create the
emergency space. Must work when nothing can be written, so nothing here saves files.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from cryospace.gui import worker
from cryospace.gui.worker import run_in_background
from cryospace.model import Text

Step = Callable[[Callable[[str], None]], str]

STEP_NAMES = (
    Text("① 释放 1G 救急空间", "1. Release the 1 GB emergency space"),
    Text("② 清理放心删的缓存", "2. Clear safe-to-delete caches"),
    Text("③ 压缩不常用的软件", "3. Compress rarely used programs"),
    Text(
        "④ 还不够：打开清单，自己决定系统项目和久未游玩的游戏",
        "4. Still short: open the checklist for system items and idle games",
    ),
    Text("⑤ 重新建立救急空间", "5. Re-create the emergency space"),
)
RUN_ALL = Text("开始紧急释放", "Free space now")
INTRO = Text(
    "磁盘几乎满了。CryoSpace 会按下面的顺序一步步释放空间，每一步都不会删除你的个人文件。",
    "The disk is almost full. CryoSpace frees space step by step; no step deletes your "
    "personal files.",
)


class EmergencyPage(QWidget):
    finished = Signal()

    def __init__(self, lang: str, steps: Sequence[Step]) -> None:
        super().__init__()
        self.lang = lang
        self.steps = list(steps)
        layout = QVBoxLayout(self)
        intro = QLabel(INTRO.for_lang(lang))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        for name in STEP_NAMES:
            layout.addWidget(QLabel(name.for_lang(lang)))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        layout.addWidget(self.log, 1)
        self.run_all_button = QPushButton(RUN_ALL.for_lang(lang))
        self.run_all_button.setObjectName("primary")
        self.run_all_button.clicked.connect(self.run_all)
        layout.addWidget(self.run_all_button)

    def run_all(self) -> None:
        if not worker.begin_exclusive():
            return
        self.run_all_button.setEnabled(False)

        def job(progress: Any) -> list[str]:
            lines = []
            for step in self.steps:
                lines.append(step(progress))
            return lines

        run_in_background(job, self._done, self._failed, self.log.appendPlainText)

    def _done(self, lines: list[str]) -> None:
        worker.end_exclusive()
        self.run_all_button.setEnabled(True)
        for line in lines:
            if line:
                self.log.appendPlainText(line)
        self.finished.emit()

    def _failed(self, message: str) -> None:
        worker.end_exclusive()
        self.run_all_button.setEnabled(True)
        self.log.appendPlainText(message)
