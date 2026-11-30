"""The main window: a stack of pages with back navigation."""

from __future__ import annotations

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from cryospace import __version__
from cryospace.gui import strings, worker
from cryospace.gui.strings import tr


class MainWindow(QMainWindow):
    def __init__(self, lang: str) -> None:
        super().__init__()
        self.lang = lang
        self.setWindowTitle(f"CryoSpace {__version__}")
        self.setMinimumSize(720, 560)
        available = self.screen().availableGeometry()
        # The title bar is not part of the height: leave room for it so the bottom row of
        # buttons never ends up under the taskbar (e.g. 1920x1080 laptops at 150%).
        self.resize(min(900, available.width()), min(680, available.height() - 48))
        self._pages: dict[str, QWidget] = {}
        self._history: list[str] = []

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(12)
        header = QHBoxLayout()
        self.back_button = QPushButton(tr(strings.BACK, lang))
        self.back_button.setAccessibleName(tr(strings.BACK, lang))
        self.back_button.clicked.connect(self.back)
        self.back_button.setVisible(False)
        self.title = QLabel("CryoSpace")
        self.title.setObjectName("title")
        header.addWidget(self.back_button)
        header.addWidget(self.title, 1)
        layout.addLayout(header)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(root)

    def add_page(self, name: str, page: QWidget) -> QWidget:
        if name in self._pages:
            old = self._pages[name]
            self.stack.removeWidget(old)
            old.deleteLater()
        self._pages[name] = page
        self.stack.addWidget(page)
        return page

    def page(self, name: str) -> QWidget:
        return self._pages[name]

    def navigate(self, name: str, title: str | None = None) -> None:
        current = self.current_name()
        if current is not None and current != name:
            self._history.append(current)
        self.stack.setCurrentWidget(self._pages[name])
        self.title.setText(title or "CryoSpace")
        self.back_button.setVisible(bool(self._history))

    def back(self) -> None:
        if not self._history:
            return
        name = self._history.pop()
        self.stack.setCurrentWidget(self._pages[name])
        self.title.setText("CryoSpace" if not self._history else self.title.text())
        self.back_button.setVisible(bool(self._history))

    def home(self) -> None:
        self._history.clear()
        if "home" in self._pages:
            self.stack.setCurrentWidget(self._pages["home"])
        self.title.setText("CryoSpace")
        self.back_button.setVisible(False)

    def current_name(self) -> str | None:
        widget = self.stack.currentWidget()
        for name, page in self._pages.items():
            if page is widget:
                return name
        return None

    def tell(self, message: str) -> None:
        QMessageBox.information(self, "CryoSpace", message)

    def ask_close(self) -> bool:
        answer = QMessageBox.question(self, "CryoSpace", tr(strings.CLOSE_WHILE_BUSY, self.lang))
        return answer == QMessageBox.StandardButton.Yes

    def closeEvent(self, event: QCloseEvent) -> None:
        if worker.exclusive_running():
            # A clean or compression must finish: stopping halfway could leave a change
            # without its undo record.
            self.tell(tr(strings.CLOSE_REFUSED, self.lang))
            event.ignore()
            return
        if worker.busy() and not self.ask_close():
            event.ignore()
            return
        event.accept()
