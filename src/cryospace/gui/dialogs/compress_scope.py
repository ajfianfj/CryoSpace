"""Checklist → "选择不压缩的（白名单）": what one-click compression covers on one drive.

Ticked rows get compressed; an unticked row goes on the "do not compress" list (the same
list the compression page shows). Folders that aren't programs can be added here too.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from cryospace.compress.folders import folder_key
from cryospace.compress.games import game_key
from cryospace.compress.scope import on_drive
from cryospace.compress.software import soft_key
from cryospace.gui import strings
from cryospace.gui.pages.compress import (
    CompressServices,
    ImpactGrades,
    Target,
    games_note,
    impact_badge,
    impact_detail,
    pick_folders,
    t,
)
from cryospace.gui.strings import tr
from cryospace.model import Text
from cryospace.settings import Settings

TITLE = Text("{drive} 盘：选择要压缩的", "Drive {drive}: choose what to compress")
INTRO = Text(
    "打勾的会被压缩。去掉勾就进了白名单，以后一键压缩都不会动它；想恢复，再勾上就行。",
    "Ticked items are compressed. Untick one to put it on the do-not-compress list; tick it "
    "again to take it off.",
)
EMPTY = Text(
    "这个盘上还没有找到软件或 Steam 游戏。可以点「添加文件夹」把想压缩的文件夹加进来。",
    "No programs or Steam games found on this drive. Use “Add folders” to add your own.",
)
SAVE = Text("保存", "Save")
OTHER_DRIVE = Text(
    "不在 {drive} 盘上（请切换到它所在的盘再添加）",
    "not on drive {drive} (switch to its drive to add it)",
)


class CompressScopeDialog(QDialog):
    def __init__(
        self, lang: str, drive: str, services: CompressServices, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.lang = lang
        self.drive = drive[:1].upper()
        self.services = services
        self.changed = False
        self.pick_folders: Callable[[QWidget, str], list[Path]] = pick_folders
        self.added: list[Path] = []
        self.boxes: dict[str, QCheckBox] = {}
        self._others: list[Path] = []  # compression targets on other drives
        self.grades = ImpactGrades(services.impact)
        self.setWindowTitle(TITLE.for_lang(lang).format(drive=self.drive))
        self.setMinimumSize(640, 480)

        layout = QVBoxLayout(self)
        intro = QLabel(tr(INTRO, lang))
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        layout.addWidget(intro)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        layout.addWidget(self.area, 1)
        self.notice = QLabel()
        self.notice.setObjectName("badge")
        self.notice.setWordWrap(True)
        self.notice.setVisible(False)
        layout.addWidget(self.notice)

        buttons = QHBoxLayout()
        self.add_button = QPushButton(t("add", lang))
        self.add_button.clicked.connect(self.add_folders)
        cancel = QPushButton(tr(strings.CANCEL, lang))
        cancel.clicked.connect(self.reject)
        self.ok_button = QPushButton(tr(SAVE, lang))
        self.ok_button.setObjectName("primary")
        self.ok_button.clicked.connect(self.accept)
        buttons.addWidget(self.add_button)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok_button)
        layout.addLayout(buttons)
        self._fill()

    def _targets(self) -> list[Target]:
        """Everything in the compression list on this drive; the rest goes to ``_others``."""
        found = [Target(soft_key(p), p.name, str(p), "programs") for p in self.services.programs()]
        found += [
            Target(game_key(g.app_id), g.name, str(g.install_path), "games")
            for g in self.services.games()
        ]
        folders = [*(Path(f) for f in Settings.load().extra_folders), *self.added]
        found += [Target(folder_key(f), f.name, str(f), "folders") for f in folders]
        self._others = [Path(x.path) for x in found if not on_drive(x.path, self.drive)]
        return [x for x in found if on_drive(x.path, self.drive)]

    def _fill(self) -> None:
        lang = self.lang
        settings = Settings.load()
        ticks = {key: box.isChecked() for key, box in self.boxes.items()}
        self.boxes = {}
        body = QWidget()
        rows = QVBoxLayout(body)
        targets = self._targets()
        if not targets:
            empty = QLabel(tr(EMPTY, lang))
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            rows.addWidget(empty)
        for kind in ("programs", "games", "folders"):
            group = [x for x in targets if x.kind == kind]
            if not group:
                continue
            header = QLabel(t(kind, lang))
            header.setStyleSheet("font-weight: 600; margin-top: 6px;")
            rows.addWidget(header)
            if kind == "games":
                rows.addWidget(games_note(lang))
            for target in group:
                line = QHBoxLayout()
                box = QCheckBox(target.name)
                box.setChecked(ticks.get(target.key, settings.mode_for(target.key) != "never"))
                self.boxes[target.key] = box
                path = QLabel(target.path)
                path.setObjectName("muted")
                path.setWordWrap(True)
                impact = self.grades.known.get(target.key)
                line.addWidget(box)
                line.addWidget(impact_badge(impact, lang))
                line.addWidget(path, 1)
                rows.addLayout(line)
                detail = impact_detail(impact, lang)
                if detail is not None:
                    rows.addWidget(detail)
        rows.addStretch(1)
        self.area.setWidget(body)
        self.grades.load(targets, self._fill, self)  # fills in "checking…" later

    def add_folders(self) -> None:
        picked = self.pick_folders(self, self.lang)
        if not picked:
            return
        taken = [*(Path(x.path) for x in self._targets()), *self._others]
        refused: list[str] = []
        for folder in picked:
            reason = (
                self.services.check_folder(folder, taken)
                if on_drive(folder, self.drive)
                else Text(*(s.format(drive=self.drive) for s in (OTHER_DRIVE.zh, OTHER_DRIVE.en)))
            )
            if reason is not None:
                refused.append(f"{folder}：{reason.for_lang(self.lang)}")
            else:
                self.added.append(folder)
                taken.append(folder)
        self.notice.setText("\n".join([t("refused", self.lang), *refused]) if refused else "")
        self.notice.setVisible(bool(refused))
        self._fill()

    def accept(self) -> None:
        settings = Settings.load()
        before = (dict(settings.overrides), list(settings.extra_folders))
        for key, box in self.boxes.items():
            if not box.isChecked():
                settings.overrides[key] = "never"
            elif settings.overrides.get(key) == "never":
                del settings.overrides[key]
        settings.extra_folders += [str(f) for f in self.added]
        self.changed = (settings.overrides, settings.extra_folders) != before
        if self.changed:
            settings.save()
        super().accept()
