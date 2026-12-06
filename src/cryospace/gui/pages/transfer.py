"""Move things to another drive. One sentence on top says what happens; the list shows every
folder found with its size; what can't be moved has its own tab and says why."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cryospace.display import gb
from cryospace.gui import worker
from cryospace.gui.pages.compress import pick_folders
from cryospace.gui.worker import run_in_background
from cryospace.model import Text
from cryospace.transfer.candidates import Candidate
from cryospace.transfer.mover import HEADROOM, Entry

T = {
    "to": Text("把 {drive} 盘的东西搬到", "Move things from drive {drive}: to"),
    "target": Text("{drive} 盘（剩 {free}）", "drive {drive}: ({free} free)"),
    "intro": Text(
        "搬走以后，软件照常打开，文件也还能在原来的位置看到，只是实际存到了另一个盘。"
        "每个文件都会先复制、逐个核对，确认一模一样才从这个盘删掉。随时可以搬回来。",
        "After moving, programs open as before and files still show up where they were; they "
        "are just stored on the other drive. Every file is copied and compared first, and "
        "only removed here once it is identical. You can move things back any time.",
    ),
    "no_target": Text(
        "这台电脑没有别的硬盘可以搬过去。", "This PC has no other hard drive to move things to."
    ),
    "scanning": Text(
        "正在查看 {drive} 盘上有哪些东西可以搬……", "Looking at what can be moved from {drive}:…"
    ),
    "can": Text("可以搬的 ({n})", "Can be moved ({n})"),
    "moved": Text("已经搬走的 ({n})", "Already moved ({n})"),
    "cannot": Text("不能搬的 ({n})", "Can't be moved ({n})"),
    "program": Text("软件", "Programs"),
    "personal": Text("个人文件夹", "Your folders"),
    "other": Text("{drive} 盘上的其他文件夹", "Other folders on {drive}:"),
    "added": Text("你添加的", "Added by you"),
    "none_can": Text("这个盘上没有找到可以搬的东西。", "Nothing on this drive can be moved."),
    "none_moved": Text("还没有搬过任何东西。", "Nothing has been moved yet."),
    "none_cannot": Text("没有。", "None."),
    "add": Text("+ 添加文件夹…", "+ Add folders…"),
    "refused": Text("没有添加：", "Not added:"),
    "nothing": Text("在上面勾选要搬的东西。", "Tick what you want to move."),
    "summary": Text(
        "已选 {n} 项，共 {size}。搬完后 {src} 盘多出 {size}，{dst} 盘还剩 {left}。",
        "{n} ticked, {size} in all. Afterwards drive {src}: gains {size} and drive {dst}: "
        "has {left} left.",
    ),
    "too_big": Text(
        "已选 {n} 项，共 {size}，{dst} 盘放不下（还差 {missing}）。请少选一些，或者换一个盘。",
        "{n} ticked, {size} in all: too much for drive {dst}: ({missing} short). Tick less, "
        "or pick another drive.",
    ),
    "start": Text("开始转移", "Move"),
    "confirm": Text(
        "要把这 {n} 项（共 {size}）从 {src} 盘搬到 {dst} 盘吗？\n\n"
        "搬的过程中请不要关机，也不要打开这些软件或文件夹。",
        "Move these {n} items ({size}) from drive {src}: to drive {dst}:?\n\n"
        "Don't shut down, and don't open these programs or folders, while it runs.",
    ),
    "working": Text(
        "正在转移，东西多的话需要一些时间……", "Moving; this takes a while for big folders…"
    ),
    "back": Text("搬回来", "Move back"),
    "now_at": Text("现在在 {dst}", "now at {dst}"),
    "admin": Text("需要管理员授权", "needs admin permission"),
}


def t(key: str, lang: str) -> str:
    return T[key].for_lang(lang)


@dataclass
class TransferServices:
    scan: Callable[[str, Callable[[str], None]], list[Candidate]]
    targets: Callable[[str], list[tuple[str, int]]]  # other drives, most free space first
    moved: Callable[[str], list[Entry]]
    move: Callable[[list[Path], str, Callable[[str], None]], list[str]]
    move_back: Callable[[Path, Callable[[str], None]], str]
    check: Callable[[Path], Candidate]


def _ask(parent: QWidget, text: str) -> bool:
    answer = QMessageBox.question(parent, "CryoSpace", text)
    return answer == QMessageBox.StandardButton.Yes


class TransferPage(QWidget):
    def __init__(self, lang: str, drive: str, services: TransferServices) -> None:
        super().__init__()
        self.lang = lang
        self.drive = drive[:1].upper()
        self.services = services
        self.pick_folders: Callable[[QWidget, str], list[Path]] = pick_folders
        self.confirm: Callable[[QWidget, str], bool] = _ask
        self.rows: list[Candidate] = []
        self.added: list[Candidate] = []
        self.boxes: dict[str, QCheckBox] = {}
        self.back_buttons: dict[str, QPushButton] = {}
        self.targets: list[tuple[str, int]] = []

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        heading = QLabel(T["to"].for_lang(lang).format(drive=self.drive))
        heading.setStyleSheet("font-weight: 600;")
        self.target_box = QComboBox()
        self.target_box.setAccessibleName(heading.text())
        self.target_box.setMinimumWidth(190)
        self.target_box.currentIndexChanged.connect(self._update)
        top.addWidget(heading)
        top.addWidget(self.target_box)
        top.addStretch(1)
        layout.addLayout(top)
        intro = QLabel(t("intro", lang))
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        layout.addWidget(intro)

        self.notice = QLabel()
        self.notice.setObjectName("badge")
        self.notice.setWordWrap(True)
        self.notice.setVisible(False)
        layout.addWidget(self.notice)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        self.log.setVisible(False)
        layout.addWidget(self.log)

        bottom = QHBoxLayout()
        self.add_button = QPushButton(t("add", lang))
        self.add_button.clicked.connect(self.add_folders)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.start_button = QPushButton(t("start", lang))
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.start)
        bottom.addWidget(self.add_button)
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(self.start_button)
        layout.addLayout(bottom)

    # --- loading -------------------------------------------------------------------------

    def reload(self) -> None:
        """Look at the drive again (in the background) and rebuild the lists."""
        self._lock(True)
        self.summary.setText(T["scanning"].for_lang(self.lang).format(drive=self.drive))

        def job(progress: Any) -> tuple[list[Candidate], list[tuple[str, int]], list[Entry]]:
            rows = self.services.scan(self.drive, progress)
            return rows, self.services.targets(self.drive), self.services.moved(self.drive)

        run_in_background(job, self._loaded, self._scan_failed)

    def _loaded(self, value: tuple[list[Candidate], list[tuple[str, int]], list[Entry]]) -> None:
        self.rows, self.targets, moved = value
        chosen = self.target()
        self.target_box.blockSignals(True)
        self.target_box.clear()
        for letter, free in self.targets:
            label = T["target"].for_lang(self.lang).format(drive=letter, free=gb(free))
            self.target_box.addItem(label, letter)
        if chosen is not None and self.target_box.findData(chosen) >= 0:
            self.target_box.setCurrentIndex(self.target_box.findData(chosen))
        self.target_box.blockSignals(False)
        self._build(moved)
        self._lock(worker.exclusive_running())
        self._update()

    def _scan_failed(self, message: str) -> None:
        self._lock(worker.exclusive_running())
        self.log.setVisible(True)
        self.log.appendPlainText(message)
        self._update()

    def _failed(self, message: str) -> None:
        worker.end_exclusive()
        self._lock(False)
        self.log.setVisible(True)
        self.log.appendPlainText(message)
        self._update()

    def target(self) -> str | None:
        data = self.target_box.currentData()
        return str(data) if data else None

    # --- lists ---------------------------------------------------------------------------

    def _scroll(self, widgets: list[QWidget]) -> QScrollArea:
        body = QWidget()
        column = QVBoxLayout(body)
        for widget in widgets:
            column.addWidget(widget)
        column.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(body)
        return area

    def _header(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("font-weight: 600; margin-top: 6px;")
        return label

    def _hint(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    def _line(self, first: QWidget, note: str, last: QWidget | None) -> QWidget:
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(4, 2, 4, 2)
        detail = self._hint(note)
        line.addWidget(first)
        line.addWidget(detail, 1)
        if last is not None:
            line.addWidget(last)
        return row

    def _build(self, moved: list[Entry]) -> None:
        lang = self.lang
        ticked = {key for key, box in self.boxes.items() if box.isChecked()}
        current = self.tabs.currentIndex()
        while self.tabs.count():
            old = self.tabs.widget(0)
            self.tabs.removeTab(0)
            if old is not None:
                old.setParent(None)
                old.deleteLater()
        self.boxes, self.back_buttons = {}, {}
        everything = [*self.rows, *self.added]
        can = [c for c in everything if c.movable]
        cannot = [c for c in everything if not c.movable]

        widgets: list[QWidget] = []
        if not can:
            widgets.append(self._hint(t("none_can", lang)))
        for kind in ("program", "personal", "other", "added"):
            group = [c for c in can if c.kind == kind]
            if not group:
                continue
            widgets.append(self._header(T[kind].for_lang(lang).format(drive=self.drive)))
            for item in group:
                box = QCheckBox(item.name)
                box.setChecked(str(item.path) in ticked)
                box.toggled.connect(self._update)
                self.boxes[str(item.path)] = box
                note = str(item.path) + (f"　{t('admin', lang)}" if item.needs_admin else "")
                size = QLabel(gb(item.bytes))
                size.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                widgets.append(self._line(box, note, size))
        self.tabs.addTab(self._scroll(widgets), T["can"].for_lang(lang).format(n=len(can)))

        widgets = [] if moved else [self._hint(t("none_moved", lang))]
        for entry in moved:
            name = QLabel(Path(entry.src).name)
            name.setStyleSheet("font-weight: 600;")
            button = QPushButton(t("back", lang))
            button.clicked.connect(lambda _c=False, s=entry.src: self.move_back(Path(s)))
            self.back_buttons[entry.src] = button
            where = T["now_at"].for_lang(lang).format(dst=entry.dst)
            widgets.append(self._line(name, f"{entry.src}　{gb(entry.bytes)}　{where}", button))
        self.tabs.addTab(self._scroll(widgets), T["moved"].for_lang(lang).format(n=len(moved)))

        widgets = [] if cannot else [self._hint(t("none_cannot", lang))]
        for item in cannot:
            name = QLabel(item.name)
            name.setStyleSheet("font-weight: 600;")
            reason = item.reason.for_lang(lang) if item.reason else ""
            widgets.append(self._line(name, f"{reason}　{item.path}", None))
        self.tabs.addTab(self._scroll(widgets), T["cannot"].for_lang(lang).format(n=len(cannot)))
        self.tabs.setCurrentIndex(max(0, current))

    # --- choices -------------------------------------------------------------------------

    def ticked(self) -> list[Candidate]:
        chosen = {key for key, box in self.boxes.items() if box.isChecked()}
        return [c for c in [*self.rows, *self.added] if str(c.path) in chosen]

    def _update(self) -> None:
        lang = self.lang
        items = self.ticked()
        target = self.target()
        size = sum(c.bytes for c in items)
        free = dict(self.targets).get(target or "", 0)
        fits = size + HEADROOM <= free
        if target is None:
            text = t("no_target", lang)
        elif not items:
            text = t("nothing", lang)
        elif fits:
            text = (
                T["summary"]
                .for_lang(lang)
                .format(
                    n=len(items), size=gb(size), src=self.drive, dst=target, left=gb(free - size)
                )
            )
        else:
            text = (
                T["too_big"]
                .for_lang(lang)
                .format(n=len(items), size=gb(size), dst=target, missing=gb(size + HEADROOM - free))
            )
        self.summary.setText(text)
        self.summary.setObjectName("" if fits or not items else "badge")
        self.summary.style().unpolish(self.summary)
        self.summary.style().polish(self.summary)
        ready = bool(items) and target is not None and fits
        self.start_button.setEnabled(ready and not worker.exclusive_running())

    def add_folders(self) -> None:
        picked = self.pick_folders(self, self.lang)
        if not picked:
            return
        known = {str(c.path).lower() for c in [*self.rows, *self.added]}
        new: list[Candidate] = []
        refused: list[str] = []
        for folder in picked:
            if str(folder).lower() in known:
                continue
            found = self.services.check(folder)
            if found.movable:
                new.append(found)
                known.add(str(folder).lower())
            else:
                reason = found.reason.for_lang(self.lang) if found.reason else ""
                refused.append(f"{folder}：{reason}")
        self.notice.setText("\n".join([t("refused", self.lang), *refused]) if refused else "")
        self.notice.setVisible(bool(refused))
        self.added += new
        self._build(self.services.moved(self.drive))
        for item in new:  # what was just picked is what the person wants to move
            self.boxes[str(item.path)].setChecked(True)
        self._update()

    # --- actions -------------------------------------------------------------------------

    def _lock(self, locked: bool) -> None:
        for box in self.boxes.values():
            box.setEnabled(not locked)
        for button in self.back_buttons.values():
            button.setEnabled(not locked)
        self.add_button.setEnabled(not locked)
        self.target_box.setEnabled(not locked)
        if locked:
            self.start_button.setEnabled(False)

    def start(self) -> None:
        items, target = self.ticked(), self.target()
        if not items or target is None:
            return
        question = (
            T["confirm"]
            .for_lang(self.lang)
            .format(n=len(items), size=gb(sum(c.bytes for c in items)), src=self.drive, dst=target)
        )
        if not self.confirm(self, question) or not worker.begin_exclusive():
            return
        self._lock(True)
        self.notice.setVisible(False)
        self.log.setVisible(True)
        self.log.setPlainText(t("working", self.lang))
        paths = [c.path for c in items]
        self.added = [c for c in self.added if c.path not in paths]

        def job(progress: Any) -> list[str]:
            return self.services.move(paths, target, progress)

        run_in_background(job, self._finished, self._failed, self.log.appendPlainText)

    def _finished(self, lines: list[str]) -> None:
        worker.end_exclusive()
        self.log.setPlainText("\n".join(lines))
        self.boxes = {}
        self.reload()

    def move_back(self, src: Path) -> None:
        if not worker.begin_exclusive():
            return
        self._lock(True)
        self.log.setVisible(True)
        self.log.setPlainText(t("working", self.lang))

        def job(progress: Any) -> list[str]:
            return [self.services.move_back(src, progress)]

        run_in_background(job, self._finished, self._failed, self.log.appendPlainText)

    def visible_text(self) -> str:
        hidden = [] if self.notice.isVisibleTo(self) else [self.notice]
        parts = [w.text() for w in self.findChildren(QLabel) if w.text() and w not in hidden]
        parts += [b.text() for b in self.findChildren(QCheckBox)]
        return "\n".join(parts)
