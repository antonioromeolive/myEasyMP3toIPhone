# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Playlist per artista e per compilation: il piano, le operazioni, la lettura dal database, la finestra. Nessun
iPhone. Nomi e cartelle inventati."""

import sqlite3
from datetime import datetime

import pytest

from myeasymp3toiphone import phone_sync as ps
from myeasymp3toiphone import playlists
from myeasymp3toiphone.phone_library import PhonePlaylist, PhoneTrack, container_ids, read_playlists
from myeasymp3toiphone.tags import TrackTags

_next = [1000]


def _track(title, artist, album, number=1, album_artist="", year="", disc=None, compilation=False, sync=True):
    _next[0] += 1
    tags = TrackTags(title=title, artist=artist, album=album, album_artist=album_artist, track_number=number,
                     year=year, disc_number=disc, compilation=compilation)
    result = PhoneTrack(pid=_next[0], remote_path=f"/iTunes_Control/Music/F01/{_next[0]}.mp3", size=1, length=200.0,
                        tags=tags, sync_id=_next[0] if sync else 0)
    return result


def _album(artist, album, count, year="", album_artist=None, disc=None):
    result = []
    for number in range(1, count + 1):
        result.append(_track(f"{album} {number}", artist, album, number,
                             artist if album_artist is None else album_artist, year, disc))
    return result


def _by_name(plan):
    result = {}
    for playlist in plan.create:
        result[playlist.name] = playlist
    return result


def test_artist_playlists_need_two_albums_and_five_tracks():
    tracks = (_album("Rosa Neri", "Secondo", 4, "1975") + _album("Rosa Neri", "Primo", 4, "1971")
              + _album("Bruno Blu", "Unico", 12, "1980")                         # un album solo
              + _album("Gino Verdi", "A", 2) + _album("Gino Verdi", "B", 2)       # due album, 4 brani
              + [_track("Ospite", "Altro Artista", "Secondo", 9, "Rosa Neri")])   # conta l'artista dell'album
    tracks += _album("Rosa Neri", "Terzo", 3, "1979") + [_track("Comprata", "Rosa Neri", "Store", sync=False)]
    plan = playlists.plan(tracks, [], {})
    created = _by_name(plan)
    assert list(created) == ["♪ Rosa Neri"]
    rosa = created["♪ Rosa Neri"]
    assert rosa.kind == playlists.KIND_ARTIST and rosa.albums == ["Primo", "Secondo", "Terzo"]    # per anno
    assert len(rosa.tracks) == 12 and rosa.tracks[0].tags.title == "Primo 1"
    assert [t.tags.title for t in rosa.tracks[4:9]] == ["Secondo 1", "Secondo 2", "Secondo 3", "Secondo 4", "Ospite"]
    assert plan.left_out == 1 and all(member != 0 for member in rosa.members)


def test_discs_of_one_album_count_as_one_album():
    tracks = _album("Anna", "Doppio (CD 1)", 6, disc=1) + _album("Anna", "Doppio (CD 2)", 6, disc=2)
    assert playlists.plan(tracks, [], {}).create == []
    tracks += _album("Anna", "Altro", 3)
    assert [p.name for p in playlists.plan(tracks, [], {}).create] == ["♪ Anna"]


def test_compilations_by_various_artists_series_and_many_artists():
    tracks = []
    for volume in (2, 1, 10):
        for number in range(1, 4):
            tracks.append(_track(f"Hit {volume}.{number}", f"Cantante {number}", f"Raccolta Ottanta Vol. {volume}", number,
                                 "AA.VV."))
    big = []
    for number in range(1, 22):                       # nessun "AA.VV.": tanti artisti diversi
        big.append(_track(f"Canzone {number}", f"Artista {number % 7}", "Estate Grande", number))
    small = [_track("Sola", "X", "Piccola", 1, "Artisti vari"), _track("Altra", "Y", "Piccola", 2, "Artisti vari")]
    plan = playlists.plan(tracks + big + small, [], {})
    created = _by_name(plan)
    assert set(created) == {"♪ Raccolta Ottanta", "♪ Estate Grande"}       # "Piccola": un album, pochi brani
    series = created["♪ Raccolta Ottanta"]
    assert series.kind == playlists.KIND_COMPILATION
    assert series.albums == ["Raccolta Ottanta Vol. 1", "Raccolta Ottanta Vol. 2", "Raccolta Ottanta Vol. 10"]
    assert [t.tags.title for t in series.tracks[:4]] == ["Hit 1.1", "Hit 1.2", "Hit 1.3", "Hit 2.1"]
    assert "♪ Artista 1" not in created               # i brani di una compilation non fanno playlist per artista


def test_compilations_grouped_by_root_folder():
    tracks = []
    sources = {}
    names = ["Raccolta Mare (primo)", "Mare d'estate 2", "Le canzoni del mare 3"]
    for index, album in enumerate(names):
        for number in range(1, 4):
            item = _track(f"T{index}{number}", f"A{number}", album, number, "AA.VV.")
            tracks.append(item)
            sources[item.sync_id] = f"F:\\Musica\\Mare\\{album}\\CD1\\{number:02d}.mp3"
    other = _track("Z", "B", "Festival 1992", 1, "AA.VV.")
    tracks.append(other)
    sources[other.sync_id] = "F:\\Musica\\Mare\\Festival 1992\\01.mp3"     # nella radice, ma non è "Mare"
    plan = playlists.plan(tracks, [], {})
    assert plan.create == []                                               # senza cartelle: tre album diversi
    plan = playlists.plan(tracks, [], sources)
    created = _by_name(plan)
    assert list(created) == ["♪ Mare"]                                   # il nome della cartella radice
    assert created["♪ Mare"].albums == ["Le canzoni del mare 3", "Mare d'estate 2", "Raccolta Mare (primo)"]


def test_delete_every_computer_playlist_keep_phone_ones():
    phone_made = PhonePlaylist(pid=5, sync_id=0, name="Corsa", count=3)
    copytrans = PhonePlaylist(pid=6, sync_id=66, name="Album X", count=10)
    plan = playlists.plan([], [phone_made, copytrans], {})
    assert plan.delete == [copytrans] and plan.kept == [phone_made]


def test_series_helpers():
    assert playlists.series_key("Raccolta Ottanta - Vol. 3 (CD 2)") == playlists.series_key("Raccolta Ottanta Volume 1")
    assert playlists.series_name("Raccolta Ottanta Vol. 3") == "Raccolta Ottanta"
    assert playlists.series_name("Festival 1992") == "Festival 1992"
    assert playlists.is_various("AA.VV.") and playlists.is_various("Various Artists") and not playlists.is_various("Ava")


def test_playlist_operations():
    when = datetime(2026, 11, 23, 8, 0, 0)
    operation = ps.insert_playlist(2 ** 63 + 5, "♪ Rosa Neri", [11, 2 ** 64 - 1], when)
    assert operation["operation"] == "insert_playlist" and operation["pid"] < 0
    assert operation["container"] == {"name": "♪ Rosa Neri", "date_created": when, "date_modified": when}
    assert operation["item_to_container"] == [11, -1]
    assert operation["container_ui"]["play_order"] == 1 and operation["container_ui"]["shuffle_items"] is False
    assert ps.delete_playlist(66) == {"operation": "delete_playlist", "pid": 66}
    with pytest.raises(ps.PhoneSyncError):
        ps.delete_playlist(0)                      # fatta sul telefono
    with pytest.raises(ps.PhoneSyncError):
        ps.insert_playlist(7, "Vuota", [], when)
    with pytest.raises(ps.PhoneSyncError):
        ps.insert_playlist(7, "Con un brano del telefono", [0], when)
    assert ps.operation_file(1, when, [operation])     # entra in un file delle operazioni


def test_read_playlists_and_ids(tmp_path):
    path = tmp_path / "MediaLibrary.sqlitedb"
    connection = sqlite3.connect(str(path))
    connection.executescript("""
