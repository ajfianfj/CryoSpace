"""Compression (spec §6/§6A): one click compresses everything that isn't on the
"do not compress" list — programs, Steam games (each benchmarked first) and folders the
user added. Decompressing makes room first if the drive is short."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFileSystemModel,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QTabWidget,
    QTreeView,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from cryospace import steam
from cryospace.compress.folders import folder_key
from cryospace.compress.games import game_key
from cryospace.compress.impact import GAME, PENDING, Impact, Level, grade
from cryospace.compress.software import TargetResult, soft_key
from cryospace.compress.state import State
from cryospace.display import gb
from cryospace.gui import worker
from cryospace.gui.worker import run_in_background
from cryospace.model import Text
from cryospace.settings import Settings

T = {
    "intro": Text(
        "用 Windows 自带的透明压缩：文件内容和打开方式都不变，随时可以解压。"
        "游戏会先在这台电脑上测速，保证加载不会明显变慢。",
        "Windows' built-in transparent compression: content and usage unchanged, undo any "
        "time. Games are benchmarked on this PC first so loading stays fast.",
    ),
    "mode": Text("压缩方式：", "Compression:"),
    "faster": Text("更快", "Faster"),
    "smaller": Text("更小", "Smaller"),
    "one_click": Text("一键压缩", "Compress all"),
    "summary": Text(
        "会压缩 {programs} 个软件、{games} 款游戏、{folders} 个你添加的文件夹；"
        "白名单里的 {never} 项不动。",
        "Compresses {programs} programs, {games} games and {folders} added folders; "
        "the {never} items on the do-not-compress list are left alone.",
    ),
    "high": Text(
        "其中 {n} 项压缩后影响大（见下面红字），建议点它旁边的「不压缩」。",
        "{n} of them would be hit hard (see the red text below): better click "
        "“Don't compress” next to them.",
    ),
    "todo": Text("要压缩的 ({n})", "To compress ({n})"),
    "whitelist": Text("不压缩白名单 ({n})", "Do not compress ({n})"),
    "done": Text("已压缩 ({n})", "Compressed ({n})"),
    "programs": Text("软件", "Programs"),
    "games": Text("游戏", "Games"),
    "folders": Text("你添加的文件夹", "Your folders"),
    "no_folders": Text(
        "还没有。可以把资料、素材、旧项目这类不是软件的文件夹也加进来。",
        "None yet. Add folders that aren't programs too: documents, assets, old projects.",
    ),
    "add": Text("+ 添加文件夹…", "+ Add folders…"),
    "pick_title": Text(
        "选择要压缩的文件夹（按住 Ctrl 或 Shift 可以选多个）",
        "Choose folders to compress (hold Ctrl or Shift to pick several)",
    ),
    "added": Text("已添加 {n} 个文件夹。", "Added {n} folders."),
    "refused": Text("没有添加：", "Not added:"),
    "never": Text("不压缩", "Don't compress"),
    "remove": Text("移除", "Remove"),
    "back": Text("移出白名单", "Compress again"),
    "empty_whitelist": Text(
        "白名单是空的。在「要压缩的」里点「不压缩」，就会加到这里。",
        "Empty. Click “Don't compress” on an item to put it here.",
    ),
    "decompress": Text("解压", "Decompress"),
    "saved": Text("省下 {saved}", "saved {saved}"),
    "none": Text("还没有压缩过任何东西。", "Nothing compressed yet."),
    "working": Text("正在压缩，可能需要几分钟……", "Compressing, this may take minutes…"),
    "partial": Text(
        "部分文件没能解压（可能正在使用，或需要管理员权限），记录已保留，可以稍后再试",
        "Some files could not be decompressed (in use, or needs admin); kept for a retry",
    ),
    "no_space": Text(
        "空间不够解压 {name}：能压缩的都已经压缩了，还差 {missing}。"
        "请先删除一些东西（比如用「一键瘦身」），再来解压。",
        "Not enough space to decompress {name}: everything possible is already compressed "
        "and {missing} is still missing. Delete something first (e.g. with Free up space), "
        "then try again.",
    ),
    "clean": Text("去清理", "Free up space"),
}


def t(key: str, lang: str) -> str:
    return T[key].for_lang(lang)


@dataclass
class CompressServices:
    programs: Callable[[], list[Path]]
    games: Callable[[], list[steam.SteamGame]]
    state: Callable[[], State]
    compress_all: Callable[[Callable[[str], None]], list[str]]
    decompress: Callable[[str, Callable[[str], None]], TargetResult | None]
    check_folder: Callable[[Path, list[Path]], Text | None] = field(
        default=lambda folder, taken: None
    )
    # How much compressing it will be felt. The real one looks through the folder.
    impact: Callable[[Path, str], Impact] = field(default=lambda path, kind: grade(kind, None))


@dataclass
class Target:
    key: str
    name: str
    path: str
    kind: str  # programs / games / folders


def folder_dialog(parent: QWidget | None, lang: str) -> QFileDialog:
    """Qt's own folder dialog with multi-select switched on (Windows' dialog allows one)."""
    dialog = QFileDialog(parent, t("pick_title", lang))
    dialog.setFileMode(QFileDialog.FileMode.Directory)
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dialog.setOption(QFileDialog.Option.ShowDirsOnly, True)
    for view in dialog.findChildren(QAbstractItemView):
        if isinstance(view, QListView | QTreeView):
            view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    return dialog


def chosen_folders(dialog: QFileDialog) -> list[Path]:
    """The folders highlighted in the dialog's list; Qt itself only reports one of them.
    With nothing highlighted, the folder the user opened or typed."""
    found: list[Path] = []
    for view in dialog.findChildren(QAbstractItemView):
        model = view.selectionModel()
        if not isinstance(view, QListView | QTreeView) or model is None:
            continue
        for index in model.selectedIndexes():
            if index.column() != 0:
                continue
            path = Path(str(index.data(QFileSystemModel.Roles.FilePathRole)))
            if path.is_dir() and path not in found:
                found.append(path)
    return found or [Path(p) for p in dialog.selectedFiles()]


def pick_folders(parent: QWidget, lang: str) -> list[Path]:
    dialog = folder_dialog(parent, lang)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return []
    return chosen_folders(dialog)


def impact_badge(impact: Impact | None, lang: str) -> QLabel:
    """The grade shown right after a name: 影响小 / 有些影响 / 影响大 (or "checking…")."""
    if impact is None:
        badge = QLabel(PENDING.for_lang(lang))
        badge.setObjectName("muted")
        return badge
    badge = QLabel(impact.label.for_lang(lang))
    badge.setObjectName(f"impact_{impact.level.value}")
    badge.setToolTip(impact.detail.for_lang(lang))
    badge.setAccessibleDescription(impact.detail.for_lang(lang))
    return badge


def impact_detail(impact: Impact | None, lang: str) -> QLabel | None:
    """The sentence under the row: always for a high grade (in red) and a medium one, and
    for a low one that has something to say. Otherwise it stays in the badge's tooltip."""
    if impact is None or not impact.worth_reading or impact == GAME:
        return None  # every game gets the same sentence: it is said once, above the games
    detail = QLabel(impact.detail.for_lang(lang))
    detail.setObjectName("danger" if impact.level is Level.HIGH else "muted")
    detail.setWordWrap(True)
    detail.setContentsMargins(4, 0, 4, 4)
    return detail


