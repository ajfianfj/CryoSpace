"""Confirmation before cleaning (spec §7).

* Items that can't be undone need the tick "我了解这些操作无法撤销".
* Each game to uninstall whose cloud saves aren't confirmed synced needs its own tick
  "我了解《…》的存档可能丢失", and offers copying the saves first.
The Start button stays disabled until every required tick is set.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from cryospace.display import size_text
from cryospace.gui import strings
from cryospace.gui.strings import tr
from cryospace.model import Category, ScanItem
from cryospace.steam_cloud import CloudStatus


class ConfirmDialog(QDialog):
    def __init__(
        self, items: Sequence[ScanItem], statuses: Mapping[str, CloudStatus], lang: str
    ) -> None:
        super().__init__()
        self.setWindowTitle(tr(strings.CONFIRM_TITLE, lang))
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(tr(strings.ABOUT_TO, lang)))
        for item in items:
            tag = f"  {tr(strings.PERMANENT, lang)}" if item.permanent else ""
            line = QLabel(f"• {item.title.for_lang(lang)}  {size_text(item, lang)}{tag}")
            line.setWordWrap(True)
            layout.addWidget(line)
        permanent = [i for i in items if i.permanent]
        if permanent:
            header = QLabel(tr(strings.PERMANENT_LIST, lang))
            header.setObjectName("badge")
            layout.addSpacing(6)
            layout.addWidget(header)
            for item in permanent:
                line = QLabel(
                    f"  ! {item.title.for_lang(lang)}  {size_text(item, lang)}  "
                    f"{tr(strings.PERMANENT, lang)}"
                )
                line.setObjectName("badge")
                line.setWordWrap(True)
                layout.addWidget(line)

        self.permanent_ack: QCheckBox | None = None
        if any(i.permanent for i in items):
            self.permanent_ack = QCheckBox(tr(strings.PERMANENT_ACK, lang))
            self.permanent_ack.toggled.connect(self._update)
            layout.addSpacing(8)
            layout.addWidget(self.permanent_ack)

        self.save_acks: dict[str, QCheckBox] = {}
        self.backup_boxes: dict[str, QCheckBox] = {}
        for item in items:
            if item.category is not Category.UNINSTALL:
                continue
            if statuses.get(item.id, CloudStatus.UNKNOWN) is CloudStatus.SYNCED:
                continue
            game = item.title.for_lang(lang)
            ack = QCheckBox(tr(strings.SAVES_ACK, lang).format(game=game))
            ack.setObjectName("badge")
            ack.toggled.connect(self._update)
            backup = QCheckBox(tr(strings.BACKUP, lang))
            backup.setChecked(False)
            self.save_acks[item.id] = ack
            self.backup_boxes[item.id] = backup
            layout.addWidget(ack)
            layout.addWidget(backup)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr(strings.CANCEL, lang))
        cancel.clicked.connect(self.reject)
        self.ok_button = QPushButton(tr(strings.OK, lang))
        self.ok_button.setObjectName("primary")
        self.ok_button.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.ok_button)
        layout.addLayout(buttons)
        cancel.setDefault(True)  # Enter never starts a clean by accident
        self._update()

    def _update(self) -> None:
        ok = self.permanent_ack is None or self.permanent_ack.isChecked()
        ok = ok and all(box.isChecked() for box in self.save_acks.values())
        self.ok_button.setEnabled(ok)

    def backups(self) -> list[str]:
        return [item_id for item_id, box in self.backup_boxes.items() if box.isChecked()]
