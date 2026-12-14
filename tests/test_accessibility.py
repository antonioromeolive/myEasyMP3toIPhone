# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Accessibilità: i testi si leggono (almeno 4,5:1 di contrasto, WCAG AA) sul tema chiaro e su quello scuro, e gli
stati dei brani e le ✕ hanno parole per lo screen reader (Assistente vocale), non solo segni e colori."""

import os

import pytest

from myeasymp3toiphone.gui import theme

LIGHT_BACKGROUNDS = ("#ffffff", "#f0f0f0")      # le tabelle e le finestre del tema chiaro (Fusion)
DARK_BACKGROUNDS = ("#1e1e1e", "#2d2d2d")       # quelle del tema scuro di Windows


def _luminance(color: str) -> float:
    channels = []
    for start in (1, 3, 5):
        value = int(color[start:start + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4)
    result = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    return result


def contrast(first: str, second: str) -> float:
    lighter = max(_luminance(first), _luminance(second))
    darker = min(_luminance(first), _luminance(second))
    result = (lighter + 0.05) / (darker + 0.05)
    return result


@pytest.mark.parametrize("background", [theme.GREEN, theme.GREEN_HOVER, theme.GREEN_DARK, theme.BLUE, theme.BLUE_HOVER,
                                        theme.BLUE_DARK, theme.RED, theme.RED_HOVER, theme.RED_DARK, theme.SELECTION])
def test_white_text_on_the_colored_buttons_is_readable(background):
    """Il testo bianco dei pulsanti verdi, blu e rossi, delle intestazioni e della selezione, anche al passaggio del
    mouse."""
    assert contrast("#ffffff", background) >= 4.5


@pytest.mark.parametrize("dark", [False, True])
def test_notes_and_status_texts_are_readable_on_both_themes(monkeypatch, dark):
    """Le note grigie e i testi verdi, rossi e arancioni: un colore per tema, perché uno solo non basta su entrambi."""
    monkeypatch.setitem(theme._state, "dark", dark)
    backgrounds = DARK_BACKGROUNDS if dark else LIGHT_BACKGROUNDS
    for color in (theme.note_color(), theme.ok_color(), theme.error_color(), theme.warn_color()):
        for background in backgrounds:
            assert contrast(color, background) >= 4.5, (color, background)
    sheet = theme.style_sheet(dark)
    assert theme.GRAY_TEXT not in sheet and theme.note_color() in sheet
    assert (theme.AMBER_ON_DARK in sheet) == dark


def test_states_and_remove_buttons_have_words_for_the_screen_reader():
    """La colonna iPhone della scheda PC dice a parole lo stato e l'azione in attesa (⟳ arancione e ⟳ blu non si
    distinguono senza colori); la ✕ di Applica e la colonna Sul PC della scheda iPhone hanno il loro testo."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from pathlib import Path
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone import provenance
    from myeasymp3toiphone.gui import iphone_panel
    from myeasymp3toiphone.gui.apply_dialog import ApplyDialog
    from myeasymp3toiphone.gui.main_window import MainWindow
    from myeasymp3toiphone.gui.track_model import COL_DEVICE
    from myeasymp3toiphone.library import Track
    from myeasymp3toiphone.pending import REPLACE
    from myeasymp3toiphone.phone_library import PhoneTrack
    from myeasymp3toiphone.tags import TrackTags
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        pc = []
        phone = []
        for number, year in ((1, "1990"), (2, "1991")):
            tags = TrackTags(title=f"Canzone {number}", artist="Artista Finto", album="Disco", year="1990")
            pc.append(Track(path=Path(f"C:/musica/Disco/{number}.mp3"), tags=tags))
            phone_tags = TrackTags(title=f"Canzone {number}", artist="Artista Finto", album="Disco", year=year)
            phone.append(PhoneTrack(pid=number, remote_path=f"/F01/{number}.mp3", size=100, length=200.0,
                                    tags=phone_tags, sync_id=10 + number))
        window.tracks = pc
        window._rebuild_views()
        window.set_phone_tracks(phone, "iPhone di prova")
        registry = provenance.Registry()
        for number in (1, 2):
            registry.record(provenance.Link(sync_id=10 + number, pc=provenance.computer_name(),
                                            path=str(pc[number - 1].path)))
        window.set_registry(registry)
        window.pending.set(pc[1].path, REPLACE)
        window.pending_changed()
        words = {}
        model = window._model
        for row in range(model.rowCount()):
            words[model.track(row).title] = model.data(model.index(row, COL_DEVICE), Qt.AccessibleTextRole)
        assert words == {"Canzone 1": "Sull'iPhone, con gli stessi tag",
                         "Canzone 2": "In attesa: Ricopia. Sull'iPhone, con tag diversi"}
        panel = window.iphone_panel
        panel._fill_music()
        cells = set()
        view = panel._music_view
        for index in range(view.topLevelItemCount()):
            cells.add(view.topLevelItem(index).data(iphone_panel.COL_PC, Qt.AccessibleTextRole))
        assert cells == {"Sul PC: la sorgente, con gli stessi tag", "Sul PC: la sorgente, con tag diversi"}
        dialog = ApplyDialog(window, window.pending_jobs(), window._remove_pending, panel.jobs_seconds,
                             panel.jobs_notes, False, "iPhone di prova")
        group = dialog._tree.topLevelItem(0)
        assert group.child(0).text(2) == "✕"
        assert group.child(0).data(2, Qt.AccessibleTextRole) == "Togli questa azione"
        dialog.close()
    finally:
        window.close()
        app.processEvents()
