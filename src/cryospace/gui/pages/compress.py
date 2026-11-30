"""Compression (spec §6/§6A): per-item mode, start in the background, undo per item."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cryospace import steam
from cryospace.compress.games import game_key
from cryospace.compress.software import TargetResult, soft_key
from cryospace.compress.state import State
from cryospace.display import gb
from cryospace.gui import worker
from cryospace.gui.worker import run_in_background
from cryospace.model import Text
from cryospace.settings import Settings

T = {
    "programs": Text("软件", "Programs"),
    "games": Text("游戏", "Games"),
    "done": Text("已压缩", "Compressed"),
    "start": Text("开始压缩", "Start compressing"),
    "intro": Text(
        "用 Windows 自带的透明压缩，文件内容不变，打开方式不变；游戏会先在这台电脑上测速，"
        "保证加载不会明显变慢。随时可以解压。",
        "Windows' built-in transparent compression: content and usage unchanged; games are "
        "benchmarked on this PC first so loading stays fast. Undo any time.",
    ),
    "default": Text("默认（{mode}）", "Default ({mode})"),
    "faster": Text("更快", "Faster"),
    "smaller": Text("更小", "Smaller"),
    "never": Text("不压缩", "Never"),
    "decompress": Text("解压", "Decompress"),
    "saved": Text("省下 {saved}", "saved {saved}"),
    "working": Text("正在压缩，可能需要几分钟……", "Compressing, this may take minutes…"),
    "partial": Text(
        "部分文件没能解压（可能正在使用，或需要管理员权限），记录已保留，可以稍后再试",
        "Some files could not be decompressed (in use, or needs admin); kept for a retry",
    ),
    "none": Text("还没有压缩过任何东西。", "Nothing compressed yet."),
}


def t(key: str, lang: str) -> str:
    return T[key].for_lang(lang)


@dataclass
class CompressServices:
    programs: Callable[[], list[Path]]
    games: Callable[[], list[steam.SteamGame]]
    state: Callable[[], State]
    compress_all: Callable[[Callable[[str], None]], list[str]]
    decompress: Callable[[str], TargetResult | None]


class CompressPage(QWidget):
    def __init__(self, lang: str, services: CompressServices) -> None:
        super().__init__()
        self.lang = lang
        self.services = services
        self.mode_boxes: dict[str, QComboBox] = {}
        self.decompress_buttons: dict[str, QPushButton] = {}
        layout = QVBoxLayout(self)
        intro = QLabel(t("intro", lang))
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        layout.addWidget(intro)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        layout.addWidget(self.log)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.start_button = QPushButton(t("start", lang))
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.start)
        bottom.addWidget(self.start_button)
        layout.addLayout(bottom)

    # --- lists ---------------------------------------------------------------------------

    def reload(self) -> None:
        self.tabs.clear()
        self.mode_boxes.clear()
        self.decompress_buttons.clear()
        settings = Settings.load()
        programs = [(soft_key(p), str(p)) for p in self.services.programs()]
        games = [(game_key(g.app_id), g.name) for g in self.services.games()]
        self.tabs.addTab(self._mode_list(programs, settings), t("programs", self.lang))
        self.tabs.addTab(self._mode_list(games, settings), t("games", self.lang))
        self.tabs.addTab(self._compressed_list(self.services.state()), t("done", self.lang))
        self._lock(worker.exclusive_running())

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

    def _mode_list(self, targets: list[tuple[str, str]], settings: Settings) -> QScrollArea:
        lang = self.lang
        default = t(settings.mode, lang)
        rows: list[QWidget] = []
        for key, name in targets:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(4, 2, 4, 2)
            label = QLabel(name)
            label.setWordWrap(True)
            combo = QComboBox()
            combo.setAccessibleName(name)
            combo.addItem(T["default"].for_lang(lang).format(mode=default), "default")
            for mode in ("faster", "smaller", "never"):
                combo.addItem(t(mode, lang), mode)
            current = settings.overrides.get(key, "default")
            combo.setCurrentIndex(max(0, combo.findData(current)))
            combo.currentIndexChanged.connect(lambda _i, k=key, c=combo: self._save(k, c))
            self.mode_boxes[key] = combo
            line.addWidget(label, 1)
            line.addWidget(combo)
            rows.append(row)
        return self._scroll(rows)

    def _compressed_list(self, state: State) -> QScrollArea:
        lang = self.lang
        rows: list[QWidget] = []
        if not state.entries:
            rows.append(QLabel(t("none", lang)))
        for entry in state.entries.values():
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(4, 2, 4, 2)
            text = QLabel(
                f"{entry.path}　{entry.algo}　"
                + T["saved"].for_lang(lang).format(saved=gb(entry.saved))
            )
            text.setWordWrap(True)
            button = QPushButton(t("decompress", lang))
            button.clicked.connect(lambda _c=False, k=entry.key: self.decompress(k))
            self.decompress_buttons[entry.key] = button
            line.addWidget(text, 1)
            line.addWidget(button)
            rows.append(row)
        return self._scroll(rows)

    def _save(self, key: str, combo: QComboBox) -> None:
        settings = Settings.load()
        value = combo.currentData()
        if value == "default":
            settings.overrides.pop(key, None)
        else:
            settings.overrides[key] = str(value)
        settings.save()

    # --- actions -------------------------------------------------------------------------

    def _lock(self, locked: bool) -> None:
        self.start_button.setEnabled(not locked)
        for button in self.decompress_buttons.values():
            button.setEnabled(not locked)

    def start(self) -> None:
        if not worker.begin_exclusive():
            return
        self._lock(True)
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
        self.log.appendPlainText(message)

    def decompress(self, key: str) -> None:
        if not worker.begin_exclusive():
            return
        self._lock(True)

        def job(progress: Any) -> TargetResult | None:
            return self.services.decompress(key)

        run_in_background(job, lambda r: self._decompressed(key, r), self._failed)

    def _decompressed(self, key: str, result: TargetResult | None) -> None:
        worker.end_exclusive()
        if result is not None and result.outcome == "partial":
            self.log.appendPlainText(f"{key}: {t('partial', self.lang)}")
        self.reload()

    def visible_text(self) -> str:
        parts = [w.text() for w in self.findChildren(QLabel) if w.text()]
        return "\n".join(parts)