CREATE TABLE container (container_pid INTEGER PRIMARY KEY, sync_id INTEGER, distinguished_kind INTEGER,
                        is_hidden INTEGER, smart_criteria BLOB, smart_is_folder INTEGER, name TEXT);
CREATE TABLE container_item (container_item_pid INTEGER PRIMARY KEY, container_pid INTEGER, item_pid INTEGER);
CREATE TABLE db_info (db_pid INTEGER, primary_container_pid INTEGER);
INSERT INTO db_info VALUES (9, 1);
INSERT INTO container VALUES (1, 1, 0, 0, NULL, 0, 'Libreria'), (2, 0, 0, 0, NULL, 0, 'Corsa'),
                             (3, -5, 0, 0, NULL, 0, 'Album X'), (4, 44, 0, 0, x'00', 0, 'Smart'),
                             (7, 77, 200, 0, NULL, 0, 'Preferiti');
INSERT INTO container_item VALUES (1, 2, 101), (2, 2, 102), (3, 3, 101);
""")
    connection.commit()
    connection.close()
    found = read_playlists(path)
    assert [(p.name, p.sync_id, p.count, p.from_computer) for p in found] == \
        [("Album X", 2 ** 64 - 5, 1, True), ("Corsa", 0, 2, False)]
    assert {1, 2, 3, 2 ** 64 - 5, 44, 77} <= container_ids(path)


def test_playlist_dialog():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.gui.playlist_dialog import TEST_NAME, PlaylistDialog
    app = QApplication.instance() or QApplication([])
    tracks = _album("Rosa Neri", "Primo", 4, "1971") + _album("Rosa Neri", "Secondo", 4, "1975")
    tracks += _album("Gino Verdi", "A", 3) + _album("Gino Verdi", "B", 3)
    plan = playlists.plan(tracks, [PhonePlaylist(1, 0, "Corsa", 2), PhonePlaylist(2, 9, "Album X", 3)], {})
    dialog = PlaylistDialog(None, plan)
    assert len(dialog.chosen()) == 2 and dialog.test_playlist().name == TEST_NAME
    first_row = dialog._created[0][0]
    first_row.setCheckState(0, Qt.Unchecked)
    assert [p.name for p in dialog.chosen()] == ["♪ Rosa Neri"] and dialog.test_playlist().tracks[0].sync_id
    dialog._created[1][0].setCheckState(0, Qt.Unchecked)
    assert not dialog.test_button.isEnabled() and dialog.apply_button.isEnabled()     # restano da cancellare
    app.processEvents()


# --------------------------------------------------------------------------- playlist vuote (Controlli, I5)

def _playlists():
    result = [PhonePlaylist(pid=1, sync_id=11, name="♪ Rosa Neri", count=0),          # nostra, vuota
              PhonePlaylist(pid=2, sync_id=22, name="Album X", count=0),              # CopyTrans, vuota
              PhonePlaylist(pid=3, sync_id=0, name="Corsa", count=0),                 # del telefono: non si tocca
              PhonePlaylist(pid=4, sync_id=44, name="♪ Bruno Blu", count=7)]          # con dei brani
    return result


def test_empty_playlists_are_an_automatic_fix():
    """I5 nei risultati: una riga con la casella per playlist (vuota → eliminata), che Applica le correzioni scelte
    mette nel piano; "Altri problemi" sta con la sua gravità, prima degli album con sole informazioni."""
    from myeasymp3toiphone import check_flow, scan
    from myeasymp3toiphone.library import Track
    from pathlib import Path
    track = Track(path=Path("C:/Musica/A/01.mp3"), tags=TrackTags(title="Uno", album="Primo", album_artist="Rosa"))
    target = check_flow.Target(track, pc=track)
    information = scan.Issue(scan.KIND_FEW_TRACKS, scan.SEVERITY_INFO, "Primo: 1 brano", "d", [track.path],
                             rule_id="R9.1")
    issues = [information] + scan.detect_empty_playlists(_playlists())
    entries = check_flow.group_by_album(issues, lambda path: target if str(path) == str(track.path) else None)
    assert [entry.title for entry in entries] == ["Altri problemi", "Rosa — Primo"]
    rows = entries[0].rows()
    assert [(row.target.name, row.name, row.old, row.new) for row in rows] == [
        ("♪ Rosa Neri", "playlist", "vuota", "eliminata"), ("Album X", "playlist", "vuota", "eliminata")]
    assert all(row.target.side == check_flow.SIDE_PHONE for row in rows)
    plan = check_flow.plan_apply(rows)
    assert [playlist.sync_id for playlist in plan.playlists] == [11, 22]
    assert plan.pc == [] and plan.phone == [] and plan.blocked == []


def test_empty_playlists_go_pending_with_apply_the_chosen_fixes(monkeypatch):
    """Nella vista dei risultati: "automatica (2)", le righe spuntate; Applica le correzioni scelte le mette in
    attesa; la riga tolta dalla casella resta sull'iPhone."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone import check_flow, scan
    from myeasymp3toiphone.gui import check_results
    from myeasymp3toiphone.gui.check_results import COL_FIX, COL_NAME, COL_NEW, CheckResultsView
    from myeasymp3toiphone.gui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    issues = scan.detect_empty_playlists(_playlists())
    entries = check_flow.group_by_album(issues, lambda path: None)
    window = MainWindow()
    try:
        report = scan.ScanReport(target="prova", issues=issues, tracks_scanned=1, albums_scanned=1)
        view = CheckResultsView(window.scan_launcher, report, entries, None, {}, check_flow.SIDE_PHONE)
        problem = view.tree.topLevelItem(0).child(0)
        assert problem.text(COL_FIX) == "automatica (2)"
        assert [item.checkState(COL_NAME) for item in view._row_items] == [Qt.Checked, Qt.Checked]
        assert view._row_items[0].text(COL_NEW) == "eliminata"
        view._row_items[1].setCheckState(COL_NAME, Qt.Unchecked)            # "Album X" resta
        monkeypatch.setattr(check_results.ApplyDestinationsDialog, "exec", lambda dialog: True)
        view.apply_button.click()
        app.processEvents()
        assert [job.phone.sync_id for job in window.pending_jobs()] == [11]
        assert view._row_items[0].isHidden()
        view.close()
    finally:
        window._exit_checked = True
        window.close()


