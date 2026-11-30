"""First run (spec §6A/§6B): choose 更快 / 更小, and decide about the daily check.

The 1 GB emergency space is always on and needs no question. The daily check creates a
scheduled task, which changes the system, so it is only turned on if the user ticks it.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from cryospace.gui.pages.settings import ProtectionServices
from cryospace.model import Text
from cryospace.settings import Settings

T = {
    "title": Text("欢迎使用 CryoSpace", "Welcome to CryoSpace"),
    "intro": Text(
        "CryoSpace 帮你安全地腾出空间，让硬盘装下更多游戏。"
        "先选一下压缩方式（以后可以在设置里改）：",
        "CryoSpace safely frees space so more games fit. First, choose how to compress "
        "(you can change this later in Settings):",
    ),
    "faster": Text(
        "更快（推荐）：软件打开通常更快，游戏加载最多慢 5%",
        "Faster (recommended): programs usually open faster; games load ≤5% slower",
    ),
    "smaller": Text(
        "更小：多省约 10%，游戏加载最多慢 10%",
        "Smaller: about 10% more saved; games load ≤10% slower",
    ),
    "protect": Text(
        "开启每天检查空间：空间快满时自动压缩你自己文件夹里不常用的软件，从不删除东西",
        "Turn on a daily space check: when space runs low, rarely used programs in your own "
        "folders get compressed; nothing is ever deleted",
    ),
    "start": Text("开始使用", "Get started"),
    "failed": Text(
        "没能开启每天检查（可能无法创建计划任务）。可以直接点“开始使用”，以后在设置里再试。",
        "The daily check could not be turned on (the scheduled task was not created). "
        "Click Get started to go on; you can try again in Settings.",
    ),
}


class OnboardingDialog(QDialog):
    def __init__(self, lang: str, services: ProtectionServices) -> None:
        super().__init__()
        self.services = services
        self.lang = lang
        self.setWindowTitle(T["title"].for_lang(lang))
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        intro = QLabel(T["intro"].for_lang(lang))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.faster = QRadioButton(T["faster"].for_lang(lang))
        self.smaller = QRadioButton(T["smaller"].for_lang(lang))
        self.faster.setChecked(True)
        layout.addWidget(self.faster)
        layout.addWidget(self.smaller)
        layout.addSpacing(8)
        self.protect_box = QCheckBox(T["protect"].for_lang(lang))
        self.protect_box.setChecked(False)
        layout.addWidget(self.protect_box)
        self.status = QLabel()
        self.status.setObjectName("badge")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        start = QPushButton(T["start"].for_lang(lang))
        start.setObjectName("primary")
        start.clicked.connect(self.finish)
        buttons.addWidget(start)
        layout.addLayout(buttons)

    def finish(self) -> None:
        settings = Settings.load()
        settings.mode = "smaller" if self.smaller.isChecked() else "faster"
        settings.onboarded = True
        settings.protect_asked = True
        settings.save()
        if self.protect_box.isChecked() and not self._turn_on():
            self.protect_box.setChecked(False)
            self.status.setText(T["failed"].for_lang(self.lang))
            return
        self.accept()

    def _turn_on(self) -> bool:
        try:
            return self.services.turn_on()
        except Exception:  # schtasks or the file system said no; the user is told instead
            return False
