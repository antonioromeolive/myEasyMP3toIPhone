# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le correzioni sul PC: solo in sospeso (i file non cambiano) o anche nei file (solo dopo l'elenco dei file e dei
campi approvato; i campi spenti restano in sospeso). Nomi e valori inventati."""

import os
import threading
import time

import pytest

from conftest import write_mp3
from myeasymp3toiphone import scan
from myeasymp3toiphone.library import scan_folder
from myeasymp3toiphone.tags import TrackTags, read_tags, write_tags


def _tagged(path, **values):
    write_mp3(path)
    write_tags(path, TrackTags(**values))


def test_phone_to_pc_shows_the_file_and_preserves_unapproved_edits(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.gui.main_window import MainWindow
    from myeasymp3toiphone.gui.pc_write import PcWriteDialog
    from myeasymp3toiphone.library import load_track
    from myeasymp3toiphone.phone_library import PhoneTrack
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "Brano.mp3"
    _tagged(path, title="Sul disco", genre="Pop", year="2001")
    track = load_track(path)
    phone = PhoneTrack(pid=1, remote_path="Brano.mp3", length=1, size=100,
                       tags=TrackTags(title="Dal telefono", genre="Jazz", year="2000"))
    window = MainWindow()
    shown = {}

    def approve(dialog):
        for index in range(dialog._tree.topLevelItemCount()):
            row = dialog._tree.topLevelItem(index)
            shown[row.text(1)] = (row.text(2), row.text(3))
        dialog._boxes["year"].setChecked(False)
        return True

    try:
        window.tracks = [track]
        window.overlay.set_tags(track, TrackTags(title="In sospeso", genre="Jazz", year="1999"))
        window.overlay.set_cover(track, b"copertina")
        monkeypatch.setattr(PcWriteDialog, "exec", approve)
        window.iphone_panel._align_to_pc([(phone, track)])
        _wait_idle(window, app)
        assert shown == {"Titolo": ("Sul disco", "Dal telefono"), "Anno": ("2001", "2000")}
        assert read_tags(path)[0] == TrackTags(title="Dal telefono", genre="Pop", year="2001")
        assert window.overlay.changes_for(path) == {"genre": "Jazz", "year": "1999"}
        assert window.overlay.cover_for(path) == b"copertina"
    finally:
        window._exit_checked = True
        window.close()
        app.processEvents()


@pytest.mark.parametrize("started", [0, 1, 2])
def test_pc_write_stops_between_files_and_keeps_unwritten_fields(tmp_path, monkeypatch, started):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from myeasymp3toiphone import tags
    from myeasymp3toiphone.gui import pc_write
    from myeasymp3toiphone.gui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    folder = tmp_path / "Disco"
    for index in range(3):
        _tagged(folder / f"{index}.mp3", title="Prima")
    window = MainWindow()
    cancel = threading.Event()
    if not started:
        cancel.set()
    calls = []
    messages = []
    write = tags.write_tags_approved

    def attempt(path, values):
        calls.append(path)
        if len(calls) == started:
            cancel.set()
        if len(calls) == 2:
            raise tags.TagError("File bloccato")
        write(path, values)

    def run(title, work, finished):
        finished(work(lambda *_: None, cancel))
        return True

    try:
        window.tracks = scan_folder(folder)
        paths = [track.path for track in window.tracks]
        for track in window.tracks:
            window.overlay.set_tags(track, TrackTags(title="Dopo"))
        monkeypatch.setattr(window.runner, "run", run)
        monkeypatch.setattr(tags, "write_tags_approved", attempt)
        monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: messages.append(text))
        pc_write.write_pc_tags(window, window, pc_write.pending_plan(window.tracks), "Prova")
        assert calls == paths[:started]
        assert [read_tags(path)[0].title for path in paths] == ["Dopo" if started else "Prima", "Prima", "Prima"]
        assert [window.overlay.is_edited(path) for path in paths] == [not started, True, True]
        summary = messages[0] if messages else window.statusBar().currentMessage()
        assert f"modificati: {int(bool(started))}" in summary
        assert f"Non riusciti: {int(started == 2)}" in summary and f"Non iniziati: {3 - started}" in summary
    finally:
        window._exit_checked = True
        window.close()
        app.processEvents()


def test_pc_write_fields_and_buttons_fit_a_small_screen(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone import i18n
    from myeasymp3toiphone.gui.pc_write import PcWriteDialog
    from myeasymp3toiphone.library import Track
    from myeasymp3toiphone.tags import TAG_FIELDS
    app = QApplication.instance() or QApplication([])
    track = Track(tmp_path / "Brano.mp3", TrackTags())
    fields = [name for name, _label in TAG_FIELDS]
    language = i18n.language()
    try:
        for code in ("it", "en"):
            i18n.set_language(code)
            dialog = PcWriteDialog(None, [(track, TrackTags(title="Titolo"), fields)])
            dialog.show()
            for scale in (1, 1.5):
                width, height = int(1366 / scale) - 40, int(768 / scale) - 40
                dialog.resize(width, height)
                app.processEvents()
                assert dialog.width() <= width and dialog.height() <= height
                for box in dialog._boxes.values():
                    assert box.isVisible() and dialog.rect().contains(box.geometry())
                    assert box.geometry().bottom() < dialog._tree.geometry().top()
                assert dialog.rect().contains(dialog._buttons.geometry())
                assert all(button.isVisible() for button in dialog._buttons.buttons())
            dialog.close()
    finally:
        i18n.set_language(language)
        app.processEvents()


def test_fix_only_in_suspense_or_also_in_the_pc_files(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.check_flow import SIDE_PC, group_by_album
    from myeasymp3toiphone.gui import check_results, pc_write
    from myeasymp3toiphone.gui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    folder = tmp_path / "Raccolta"
    one, two = folder / "01.mp3", folder / "02.mp3"
    _tagged(one, title="Uno", artist="Anna Finta", album="Raccolta", year="2001")
    _tagged(two, title="Due", artist="Bruno Finto", album="Raccolta", year="2001")
    window = MainWindow()

    def wait_idle():
        deadline = time.monotonic() + 10
        while window.runner.is_busy and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()

    def view_for(changes):
        issue = scan.Issue(scan.KIND_SPLIT, scan.SEVERITY_HIGH, "Raccolta divisa", "d", [one, two],
                           scan.Fix(scan.FIX_TAGS, "Artista album \"Artisti vari\"", changes=changes), rule_id="R11.1")
        report = scan.ScanReport(target="prova", issues=[issue], tracks_scanned=2, albums_scanned=2)
        launcher = window.scan_launcher
        launcher.applied = set()                 # ogni vista come dopo un controllo nuovo
        entries = group_by_album(report.issues, launcher._resolver(SIDE_PC, window.tracks, []))
        result = check_results.CheckResultsView(launcher, report, entries, None, {}, SIDE_PC)
        return result

    def files_too(on):
        def answer(dialog):
            dialog.pc_files.setChecked(on)
            return True
        return answer

    try:
        window.tracks = scan_folder(folder)
        window._rebuild_views()
        changes = [(one, {"album_artist": "Artisti vari", "year": "1999"}), (two, {"album_artist": "Artisti vari"})]

        # nei file no: in sospeso, i file non cambiano
        monkeypatch.setattr(check_results.ApplyDestinationsDialog, "exec", files_too(False))
        view = view_for(changes)
        view.apply_button.click()
        wait_idle()
        assert read_tags(one)[0].album_artist == "" and window.overlay.is_edited(one)
        view.close()

        # anche nei file: l'elenco, con l'anno spento; si scrive solo l'artista dell'album
        changes = [(one, {"album_artist": "Vari Artisti", "year": "1998"}), (two, {"album_artist": "Vari Artisti"})]
        shown = []

        def approve(pc_dialog):
            shown.append(pc_dialog)
            pc_dialog._boxes["year"].setChecked(False)
            return True

        monkeypatch.setattr(check_results.ApplyDestinationsDialog, "exec", files_too(True))
        monkeypatch.setattr(pc_write.PcWriteDialog, "exec", approve)
        view = view_for(changes)
        view.apply_button.click()
        wait_idle()
        assert len(shown) == 1 and set(shown[0]._boxes) == {"album_artist", "year"}
        assert [read_tags(path)[0].album_artist for path in (one, two)] == ["Vari Artisti", "Vari Artisti"]
        assert read_tags(one)[0].year == "2001"                     # campo spento: il file non cambia
        assert window.overlay.is_edited(one) and not window.overlay.is_edited(two)   # l'anno resta per l'iPhone
        view.close()

        # Annulla nell'elenco: niente cambia nei file
        monkeypatch.setattr(pc_write.PcWriteDialog, "exec", lambda pc_dialog: False)
        view = view_for([(two, {"genre": "Pop"})])
        view.apply_button.click()
        wait_idle()
        assert read_tags(two)[0].genre == "" and window.overlay.is_edited(two)
        view.close()
    finally:
        window._exit_checked = True
        window.close()
        app.processEvents()


def test_pending_plan_skips_read_only_files_and_repeats(tmp_path):
    from myeasymp3toiphone.gui.pc_write import pending_plan
    from myeasymp3toiphone.library import Track
    from pathlib import Path
    track = Track(path=Path("C:/m/Disco/01.mp3"), tags=TrackTags(title="Uno", year="1999"))
    track.original_tags = TrackTags(title="Uno", year="2001")
    wma = Track(path=Path("C:/m/Disco/02.wma"), tags=TrackTags(title="Due", year="1999"))
    wma.original_tags = TrackTags(title="Due", year="2001")
    same = Track(path=Path("C:/m/Disco/03.mp3"), tags=TrackTags(title="Tre"))
    same.original_tags = TrackTags(title="Tre")
    plan = pending_plan([track, wma, same, track])
    assert [(item.path.name, fields) for item, _tags, fields in plan] == [("01.mp3", ["year"])]


def test_old_id3v1_and_ape_tags_leave_the_pc_files_only_after_the_approved_list(tmp_path, monkeypatch):
    """R2 e R3 come correzioni: i vecchi tag (ID3v1 diverso, APE) si tolgono dai file del PC solo dopo l'elenco
    approvato (c'è → tolto); i valori che c'erano solo lì (qui l'album, solo nell'APE) passano prima nell'ID3v2."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from mutagen.apev2 import APEv2
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.check_flow import SIDE_PC, group_by_album, plan_apply
    from myeasymp3toiphone.gui import check_results, pc_write
    from myeasymp3toiphone.gui.main_window import MainWindow
    from myeasymp3toiphone.tags import OLD_APE, OLD_ID3V1, tag_kinds
    app = QApplication.instance() or QApplication([])
    folder = tmp_path / "Disco"
    path = folder / "01.mp3"
    _tagged(path, title="Titolo nuovo", artist="Anna Finta")
    ape = APEv2()
    ape["Album"] = "Album solo APE"
    ape.save(str(path))
    with path.open("ab") as handle:                                # un ID3v1 con il titolo vecchio, in fondo
        handle.write(b"TAG" + b"Titolo vecchio".ljust(30, b"\x00") + b"Anna Finta".ljust(30, b"\x00")
                     + b"".ljust(30, b"\x00") + b"1999" + b"\x00" * 30 + b"\x00")
    window = MainWindow()
    shown = []

    def approve(pc_dialog):
        shown.append(pc_dialog)
        return True

    try:
        window.tracks = scan_folder(folder)
        window._rebuild_views()
        assert window.tracks[0].tags.album == "Album solo APE"
        issues = scan.detect_file_problems(window.tracks)
        assert sorted(issue.rule_id for issue in issues) == ["R2", "R3"]
        report = scan.ScanReport(target="prova", issues=issues, tracks_scanned=1, albums_scanned=1)
        launcher = window.scan_launcher
        launcher.applied = set()
        entries = group_by_album(report.issues, launcher._resolver(SIDE_PC, window.tracks, []))
        rows = []
        for entry in entries:
            for problem in entry.problems:
                rows += problem.rows
        assert sorted((row.name, row.old, row.new) for row in rows) == [(OLD_APE, "c'è", "tolto"),
                                                                       (OLD_ID3V1, "c'è", "tolto")]
        plan = plan_apply(rows)
        assert plan.pc == [] and plan.linked == []                  # nessun campo: solo i vecchi tag
        assert [sorted(names) for _track, names in plan.old_tags] == [sorted([OLD_ID3V1, OLD_APE])]

        # Annulla nell'elenco: il file non cambia
        before = path.read_bytes()
        monkeypatch.setattr(check_results.ApplyDestinationsDialog, "exec", lambda dialog: True)
        monkeypatch.setattr(pc_write.PcWriteDialog, "exec", lambda pc_dialog: False)
        view = check_results.CheckResultsView(launcher, report, entries, None, {}, SIDE_PC)
        view.apply_button.click()
        _wait_idle(window, app)
        assert path.read_bytes() == before
        assert len(view.chosen_rows()) == 2                         # non tolti: restano da applicare, senza ✔
        view.close()

        # L'approvazione non basta. Un errore lascia entrambe le righe; una rimozione parziale solo quella da riprovare.
        from myeasymp3toiphone import tags
        jobs = []
        remove = tags.remove_old_tags_approved

        def defer(title, work, finished):
            jobs.append((work, finished))
            return True

        def fail(path, values, names):
            raise tags.TagError("File bloccato")

        def only_id3(path, values, names):
            remove(path, values, [OLD_ID3V1])

        with monkeypatch.context() as patch:
            patch.setattr(window.runner, "run", defer)
            patch.setattr(pc_write.PcWriteDialog, "exec", lambda dialog: True)
            view = check_results.CheckResultsView(launcher, report, entries, None, {}, SIDE_PC)
            for attempt in (fail, only_id3):
                patch.setattr(tags, "remove_old_tags_approved", attempt)
                view.apply_button.click()
                assert len(view.chosen_rows()) == 2 and not launcher.applied
                work, finished = jobs.pop()
                finished(work(lambda *_: None, threading.Event()))
                assert view.apply_button.isEnabled()
            assert [row.name for row in view.chosen_rows()] == [OLD_APE]
            assert "APEv2" in tag_kinds(path) and "ID3v1" not in tag_kinds(path)
            view.close()

        # approvato: l'elenco li mostra (c'è → tolto), poi restano solo l'ID3v2 e i valori
        monkeypatch.setattr(pc_write.PcWriteDialog, "exec", approve)
        view = check_results.CheckResultsView(launcher, report, entries, None, {}, SIDE_PC)
        assert [row.name for row in view.chosen_rows()] == [OLD_APE]
        view.apply_button.click()
        _wait_idle(window, app)
        assert len(shown) == 1 and set(shown[0]._boxes) == {OLD_APE}
        tree = shown[0]._tree
        assert sorted(tree.topLevelItem(index).text(2) + " → " + tree.topLevelItem(index).text(3)
                      for index in range(tree.topLevelItemCount())) == ["c'è → tolto"]
        kinds = tag_kinds(path)
        assert "APEv2" not in kinds and "ID3v1" not in kinds and kinds[0].startswith("ID3v2")
        tags = read_tags(path)[0]
        assert (tags.title, tags.artist, tags.album) == ("Titolo nuovo", "Anna Finta", "Album solo APE")
        assert [issue.rule_id for issue in scan.detect_file_problems(scan_folder(folder))] == []
        assert view.chosen_rows() == []                              # tolti davvero: ora sono applicati
        view.close()
    finally:
        window._exit_checked = True
        window.close()
        app.processEvents()


def _wait_idle(window, app):
    deadline = time.monotonic() + 10
    while window.runner.is_busy and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
