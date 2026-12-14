"""Esecuzione delle operazioni lunghe in un thread separato, con avanzamento e annullamento."""

import logging
import threading
from contextlib import contextmanager
from typing import Callable, Optional

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QPushButton, QStatusBar

from ..i18n import tr
from ..iphone import IPhoneError, target_device

log = logging.getLogger(__name__)

FINISHING_TEXT = "aggiorno la finestra, attendi…"


@contextmanager
def waiting():
    """Il cursore di attesa mentre il thread dell'interfaccia lavora (rifare elenchi e risultati): la finestra in quel
    momento non risponde, e così si vede."""
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


class _Signals(QObject):
    progress = Signal(int, int, str)
    item = Signal(object)
    finished = Signal(object)
    failed = Signal(str)


class _Task(QRunnable):
    """Esegue fn(progress, cancel) e ne restituisce il risultato tramite segnali; con items, fn(progress, cancel, emit)
    consegna anche risultati parziali man mano (emit(valore) arriva nel thread dell'interfaccia)."""

    def __init__(self, fn: Callable, cancel: threading.Event, items: bool = False) -> None:
        super().__init__()
        self.fn = fn
        self.cancel = cancel
        self.items = items
        self.signals = _Signals()
        self.device_id = ""

    def _progress(self, index: int, total: int, text: str) -> None:
        self.signals.progress.emit(index, total, text)

    def _item(self, value) -> None:
        self._emit(self.signals.item, value)

    @Slot()
    def run(self) -> None:
        token = target_device.set(self.device_id)
        try:
            if self.items:
                value = self.fn(self._progress, self.cancel, self._item)
            else:
                value = self.fn(self._progress, self.cancel)
            self._emit(self.signals.finished, value)
        except IPhoneError as exc:
            self._emit(self.signals.failed, str(exc))
        except Exception as exc:  # noqa: BLE001 - qualsiasi errore va mostrato all'utente
            # nel log, non su una console: l'eseguibile a finestra non ne ha (sys.stderr è None)
            log.exception("Operazione non riuscita")
            self._emit(self.signals.failed, f"{type(exc).__name__}: {exc}")
        finally:
            target_device.reset(token)

    @staticmethod
    def _emit(signal, value) -> None:
        """Il risultato alla finestra. Se la finestra è già stata chiusa (si esce durante un'operazione) i segnali non
        ci sono più: non è un errore, il risultato non serve a nessuno."""
        try:
            signal.emit(value)
        except RuntimeError as exc:
            log.info("Risultato di un'operazione arrivato a programma chiuso: %s", exc)


