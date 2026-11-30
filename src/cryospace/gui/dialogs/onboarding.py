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
}


class OnboardingDialog(QDialog):
    def __init__(self, lang: str, services: ProtectionServices) -> None:
        super().__init__()
        self.services = services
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
        if self.protect_box.isChecked():
            self.services.turn_on()
        self.accept()
