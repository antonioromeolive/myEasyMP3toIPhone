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


def _png() -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    image = QImage(8, 8, QImage.Format_RGB32)
    image.fill(QColor(30, 120, 200))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    result = bytes(data)
    return result


def test_editor_says_the_cover_is_loading_only_when_it_is_slow(tmp_path):
    """Una copertina veloce arriva senza scritte; una lenta (disco a riposo) dopo COVER_WAIT_MS fa comparire
    «Lettura della copertina…», che lascia il posto all'immagine appena arriva."""
    from myeasymp3toiphone.gui import tag_editor
    from myeasymp3toiphone.library import Track
    from myeasymp3toiphone.tags import TrackTags
    app = QApplication.instance() or QApplication([])
    editor = tag_editor.TagEditor()
    png = _png()
    shown = []
    slow = threading.Event()
    label = editor._cover_label
    editor.cover_provider = lambda track: png if track.title == "Veloce" else (slow.wait(5) and png)
    fast = Track(tmp_path / "veloce.mp3", TrackTags(title="Veloce"))
    lazy = Track(tmp_path / "lenta.mp3", TrackTags(title="Lenta"))

    editor.set_tracks([fast])
    deadline = time.monotonic() + 5
    while label.pixmap().isNull() and time.monotonic() < deadline:
        shown.append(label.text())
        app.processEvents()
    assert not label.pixmap().isNull() and tag_editor.COVER_LOADING not in shown

    editor.set_tracks([lazy])
    _wait(app, lambda: label.text() == tag_editor.COVER_LOADING)
    assert label.text() == tag_editor.COVER_LOADING and label.pixmap().isNull()
    slow.set()
    _wait(app, lambda: not label.pixmap().isNull())
    assert not label.pixmap().isNull() and label.text() == ""