class TaskRunner(QObject):
    """Gestisce un'operazione alla volta e ne mostra l'avanzamento nella barra di stato."""

    busy_changed = Signal(bool)
    error = Signal(str, str)  # titolo, messaggio
    progressed = Signal(str)  # il passo in corso, com'è scritto nella barra di stato (per chi lo mostra altrove)

    def __init__(self, status_bar: QStatusBar) -> None:
        super().__init__()
        self._pool = QThreadPool.globalInstance()
        self._task: Optional[_Task] = None
        self.device_id = ""
        self._title = ""
        self._label = QLabel()
        self._label.setStyleSheet("font-weight: 600")     # l'operazione in corso: si deve notare
        self._bar = QProgressBar()
        self._bar.setMaximumWidth(260)
        self._cancel_button = QPushButton("Annulla")
        self._cancel_button.clicked.connect(self.cancel)
        status_bar.addPermanentWidget(self._label)
        status_bar.addPermanentWidget(self._bar)
        status_bar.addPermanentWidget(self._cancel_button)
        self._set_visible(False)

    def _set_visible(self, visible: bool) -> None:
        self._label.setVisible(visible)
        self._bar.setVisible(visible)
        self._cancel_button.setVisible(visible)

    @property
    def is_busy(self) -> bool:
        result = self._task is not None
        return result

    @property
    def title(self) -> str:
        """Il nome dell'operazione in corso ("" se non ce n'è)."""
        result = self._title if self._task is not None else ""
        return result

    def run(self, title: str, fn: Callable, on_done: Callable,
            on_error: Optional[Callable] = None, on_item: Optional[Callable] = None) -> bool:
        """Avvia fn(progress, cancel); con on_item, fn(progress, cancel, emit) e on_item(valore) per ogni risultato
        parziale. Restituisce False se un'altra operazione è in corso."""
        if self._task is not None:
            self.error.emit("Operazione in corso", "Attendi la fine dell'operazione in corso.")
            started = False
        else:
            task = _Task(fn, threading.Event(), on_item is not None)
            task.device_id = self.device_id
            task.setAutoDelete(False)
            task.signals.progress.connect(self._on_progress)
            if on_item is not None:
                task.signals.item.connect(on_item)
            task.signals.finished.connect(lambda value: self._finish(on_done, value))
            task.signals.failed.connect(lambda message: self._fail(on_error, message))
            self._task = task
            self._title = title
            self._label.setText(title + "…")
            self._bar.setRange(0, 0)
            self._cancel_button.setEnabled(True)
            self._set_visible(True)
            # la freccia con la clessidra per tutta l'operazione: la finestra risponde, ma i pulsanti delle operazioni
            # sono spenti, e così si vede subito che il programma sta lavorando
            QApplication.setOverrideCursor(Qt.BusyCursor)
            self.busy_changed.emit(True)
            self._pool.start(task)
            started = True
        return started

    def cancel(self) -> None:
        if self._task is not None:
            self._task.cancel.set()
            self._cancel_button.setEnabled(False)
            self._label.setText(self._step_text("annullamento…"))

    def _step_text(self, text: str) -> str:
        """"Titolo: passo", con le due parti tradotte una per una: insieme, un modello generico del catalogo (come
        "{0} brani {1}") prenderebbe il testo intero e ne tradurrebbe solo un pezzo."""
        result = f"{tr(self._title)}: {tr(text)}"
        return result

    def _on_progress(self, index: int, total: int, text: str) -> None:
        if total > 0:
            self._bar.setRange(0, total)
            self._bar.setValue(index)
        else:
            # un passo senza un totale da contare: la barra "in corso", non ferma al numero del passo di prima
            # (sembrava bloccata al 99% dopo l'ultimo album della Verifica online)
            self._bar.setRange(0, 0)
        self._label.setText(self._step_text(text))
        self.progressed.emit(tr(text))

    def _done(self) -> None:
        self._task = None
        self._set_visible(False)
        QApplication.restoreOverrideCursor()   # quello dell'operazione (run)
        self.busy_changed.emit(False)

    def _finish(self, on_done: Callable, value) -> None:
        """Il lavoro è finito, ma on_done gira nel thread dell'interfaccia e con molti brani ci mette qualche secondo
        (elenchi, tabella, colonne dell'iPhone): intanto la finestra non risponde. La scritta resta, con il cursore di
        attesa, finché il ciclo degli eventi non torna libero: alla fine di on_done, o prima se on_done apre una
        finestra (che ha il suo ciclo: lì non si aspetta più). Un'operazione avviata da on_done si avvia normalmente."""
        self._task = None
        self._label.setText(self._step_text(FINISHING_TEXT))
        self._bar.setRange(0, 0)
        self._cancel_button.setVisible(False)
        self._label.repaint()                  # subito: dopo, fino alla fine di on_done, non si ridisegna niente
        QApplication.restoreOverrideCursor()   # quello dell'operazione (run)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QTimer.singleShot(0, self._finished_waiting)
        self.busy_changed.emit(False)
        on_done(value)

    def _finished_waiting(self) -> None:
        QApplication.restoreOverrideCursor()
        if self._task is None:
            self._set_visible(False)

    def _fail(self, on_error: Optional[Callable], message: str) -> None:
        title = self._title
        self._done()
        if on_error is not None:
            on_error(message)
        else:
            self.error.emit(title, message)


class _JobSignals(QObject):
    item = Signal(object)
    progress = Signal(int, int, str)
    finished = Signal()
    failed = Signal(str)


class _JobTask(QRunnable):
    def __init__(self, fn: Callable, cancel: threading.Event, signals: _JobSignals) -> None:
        super().__init__()
        self.fn = fn
        self.cancel = cancel
        self.signals = signals

    @Slot()
    def run(self) -> None:
        try:
            self.fn(self.signals.progress.emit, self.cancel, self.signals.item.emit)
            self.signals.finished.emit()
        except Exception as exc:  # noqa: BLE001 - qualsiasi errore va mostrato all'utente
            log.exception("Operazione in background non riuscita")
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")


class BackgroundJob(QObject):
    """Un lavoro lungo che non blocca il programma (a differenza di TaskRunner, che ne fa uno alla volta e ferma i
    pulsanti): fn(progress, cancel, emit) consegna i risultati man mano con emit(valore), che arrivano nel thread
    dell'interfaccia con il segnale item."""

    item = Signal(object)
    progress = Signal(int, int, str)
    finished = Signal()
    failed = Signal(str)

    def __init__(self, fn: Callable) -> None:
        super().__init__()
        self._cancel = threading.Event()
        self._signals = _JobSignals()
        self._signals.item.connect(self.item.emit)
        self._signals.progress.connect(self.progress.emit)
        self._signals.finished.connect(self._finish)
        self._signals.failed.connect(self._fail)
        self._task = _JobTask(fn, self._cancel, self._signals)
        self._task.setAutoDelete(False)
        self.running = False

    def start(self) -> None:
        self.running = True
        QThreadPool.globalInstance().start(self._task)

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        result = self._cancel.is_set()
        return result

    def _finish(self) -> None:
        self.running = False
        self.finished.emit()

    def _fail(self, message: str) -> None:
        self.running = False
        self.failed.emit(message)
