# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le copertine dei file si leggono in un thread a parte: un disco esterno a riposo non blocca il clic.

Una lettura alla volta e vince l'ultima richiesta: le richieste superate (un altro clic nel frattempo) non leggono il
disco e i loro risultati non arrivano. I tag non passano di qui: sono già in memoria."""

import logging
import queue
import threading

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)
THREAD_NAME = "CoverLoader"


class CoverLoader(QObject):
    ready = Signal(object)     # (numero della richiesta, bytes della copertina o None), nel thread dell'interfaccia

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._generation = 0
        self._lock = threading.Lock()
        self._jobs = queue.Queue()
        self._thread = None

    def request(self, read) -> int:
        """read(): i bytes della copertina o None, chiamata nel thread delle copertine. Restituisce il numero della
        richiesta, da passare a current() quando arriva il risultato."""
        with self._lock:
            self._generation += 1
            generation = self._generation
        self._jobs.put((generation, read))
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name=THREAD_NAME, daemon=True)
            self._thread.start()
        return generation

    def cancel(self) -> None:
        """Le richieste in corso non contano più (per esempio: l'utente ha scelto un'immagine nuova)."""
        with self._lock:
            self._generation += 1

    def current(self, generation: int) -> bool:
        with self._lock:
            result = generation == self._generation
        return result

    def _work(self) -> None:
        running = True
        while running:
            generation, read = self._jobs.get()
            if self.current(generation):
                try:
                    data = read()
                except Exception:  # noqa: BLE001 - una copertina che non si legge è "nessuna copertina"
                    log.exception("Copertina non letta")
                    data = None
                if self.current(generation):
                    running = self._emit(generation, data)

    def _emit(self, generation: int, data) -> bool:
        """False se la finestra è già stata chiusa: il thread finisce."""
        try:
            self.ready.emit((generation, data))
            result = True
        except RuntimeError:
            result = False
        return result