def games_note(lang: str) -> QLabel:
    """What compressing means for any game, said once above the games."""
    note = QLabel(GAME.detail.for_lang(lang))
    note.setObjectName("muted")
    note.setWordWrap(True)
    return note


class ImpactGrades:
    """Grades for the listed things, worked out in the background (it means looking through
    every folder) and remembered while the page is open."""

    def __init__(self, grade: Callable[[Path, str], Impact]) -> None:
        self.grade = grade
        self.known: dict[str, Impact] = {}
        self.loading = False

    def load(
        self, targets: list[Target], done: Callable[[], None], owner: QWidget | None = None
    ) -> None:
        missing = [x for x in targets if x.key not in self.known]
        if not missing or self.loading:
            return
        self.loading = True

        def job(progress: Any) -> dict[str, Impact]:
            return {x.key: self.grade(Path(x.path), x.kind) for x in missing}

        def finished(found: dict[str, Impact]) -> None:
            self.loading = False
            self.known.update(found)
            if owner is None or isValid(owner):  # the page may have been closed meanwhile
                done()

        def failed(message: str) -> None:
            self.loading = False

        run_in_background(job, finished, failed)


class CompressPage(QWidget):
    clean_requested = Signal()

    def __init__(self, lang: str, services: CompressServices) -> None:
        super().__init__()
        self.lang = lang
        self.services = services
        self.pick_folders: Callable[[QWidget, str], list[Path]] = pick_folders
        self.targets: list[Target] = []
        self.never_buttons: dict[str, QPushButton] = {}
        self.back_buttons: dict[str, QPushButton] = {}
        self.remove_buttons: dict[str, QPushButton] = {}
        self.decompress_buttons: dict[str, QPushButton] = {}
        self.grades = ImpactGrades(services.impact)

        layout = QVBoxLayout(self)
        intro = QLabel(t("intro", lang))
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        layout.addWidget(intro)

        top = QHBoxLayout()
        top.addWidget(QLabel(t("mode", lang)))
        self.faster = QRadioButton(t("faster", lang))
        self.smaller = QRadioButton(t("smaller", lang))
        top.addWidget(self.faster)
        top.addWidget(self.smaller)
        top.addStretch(1)
        layout.addLayout(top)

        action = QHBoxLayout()
        self.start_button = QPushButton(t("one_click", lang))
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.start)
        self.summary = QLabel()
        self.summary.setObjectName("muted")
        self.summary.setWordWrap(True)
        action.addWidget(self.start_button)
        action.addWidget(self.summary, 1)
        layout.addLayout(action)

        self.notice_box = QFrame()
        notice = QHBoxLayout(self.notice_box)
        notice.setContentsMargins(0, 0, 0, 0)
        self.notice = QLabel()
        self.notice.setObjectName("badge")
        self.notice.setWordWrap(True)
        self.clean_button = QPushButton(t("clean", lang))
        self.clean_button.clicked.connect(self.clean_requested)
        self.clean_button.setVisible(False)
        notice.addWidget(self.notice, 1)
        notice.addWidget(self.clean_button)
        self.notice_box.setVisible(False)
        layout.addWidget(self.notice_box)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        self.log.setVisible(False)
        layout.addWidget(self.log)

        self.faster.toggled.connect(self._save_mode)

    # --- lists ---------------------------------------------------------------------------

    def _all_targets(self) -> list[Target]:
        found = [Target(soft_key(p), p.name, str(p), "programs") for p in self.services.programs()]
        found += [
            Target(game_key(g.app_id), g.name, str(g.install_path), "games")
            for g in self.services.games()
        ]
        found += [
            Target(folder_key(Path(f)), Path(f).name, f, "folders")
            for f in Settings.load().extra_folders
        ]
        return found

    def reload(self) -> None:
        settings = Settings.load()
        self.faster.blockSignals(True)
        self.faster.setChecked(settings.mode == "faster")
        self.smaller.setChecked(settings.mode == "smaller")
        self.faster.blockSignals(False)
        self.targets = self._all_targets()
        todo = [x for x in self.targets if settings.mode_for(x.key) != "never"]
        never = [x for x in self.targets if settings.mode_for(x.key) == "never"]
        count = {k: sum(x.kind == k for x in todo) for k in ("programs", "games", "folders")}
        text = T["summary"].for_lang(self.lang).format(never=len(never), **count)
        high = sum(
            x.key in self.grades.known and self.grades.known[x.key].level is Level.HIGH
            for x in todo
        )
        if high:
            text += T["high"].for_lang(self.lang).format(n=high)
        self.summary.setText(text)
        self.summary.setObjectName("danger" if high else "muted")
        self.summary.style().unpolish(self.summary)
        self.summary.style().polish(self.summary)
        state = self.services.state()
        current = self.tabs.currentIndex()
        while self.tabs.count():  # drop the old lists right away, not at the next idle
            old = self.tabs.widget(0)
            self.tabs.removeTab(0)
            if old is not None:
                old.setParent(None)
                old.deleteLater()
        for d in (self.never_buttons, self.back_buttons, self.remove_buttons):
            d.clear()
        self.decompress_buttons.clear()
        lang = self.lang
        self.tabs.addTab(self._todo_tab(todo), T["todo"].for_lang(lang).format(n=len(todo)))
        self.tabs.addTab(
            self._whitelist_tab(never), T["whitelist"].for_lang(lang).format(n=len(never))
        )
        self.tabs.addTab(
            self._compressed_tab(state), T["done"].for_lang(lang).format(n=len(state.entries))
        )
        self.tabs.setCurrentIndex(max(0, current))
        self._lock(worker.exclusive_running())
        self.grades.load(self.targets, self.reload, self)  # fills in "checking…" later

    def _scroll(self, rows: list[QWidget]) -> QScrollArea:
        body = QWidget()
        layout = QVBoxLayout(body)
        for row in rows:
            layout.addWidget(row)
        layout.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(body)
        return area

    def _row(self, target: Target, buttons: list[QPushButton], graded: bool = True) -> QWidget:
        row = QWidget()
        column = QVBoxLayout(row)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        line = QHBoxLayout()
        line.setContentsMargins(4, 2, 4, 2)
        line.setSpacing(10)
        name = QLabel(target.name)
        name.setStyleSheet("font-weight: 600;")
        path = QLabel(target.path)
        path.setObjectName("muted")
        path.setWordWrap(True)
        line.addWidget(name)
        impact = self.grades.known.get(target.key)
        if graded:
            line.addWidget(impact_badge(impact, self.lang), 0, Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(path, 1)
        for button in buttons:
            line.addWidget(button)
        column.addLayout(line)
        detail = impact_detail(impact, self.lang) if graded else None
        if detail is not None:
            column.addWidget(detail)
        return row

    def _header(self, key: str) -> QLabel:
        label = QLabel(t(key, self.lang))
        label.setStyleSheet("font-weight: 600; margin-top: 6px;")
        return label

    def _todo_tab(self, todo: list[Target]) -> QWidget:
        rows: list[QWidget] = []
        for kind in ("programs", "games", "folders"):
            group = [x for x in todo if x.kind == kind]
            rows.append(self._header(kind))
            if kind == "games" and group:
                rows.append(games_note(self.lang))
            if kind == "folders" and not group:
                hint = QLabel(t("no_folders", self.lang))
                hint.setObjectName("muted")
                hint.setWordWrap(True)
                rows.append(hint)
            for target in group:
                never = QPushButton(t("never", self.lang))
                never.clicked.connect(lambda _c=False, k=target.key: self.set_never(k, True))
                self.never_buttons[target.key] = never
                buttons = [never]
                if kind == "folders":
                    remove = QPushButton(t("remove", self.lang))
                    remove.clicked.connect(lambda _c=False, p=target.path: self.remove_folder(p))
                    self.remove_buttons[target.key] = remove
                    buttons.append(remove)
                rows.append(self._row(target, buttons))
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._scroll(rows), 1)
        self.add_button = QPushButton(t("add", self.lang))
        self.add_button.clicked.connect(self.add_folders)
        bottom = QHBoxLayout()
        bottom.addWidget(self.add_button)
        bottom.addStretch(1)
        layout.addLayout(bottom)
        return tab

    def _whitelist_tab(self, never: list[Target]) -> QWidget:
        rows: list[QWidget] = []
        if not never:
            empty = QLabel(t("empty_whitelist", self.lang))
            empty.setObjectName("muted")
            rows.append(empty)
        for target in never:
            back = QPushButton(t("back", self.lang))
            back.clicked.connect(lambda _c=False, k=target.key: self.set_never(k, False))
            self.back_buttons[target.key] = back
            rows.append(self._row(target, [back]))
        return self._scroll(rows)

    def _compressed_tab(self, state: State) -> QWidget:
        lang = self.lang
        rows: list[QWidget] = []
        if not state.entries:
            rows.append(QLabel(t("none", lang)))
        for entry in state.entries.values():
            button = QPushButton(t("decompress", lang))
            button.clicked.connect(lambda _c=False, k=entry.key: self.decompress(k))
            self.decompress_buttons[entry.key] = button
            target = Target(
                entry.key,
                Path(entry.path).name,
                f"{entry.path}　" + T["saved"].for_lang(lang).format(saved=gb(entry.saved)),
                "",
            )
            rows.append(self._row(target, [button], graded=False))
        return self._scroll(rows)

    # --- choices -------------------------------------------------------------------------

    def _save_mode(self) -> None:
        settings = Settings.load()
        settings.mode = "faster" if self.faster.isChecked() else "smaller"
        settings.save()

    def set_never(self, key: str, never: bool) -> None:
        settings = Settings.load()
        if never:
            settings.overrides[key] = "never"
        else:
            settings.overrides.pop(key, None)
        settings.save()
        self.reload()

    def add_folders(self) -> None:
        picked = self.pick_folders(self, self.lang)
        if not picked:
            return
        settings = Settings.load()
        taken = [Path(x.path) for x in self.targets]
        added: list[Path] = []
        refused: list[str] = []
        for folder in picked:
            reason = self.services.check_folder(folder, taken)
            if reason is not None:
                refused.append(f"{folder}：{reason.for_lang(self.lang)}")
            else:
                added.append(folder)
                taken.append(folder)
        settings.extra_folders += [str(f) for f in added]
        settings.save()
        lines = [T["added"].for_lang(self.lang).format(n=len(added))] if added else []
        if refused:
            lines += [t("refused", self.lang), *refused]
        self._notice("\n".join(lines))
        self.reload()

    def remove_folder(self, path: str) -> None:
        settings = Settings.load()
        settings.extra_folders = [f for f in settings.extra_folders if f != path]
        settings.overrides.pop(folder_key(Path(path)), None)
        settings.save()
        self.reload()

    def _notice(self, text: str, clean: bool = False) -> None:
        self.notice.setText(text)
        self.clean_button.setVisible(clean)
        self.notice_box.setVisible(bool(text))

    # --- actions -------------------------------------------------------------------------

    def _lock(self, locked: bool) -> None:
        self.start_button.setEnabled(not locked)
        buttons = [
            *self.decompress_buttons.values(),
            *self.never_buttons.values(),
            *self.back_buttons.values(),
            *self.remove_buttons.values(),
        ]
        for button in buttons:
            button.setEnabled(not locked)
        if hasattr(self, "add_button"):
            self.add_button.setEnabled(not locked)

    def start(self) -> None:
        if not worker.begin_exclusive():
            return
        self._lock(True)
        self._notice("")
        self.log.setVisible(True)
        self.log.setPlainText(t("working", self.lang))

        def job(progress: Any) -> list[str]:
            return self.services.compress_all(progress)

        run_in_background(job, self._finished, self._failed, self.log.appendPlainText)

    def _finished(self, lines: list[str]) -> None:
        worker.end_exclusive()
        self.log.setPlainText("\n".join(lines))
        self.reload()

    def _failed(self, message: str) -> None:
        worker.end_exclusive()
        self._lock(False)
        self.log.setVisible(True)
        self.log.appendPlainText(message)

    def decompress(self, key: str) -> None:
        if not worker.begin_exclusive():
            return
        self._lock(True)
        self._notice("")
        self.log.setVisible(True)
        self.log.clear()

        def job(progress: Any) -> TargetResult | None:
            return self.services.decompress(key, progress)

        run_in_background(
            job, lambda r: self._decompressed(key, r), self._failed, self.log.appendPlainText
        )

    def _decompressed(self, key: str, result: TargetResult | None) -> None:
        worker.end_exclusive()
        if result is not None and result.outcome == "partial":
            self.log.appendPlainText(f"{key}: {t('partial', self.lang)}")
        if result is not None and result.outcome == "no_space":
            text = T["no_space"].for_lang(self.lang)
            self._notice(text.format(name=result.path.name, missing=gb(result.after)), True)
        self.reload()

    def visible_text(self) -> str:
        hidden = [] if self.notice_box.isVisibleTo(self) else [self.notice]
        parts = [w.text() for w in self.findChildren(QLabel) if w.text() and w not in hidden]
        return "\n".join(parts)