def test_empty_playlists_are_a_problem_of_the_iphone_checks():
    from myeasymp3toiphone import scan
    from myeasymp3toiphone.accepted import TYPE_LABELS
    found = scan.detect_empty_playlists(_playlists())
    assert len(found) == 1
    issue = found[0]
    assert issue.rule_id == "I5" and issue.title == "2 playlist vuote sull'iPhone"
    assert issue.files == ["Album X", "♪ Rosa Neri"]
    assert issue.fix.action == scan.FIX_EMPTY_PLAYLISTS and [p.sync_id for p in issue.fix.files] == [11, 22]
    assert scan.tag_changes_of(issue.fix) == []                     # nessuna riga "ora → diventa"
    assert "I5" in TYPE_LABELS and "Applica" in scan.advice(issue)
    assert scan.detect_empty_playlists(None) == [] and scan.detect_empty_playlists(_playlists()[2:]) == []
    phone = [_track("Uno", "Rosa Neri", "Primo")]
    report = scan.scan_tracks([phone[0].as_track()], "iPhone", check_files=False, phone_tracks=phone,
                              keep_phone_fixes=True, phone_playlists=_playlists())
    assert [issue.rule_id for issue in report.issues if issue.rule_id == "I5"] == ["I5"]
    report = scan.scan_tracks([phone[0].as_track()], "iPhone", check_files=False, phone_tracks=phone,
                              keep_phone_fixes=True, phone_playlists=_playlists(),
                              checks=frozenset({scan.CHECK_DUPLICATES}))
    assert not [issue for issue in report.issues if issue.rule_id == "I5"]   # casella "File" spenta


