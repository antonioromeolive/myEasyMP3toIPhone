# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from myeasymp3toiphone.gui.cover_loader import CoverLoader
from myeasymp3toiphone.library import album_folder


def _wait(app, condition) -> None:
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        app.processEvents()


def test_only_the_last_request_arrives_and_superseded_ones_do_not_read():
    """Un disco lento: mentre si legge la prima copertina arrivano altri due clic. Il secondo non legge il disco,
    arriva solo il terzo; un'immagine scelta a mano (cancel) non viene sostituita da una lettura in corso."""
    app = QApplication.instance() or QApplication([])
    loader = CoverLoader()
    arrived = []
    read = []
    slow = threading.Event()
    loader.ready.connect(lambda payload: arrived.append(payload) if loader.current(payload[0]) else None)

    def first():
        read.append("primo")
        slow.wait(5)
        return b"primo"

    loader.request(first)
    _wait(app, lambda: read == ["primo"])
    loader.request(lambda: read.append("secondo") or b"secondo")
    last = loader.request(lambda: read.append("terzo") or b"terzo")
    slow.set()
    _wait(app, lambda: arrived)
    assert arrived == [(last, b"terzo")] and read == ["primo", "terzo"]
    loader.request(lambda: slow.wait(0.2) and b"vecchia")
    loader.cancel()
    time.sleep(0.4)
    app.processEvents()
    assert arrived == [(last, b"terzo")]


def test_album_folder_is_the_same_when_remembered():
    paths = ["C:/m/Gruppo/Disco (Disc 2)/01.mp3", "C:/m/Disco/CD1/01.mp3", "C:/m/Gruppo/Disco/01.mp3"]
    first = [album_folder(path) for path in paths]
    again = [album_folder(path) for path in paths]
    assert first == again == [os.path.normpath("C:/m/Gruppo/Disco"), os.path.normpath("C:/m/Disco"),
                              os.path.normpath("C:/m/Gruppo/Disco")]
