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


def _light_pixels(widget) -> int:
    """Quanti pixel quasi del grigio chiaro di theme.NOTE_ON_DARK ci sono nel disegno del widget."""
    image = widget.grab().toImage()
    target = int(theme.NOTE_ON_DARK[1:3], 16)
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if abs(color.red() - target) < 40 and abs(color.green() - target) < 40 and abs(color.blue() - target) < 40:
                count += 1
    return count


def test_empty_checkboxes_are_visible_on_the_dark_theme(monkeypatch):
    """Tema scuro: una casella vuota, da sola o in un elenco (la colonna iPhone degli Artisti), ha il bordo chiaro
    (prima era quasi nero sul nero). Sul tema chiaro il disegno di Fusion non cambia."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication, QCheckBox, QTreeWidget, QTreeWidgetItem
    app = QApplication.instance() or QApplication([])
    style = theme.ReadableStyle("Fusion")
    dark = QPalette(QColor("#1e1e1e"))
    widgets = []
    box = QCheckBox()
    tree = QTreeWidget()
    tree.setHeaderHidden(True)
    item = QTreeWidgetItem(["PROVA"])
    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
    item.setCheckState(0, Qt.Unchecked)
    tree.addTopLevelItem(item)
    for widget in (box, tree):
        widget.setStyle(style)
        widget.setPalette(dark)
        widget.resize(120, 40)
        widgets.append(widget)
    monkeypatch.setitem(theme._state, "dark", False)
    before = [_light_pixels(widget) for widget in widgets]
    monkeypatch.setitem(theme._state, "dark", True)
    after = [_light_pixels(widget) for widget in widgets]
    for light, dark_count in zip(before, after):
        assert dark_count >= light + 20                       # i quattro lati della casella
    assert contrast(theme.NOTE_ON_DARK, "#1e1e1e") >= 3      # WCAG 1.4.11: 3:1 per i bordi dei controlli


def test_editor_buttons_are_green_and_red_only_with_changes():
    """Editor dei tag (schede PC e iPhone): Salva verde e Annulla rosso; spenti (grigi) finché non cambi niente."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.gui.phone_tag_panel import PhoneTagPanel
    from myeasymp3toiphone.gui.tag_editor import TagEditor
    app = QApplication.instance() or QApplication([])
    for editor in (TagEditor(), PhoneTagPanel()):
        assert editor._save_button.property("role") == "go"
        assert editor._revert_button.property("role") == "danger"
        assert not editor._save_button.isEnabled() and not editor._revert_button.isEnabled()