def test_listing_keeps_the_playlists(tmp_path):
    from myeasymp3toiphone import phone_library
    phone_library.save_listing(tmp_path, "iPhone di prova", [_track("Uno", "Rosa Neri", "Primo")], _playlists())
    listing = phone_library.load_listing(tmp_path)
    assert [(p.name, p.sync_id, p.count) for p in listing["playlists"]] == \
        [("♪ Rosa Neri", 11, 0), ("Album X", 22, 0), ("Corsa", 0, 0), ("♪ Bruno Blu", 44, 7)]
    assert [p.sync_id for p in phone_library.empty_computer_playlists(listing["playlists"])] == [11, 22]
    phone_library.save_listing(tmp_path, "iPhone di prova", [])
    assert phone_library.load_listing(tmp_path)["playlists"] is None             # non lette: non si sa


def test_empty_playlists_wait_for_apply(tmp_path):
    from myeasymp3toiphone.pending import PLAYLIST_DELETE, Pending
    pending = Pending(tmp_path)
    ours, copytrans, _phone_made, full = _playlists()
    pending.set_playlist(ours, PLAYLIST_DELETE)
    pending.set_playlist(copytrans, PLAYLIST_DELETE)
    pending.save()
    again = Pending(tmp_path)
    assert again.total() == 2 and again.counts()[PLAYLIST_DELETE] == 2 and again.playlist_action(11) == PLAYLIST_DELETE
    assert again.reconcile_playlists(None) == 0                                  # non lette: restano
    copytrans.count = 3                                                          # ha di nuovo dei brani
    assert again.reconcile_playlists([ours, copytrans, full]) == 1 and again.playlist_action(22) == ""
    assert again.reconcile_playlists([full]) == 1 and again.total() == 0         # cancellata: fatta
    assert again.drop_missing_files() == 0


