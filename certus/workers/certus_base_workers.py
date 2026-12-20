import traceback
from collections.abc import Callable

import pyqtgraph.exporters  # pylint: disable=unused-import
from PyQt6.QtCore import (
    QObject,
    QThread,
    pyqtSignal,
)

from certus.core.certus_core import (
    NUMERICAL_FAULT_EXCEPTIONS,
)


class WorkerSignals(QObject):
    """

    Thread-safe signals for worker-to-GUI communication.

    Used by GenericWorker and other workers to emit signals

    from background threads to the main GUI thread.

    Signals:

        started: Emitted when the worker starts

        finished: Emitted when the worker finishes (with result)

        error: Emitted on error (tuple or str)

        progress: Emitted to update progress (int, str)

        update_stats: Emitted to update statistics (key, value)

        result: Emitted with the computation result

    """

    started = pyqtSignal()  # type: ignore[call-arg]

    finished = pyqtSignal(object)  # type: ignore[call-arg]

    error = pyqtSignal(object)  # type: ignore[call-arg]  # Was tuple, now object to support str tracebacks

    progress = pyqtSignal(int, str)  # type: ignore[call-arg]
    progress_sub = pyqtSignal(int, int, str, str)  # type: ignore[call-arg]
    progress_snapshot = pyqtSignal(object)  # type: ignore[call-arg]

    update_stats = pyqtSignal(str, object)  # type: ignore[call-arg]  # "Key", Value

    result = pyqtSignal(object)  # type: ignore[call-arg]

    live = pyqtSignal(object)  # type: ignore[call-arg]

# What a computed function can raise beyond the numerical faults: left uncaught, the thread ended without ``finished``
# nor ``error`` and the window waiting for one of them stayed busy (audit 2026-11-15, M-L3b).
_WORKER_FAULTS = (*NUMERICAL_FAULT_EXCEPTIONS, KeyError, IndexError, TypeError, AttributeError)


class GenericWorker(QThread):
    """

    Generic worker thread for running arbitrary functions in background.

    """

    def __init__(self, func: Callable, *args, **kwargs) -> None:

        super().__init__()

        self.func = func

        self.args = args

        self.kwargs = kwargs

        self.signals = WorkerSignals()

        self._stop = False

    def run(self) -> None:

        self.signals.started.emit()

        try:
            if "stop_check" in self.kwargs:
                self.kwargs["stop_check"] = lambda: self._stop

            res = self.func(*self.args, **self.kwargs)

            if not self._stop:
                self.signals.result.emit(res)

                self.signals.finished.emit(res)

        except _WORKER_FAULTS as e:
            # Send full traceback for better debugging

            tb_str = "".join(traceback.format_tb(e.__traceback__))

            self.signals.error.emit((type(e), e, tb_str))

    def stop(self) -> None:

        self._stop = True
