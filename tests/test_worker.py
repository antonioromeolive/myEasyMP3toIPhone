# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le attese visibili del gestore delle operazioni (gui.worker.TaskRunner): il cursore durante l'operazione e mentre
la finestra si aggiorna, sempre rimesso a posto, anche quando la fine di un'operazione ne avvia un'altra."""

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QStatusBar

from myeasymp3toiphone.gui.worker import FINISHING_TEXT, TaskRunner, waiting


def _wait_until(app, condition, seconds=10.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert condition()


def _cursor():
    cursor = QApplication.overrideCursor()
    result = None if cursor is None else cursor.shape()
    return result


def test_cursor_during_and_after_operations():
    app = QApplication.instance() or QApplication([])
    status_bar = QStatusBar()                            # va tenuta: si porta via la scritta e la barra
    runner = TaskRunner(status_bar)
    seen = {}
    finished = []

    def second_done(value):
        finished.append(value)

    def first_done(value):
        seen["cursor"] = _cursor()                    # la finestra si aggiorna: cursore di attesa e scritta
        seen["label"] = runner._label.text()
        finished.append(value)
        runner.run("Seconda", lambda progress, cancel: 2, second_done)   # avviata dalla fine della prima

    assert runner.run("Prima", lambda progress, cancel: 1, first_done)
    assert _cursor() == Qt.BusyCursor                    # mentre lavora: la freccia con la clessidra
    _wait_until(app, lambda: len(finished) == 2)
    assert seen["cursor"] == Qt.WaitCursor and FINISHING_TEXT in seen["label"]
    _wait_until(app, lambda: _cursor() is None)
    assert not runner.is_busy and runner._label.isHidden()

    def broken(progress, cancel):
        raise ValueError("rotto")

    errors = []
    assert runner.run("Rotta", broken, lambda value: None, errors.append)
    _wait_until(app, lambda: errors)
    _wait_until(app, lambda: _cursor() is None)        # anche dopo un errore


def test_waiting_restores_the_cursor_after_an_error():
    QApplication.instance() or QApplication([])
    try:
        with waiting():
            assert _cursor() == Qt.WaitCursor
            raise OSError("disco staccato")
    except OSError:
        pass
    assert _cursor() is None