def _database(tmp_path):
    path = tmp_path / "MediaLibrary.sqlitedb"
    connection = sqlite3.connect(str(path))
    connection.executescript("""
CREATE TABLE container (container_pid INTEGER PRIMARY KEY, sync_id INTEGER, distinguished_kind INTEGER,
                        is_hidden INTEGER, smart_criteria BLOB, smart_is_folder INTEGER, name TEXT);
CREATE TABLE container_item (container_item_pid INTEGER PRIMARY KEY, container_pid INTEGER, item_pid INTEGER);
CREATE TABLE db_info (db_pid INTEGER, primary_container_pid INTEGER);
INSERT INTO db_info VALUES (9, 100);
INSERT INTO container VALUES (1, 11, 0, 0, NULL, 0, '♪ Rosa Neri'), (2, 22, 0, 0, NULL, 0, 'Album X');
INSERT INTO container_item VALUES (1, 2, 101);
""")
    connection.commit()
    connection.close()
    return tmp_path


def test_only_playlists_still_empty_are_deleted(tmp_path):
    from myeasymp3toiphone import phone_actions
    folder = _database(tmp_path)
    ours, copytrans, _phone_made, _full = _playlists()
    report = phone_actions.PlaylistReport()
    operations, names = phone_actions._playlist_operations([(False, ours), (False, copytrans)], None, folder, report,
                                                           only_empty=True)
    assert operations == [ps.delete_playlist(11)] and names == [(False, "♪ Rosa Neri", 11)]
    assert report.skipped == [("Album X", "non è più vuota: non si cancella")]   # sul telefono ha un brano
    operations, _names = phone_actions._playlist_operations([(False, copytrans)], None, folder,
                                                            phone_actions.PlaylistReport())
    assert operations == [ps.delete_playlist(22)]                               # Playlist per artista: anche piene


def test_delete_empty_playlists_tells_which_queue_entries_are_done(monkeypatch):
    from myeasymp3toiphone import phone_actions
    seen = {}

    async def fake_batches(steps, progress, cancel, report, only_empty=False):
        seen["steps"] = steps
        seen["only_empty"] = only_empty
        report.deleted.append("♪ Rosa Neri")
        report.deleted_ids.append(11)
        report.skipped.append(("Album X", "non è più vuota: non si cancella"))

    monkeypatch.setattr(phone_actions, "_playlist_batches", fake_batches)
    ours, copytrans, phone_made, _full = _playlists()
    report = phone_actions.delete_empty_playlists([("playlist:11", ours), ("playlist:22", copytrans),
                                                   ("playlist:0", phone_made)])
    assert seen["only_empty"] and [playlist.sync_id for _create, playlist in seen["steps"]] == [11, 22]
    assert report.done_keys == ["playlist:11"]
    assert ("Corsa", "fatta sul telefono: il computer non la può cancellare") in report.skipped
    assert ("Album X", "non è più vuota: non si cancella") in report.skipped


