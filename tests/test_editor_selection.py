# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from myeasymp3toiphone.gui import main_window as mw
from myeasymp3toiphone.library import Track
from myeasymp3toiphone.tags import TrackTags


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(mw.MainWindow, "_startup", lambda self: None)
    win = mw.MainWindow()
    monkeypatch.setattr(win, "_start_fingerprints", lambda: None)
    for number, title in enumerate(("Uno", "Due"), start=1):
        folder = tmp_path / str(number)
        folder.mkdir()
        win.root_folders.append(folder)
        tags = TrackTags(title=title, artist="Gruppo Finto", album="Disco", track_number=number)
        win.tracks.append(Track(path=folder / f"{title}.mp3", tags=tags))
    win._all_tracks = list(win.tracks)
    win._rebuild_views()
    yield win
    win._exit_checked = True
    win.close()
    app.processEvents()


def _draft(window):
    window._table.selectRow(0)
    title = window.editor._editors["title"]
    title.selectAll()
    QTest.keyClicks(title, "Bozza")
    window.editor.also_phone.setChecked(True)
    assert window.editor.has_unsaved_changes()
    return title


def _answer(monkeypatch, choice):
    prompts = []

    def answer(box):
        buttons = {button.text(): button for button in box.buttons()}
        prompts.append(set(buttons))
        buttons[choice].click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", answer)
    return prompts


def test_search_keeps_draft_and_stay_restores_hidden_selection(window, monkeypatch):
    title = _draft(window)
    prompts = _answer(monkeypatch, "Resta")
    window._search.setText("Gruppo")
    assert not prompts and title.text() == "Bozza" and window.editor.also_phone.isChecked()
    window._search.setText("Due")
    assert prompts == [{"Salva", "Scarta", "Resta"}]
    assert window._search.text() == "Gruppo" and window._selected_table_tracks() == [window.tracks[0]]
    assert title.text() == "Bozza" and window.editor.has_unsaved_changes() and window.editor.also_phone.isChecked()


@pytest.mark.parametrize("choice", ["Salva", "Scarta", "Resta"])
def test_change_selection_decides_about_previous_tracks_only(window, monkeypatch, choice):
    first, second = window.tracks
    title = _draft(window)
    prompts = _answer(monkeypatch, choice)
    queued = []
    monkeypatch.setattr(window, "queue_files", lambda tracks, action: queued.append((tracks, action)))
    window._table.selectRow(1)
    assert prompts == [{"Salva", "Scarta", "Resta"}]
    assert window._selected_table_tracks() == ([first] if choice == "Resta" else [second])
    assert title.text() == ("Bozza" if choice == "Resta" else "Due")
    assert window.editor.has_unsaved_changes() == (choice == "Resta")
    assert window.editor.also_phone.isChecked() == (choice == "Resta")
    assert window.overlay.changes_for(first.path) == ({"title": "Bozza"} if choice == "Salva" else {})
    assert not window.overlay.is_edited(second.path)
    assert queued == ([([first], mw.UPDATE)] if choice == "Salva" else [])


def test_phone_checkbox_alone_does_not_follow_selection(window, monkeypatch):
    prompts = _answer(monkeypatch, "Resta")
    window._table.selectRow(0)
    window.editor.also_phone.setChecked(True)
    window._table.selectRow(1)
    assert not prompts and not window.editor.also_phone.isChecked()


@pytest.mark.parametrize("selected", [True, False], ids=["selezionati", "tutte"])
@pytest.mark.parametrize("when", ["prima", "durante", "alla consegna"])
def test_cancel_reload_keeps_both_folders_and_skips_checks(window, monkeypatch, selected, when):
    before = list(window.tracks)
    title = _draft(window)
    checks = []

    def scan(folder, progress, cancel, *args):
        if when == "durante":
            cancel.set()
        return [Track(path=folder / "nuovo.mp3", tags=TrackTags(title="Nuovo"))]

    def run(_title, work, done):
        cancel = threading.Event()
        if when == "prima":
            cancel.set()
        result = work(None, cancel)
        if when == "alla consegna":
            cancel.set()
        done(result)
        return True

    monkeypatch.setattr(mw, "scan_folder", scan)
    monkeypatch.setattr(window.runner, "run", run)
    monkeypatch.setattr(window.iphone_panel, "check_missing_sources", lambda: checks.append("sorgenti"))
    if selected:
        window.reload_paths([track.path for track in before], then=lambda: checks.append("controllo"))
    else:
        window.reload_folder()
    assert not checks and window.tracks == before and window._all_tracks == before
    assert window._model.rowCount() == 2 and window._selected_table_tracks() == [before[0]]
    assert title.text() == "Bozza" and window.editor.also_phone.isChecked()


def test_album_button_selects_and_edits_visible_tracks(window):
    window.browser.albums.topLevelItem(1).setSelected(True)
    button = window._actions.button("edit")
    assert button.isEnabled() and not window._selected_table_tracks()
    button.click()
    assert window._selected_table_tracks() == window.tracks
    genre = window.editor._editors["genre"]
    assert genre.isEnabled()
    QTest.keyClicks(genre, "Jazz")
    window.editor._save_button.click()
    assert all(window.overlay.changes_for(track.path) == {"genre": "Jazz"} for track in window.tracks)
    assert not window.editor.has_unsaved_changes()


def test_mixed_read_only_selection_cannot_save_or_renumber(window):
    window.tracks[1].path = window.tracks[1].path.with_suffix(".WAV")
    window._rebuild_views()
    window._table.selectAll()
    button = window._actions.button("edit")
    assert not button.isEnabled() and "WAV" in button.toolTip()
    assert not window.editor._renumber_button.isEnabled() and not window.editor.also_phone.isEnabled()
    window._renumber_selection()
    window._apply_tag_changes({"genre": "Jazz"}, None)
    assert not window.overlay.entries
