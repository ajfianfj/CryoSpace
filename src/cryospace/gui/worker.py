"""Run slow work (scan, clean, compress, store lookups) off the UI thread."""

from __future__ import annotations

import contextlib
import traceback
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

Report = Callable[[str], None]
Job = Callable[[Report], Any]


class WorkerSignals(QObject):
    progress = Signal(str)
    done = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    def __init__(self, job: Job) -> None:
        super().__init__()
        self.job = job
        self.signals = WorkerSignals()
        self.setAutoDelete(False)  # we keep a reference; signals must outlive run()

    def run(self) -> None:
        try:
            result = self.job(self._progress)
        except BaseException as exc:  # report everything, including KeyboardInterrupt
            detail = "".join(traceback.format_exception_only(type(exc), exc)).strip()
            self._emit(self.signals.failed, detail)
            return
        self._emit(self.signals.done, result)

    def _progress(self, message: str) -> None:
        self._emit(self.signals.progress, message)

    @staticmethod
    def _emit(signal: Any, value: Any) -> None:
        # The window may have closed while the job ran; then nobody is listening.
        with contextlib.suppress(RuntimeError):
            signal.emit(value)

    def start(self) -> None:
        _running.add(self)
        self.signals.done.connect(lambda _: _running.discard(self))
        self.signals.failed.connect(lambda _: _running.discard(self))
        QThreadPool.globalInstance().start(self)


_running: set[Worker] = set()


def run_in_background(
    job: Job,
    on_done: Callable[[Any], None],
    on_failed: Callable[[str], None],
    on_progress: Callable[[str], None] | None = None,
) -> Worker:
    worker = Worker(job)
    worker.signals.done.connect(on_done)
    worker.signals.failed.connect(on_failed)
    if on_progress is not None:
        worker.signals.progress.connect(on_progress)
    worker.start()
    return worker


_exclusive = [False]


def begin_exclusive() -> bool:
    """Claim the single "changes the disk" slot (clean, compress, decompress, undo,
    emergency). False if another such operation is already running."""
    if _exclusive[0]:
        return False
    _exclusive[0] = True
    return True


def end_exclusive() -> None:
    _exclusive[0] = False


def exclusive_running() -> bool:
    return _exclusive[0]


def busy() -> bool:
    """True while any background job is running (used to confirm closing the window)."""
    return bool(_running)