def test_empty_playlists_through_the_window():
    """Dai Controlli alla coda: le playlist vuote vanno in attesa, diventano azioni pronte per Applica (con la loro
    riga nella finestra di Applica) e, quando una lettura dell'iPhone non le mostra più, escono dalla coda."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.gui.apply_dialog import describe, summary
    from myeasymp3toiphone.gui.main_window import MainWindow
    from myeasymp3toiphone.pending import PLAYLIST_DELETE
    from myeasymp3toiphone.phone_library import load_listing
    from myeasymp3toiphone.config import config_dir
    QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        phone = [_track("Uno", "Rosa Neri", "Primo")]
        window.set_phone_tracks(phone, "iPhone di prova", _playlists())
        assert len(load_listing(config_dir())["playlists"]) == 4
        window.queue_empty_playlists(_playlists())                              # solo le due vuote di un computer
        jobs = window.pending_jobs()
        assert sorted(job.phone.sync_id for job in jobs) == [11, 22]
        assert {job.action for job in jobs} == {PLAYLIST_DELETE}
        assert summary(jobs) == "2 playlist vuote da eliminare dall'iPhone"
        assert describe(jobs[0])[1] == "playlist vuota, messa da un computer"
        window.set_phone_tracks(phone, "iPhone di prova")                       # senza playlist: restano
        assert window.pending.total() == 2
        window.set_phone_tracks(phone, "iPhone di prova", [_playlists()[3]])    # cancellate: escono dalla coda
        assert window.pending.total() == 0
    finally:
        window._exit_checked = True
        window.close()


def _tool_actions(panel) -> dict:
    panel._fill_tools()
    result = {}
    for action in panel._tools.actions():
        if "playlist vuot" in action.text():
            result[action.text()] = action
    return result


def test_empty_playlists_from_the_tools_menu():
    """Scheda iPhone, menu Strumenti: Elimina dall'iPhone le playlist vuote, senza passare dai Controlli; quelle già
    in attesa non si contano di nuovo."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.gui.main_window import MainWindow
    QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        panel = window.iphone_panel
        window.phone_playlists = None
        actions = _tool_actions(panel)
        assert list(actions) == ["Elimina dall'iPhone le playlist vuote: leggi prima l'iPhone"]
        window.set_phone_tracks([_track("Uno", "Rosa Neri", "Primo")], "iPhone di prova", _playlists())
        actions = _tool_actions(panel)
        action = actions["Elimina dall'iPhone le 2 playlist vuote (in attesa)"]
        assert action.isEnabled()
        action.trigger()
        assert sorted(job.phone.sync_id for job in window.pending_jobs()) == [11, 22]
        assert list(_tool_actions(panel)) == ["Elimina dall'iPhone le playlist vuote: nessuna"]
    finally:
        window._exit_checked = True
        window.close()


def test_rebuild_album_skips_tracks_not_from_a_computer(monkeypatch):
    from myeasymp3toiphone import phone_actions
    from myeasymp3toiphone.library import Track
    from pathlib import Path
    seen = {}

    def fake_align(pairs, overlay, progress, cancel, home, leftovers, extra):
        seen["pairs"] = [(a.tags.title, b.tags.title if b else None) for a, b in pairs]
        seen["extra"] = [t.tags.title for t in extra]
        report = phone_actions.ActionReport()
        report.sent_tracks = [track for _phone, track in pairs if track is not None] + list(extra)
        return report

    monkeypatch.setattr(phone_actions, "align_spelling", fake_align)
    phone = [_track("Uno", "Anna", "Disco"), _track("Comprata", "Anna", "Disco", 2, sync=False)]
    pc = [Track(path=Path("C:/musica/Anna/Disco/01.mp3"), tags=TrackTags(title="Uno", track_number=1)),
          Track(path=Path("C:/musica/Anna/Disco/02.mp3"), tags=TrackTags(title="Comprata", track_number=2))]
    report = phone_actions.rebuild_album("album_intero:x", phone, pc, None)
    assert seen == {"pairs": [("Uno", "Uno")], "extra": ["Comprata"]}
    assert report.done_keys == ["album_intero:x"]
    assert report.skipped and report.skipped[0][0].endswith("Comprata")
