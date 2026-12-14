# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from myeasymp3toiphone.gui.browser import KEY_ROLE, LibraryBrowser
from myeasymp3toiphone.library import Track, assign_groups, group_by_album
from myeasymp3toiphone.tags import TrackTags


def _tracks():
    rows = [("Queen", "Innuendo", "1991", 3), ("Queen", "A Night at the Opera", "1975", 2),
            ("ABBA", "Arrival", "1976", 4)]
    tracks = []
    for artist, album, year, count in rows:
        for number in range(1, count + 1):
            tags = TrackTags(title=f"{album} {number}", artist=artist, album=album, year=year, track_number=number)
            tracks.append(Track(path=__import__("pathlib").Path(f"C:/m/{artist}/{album}/{number}.mp3"), tags=tags))
    assign_groups(tracks)
    return tracks


def _texts(widget, column=0):
    result = []
    for index in range(widget.topLevelItemCount()):
        result.append(widget.topLevelItem(index).text(column))
    return result


def test_artist_then_album_filter_and_pinned_row():
    _app = QApplication.instance() or QApplication([])
    browser = LibraryBrowser()
    browser.set_data(group_by_album(_tracks()), {})
    assert _texts(browser.artists)[0].startswith("(Tutti gli artisti: 2)")
    assert _texts(browser.artists)[1:] == ["ABBA", "Queen"]
    assert browser.track_filter() is None
    # ordinamento decrescente per nome: "(Tutti …)" resta in cima
    browser.artists.sortByColumn(0, Qt.DescendingOrder)
    assert _texts(browser.artists)[0].startswith("(Tutti") and _texts(browser.artists)[1:] == ["Queen", "ABBA"]
    # ordinamento per numero di brani
    browser.artists.sortByColumn(2, Qt.DescendingOrder)
    assert _texts(browser.artists)[1:] == ["Queen", "ABBA"]
    # un artista: gli album si riducono ai suoi
    queen = [browser.artists.topLevelItem(i) for i in range(3) if browser.artists.topLevelItem(i).text(0) == "Queen"]
    queen[0].setSelected(True)
    assert browser.track_filter() == ({"Queen"}, set())
    assert sorted(_texts(browser.albums)[1:]) == ["A Night at the Opera", "Innuendo"]
    # un album
    for index in range(browser.albums.topLevelItemCount()):
        item = browser.albums.topLevelItem(index)
        if item.text(0) == "Innuendo":
            item.setSelected(True)
    assert browser.track_filter() == ({"Queen"}, {("Queen", "Innuendo")})
    # i dati ricaricati conservano la scelta
    browser.set_data(group_by_album(_tracks()), {})
    assert browser.track_filter() == ({"Queen"}, {("Queen", "Innuendo")})
    browser.clear_selection()
    assert browser.track_filter() is None
    assert browser.albums.topLevelItem(1).data(0, KEY_ROLE) is not None


def test_choosing_an_artist_resets_the_album_choice():
    _app = QApplication.instance() or QApplication([])
    browser = LibraryBrowser()
    browser.set_data(group_by_album(_tracks()), {})
    for index in range(browser.albums.topLevelItemCount()):
        if browser.albums.topLevelItem(index).text(0) == "Arrival":
            browser.albums.topLevelItem(index).setSelected(True)
    assert browser.track_filter() == (set(), {("ABBA", "Arrival")})
    browser.artists.topLevelItem(0).setSelected(True)   # "(Tutti gli artisti)"
    assert browser.track_filter() is None


def test_format_filter_in_main_window(tmp_path, monkeypatch):
    from myeasymp3toiphone.gui import main_window as mw
    _app = QApplication.instance() or QApplication([])
    window = mw.MainWindow()
    tracks = _tracks()
    tracks[0].path = tracks[0].path.with_suffix(".flac")
    window.tracks = tracks
    window._rebuild_views()
    assert window._format.itemText(2) == "FLAC (1)" and window._format.itemText(1) == "MP3 (8)"
    window._format.setCurrentIndex(2)
    assert [t.path.suffix for t in window.format_tracks()] == [".flac"]
    assert window._model.rowCount() == 1


def test_tag_cache_cleaning_starts_even_with_a_drive_missing(tmp_path, monkeypatch):
    """La pulizia periodica all'avvio: anche con una cartella della musica che non c'è (le sue voci restano: lo
    controlla il test della cache), solo quando è ora."""
    from myeasymp3toiphone.gui import main_window as mw
    _app = QApplication.instance() or QApplication([])
    started = []

    class FakeJob:
        def __init__(self, fn):
            self.item = self.finished = type("S", (), {"connect": lambda self, slot: None})()
            started.append(fn)
            self.running = False

        def start(self):
            pass

    monkeypatch.setattr(mw, "BackgroundJob", FakeJob)
    window = mw.MainWindow()
    try:
        present = tmp_path / "m"
        present.mkdir()
        window.app_settings.set_music_dirs([present, tmp_path / "staccata"], present)
        window.app_settings.cache_clean_days = 0
        window._start_cache_cleaning()
        assert started == []                                 # 0 = mai
        window.app_settings.cache_clean_days = 30
        window._start_cache_cleaning()
        assert len(started) == 1                             # mai pulita: è ora, anche senza una cartella
    finally:
        window.close()


def test_show_tracks_chooses_their_albums(tmp_path):
    """Mostra i brani (Controlli): solo gli album dei brani, quei brani selezionati, anche con un filtro acceso."""
    from myeasymp3toiphone.gui import main_window as mw
    _app = QApplication.instance() or QApplication([])
    window = mw.MainWindow()
    try:
        window.tracks = _tracks()
        window._rebuild_views()
        window._search.setText("arrival")                               # una ricerca e un filtro rimasti accesi
        window._chips.setCurrentIndex(len(mw.PC_CHIPS) - 1)
        wanted = [track for track in window.tracks if track.tags.album == "Innuendo"][1]
        window.show_tracks({str(wanted.path)})
        assert window._search.text() == "" and window._chips.currentIndex() == 0
        assert window.browser.track_filter() == (set(), {wanted.album_key})
        assert window._model.rowCount() == 3                            # l'album, non tutta la musica
        assert window._selected_table_tracks() == [wanted]
        window.show_tracks({"C:/altrove/sparito.mp3"})                  # non c'è: lo dice
        assert "non sono nella scheda PC" in window.statusBar().currentMessage()
    finally:
        window.close()


def _wait(window, app, seconds=20):
    import time
    end = time.time() + seconds
    app.processEvents()
    time.sleep(0.1)
    while window.runner.is_busy and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()


def test_last_opened_folder_is_reopened(tmp_path):
    from conftest import write_mp3
    from myeasymp3toiphone.config import AppSettings
    from myeasymp3toiphone.gui import main_window as mw
    app = QApplication.instance() or QApplication([])
    music = tmp_path / "musica"
    write_mp3(music / "a.mp3")
    library = tmp_path / "libreria"
    library.mkdir()
    AppSettings(library_dir=str(library), last_opened=str(music)).save()
    window = mw.MainWindow()   # _startup parte da solo, con il primo giro di eventi
    _wait(window, app)
    assert window.root_folder == music and len(window.tracks) == 1
    # cartella non più disponibile: le cartelle della musica (qui la Libreria sola), con un avviso
    AppSettings(library_dir=str(library), last_opened=str(tmp_path / "sparita")).save()
    window = mw.MainWindow()
    _wait(window, app)
    assert window.root_folder == library and window.showing_music()
    assert AppSettings.load().last_opened == mw.MUSIC_MARK      # ora sono aperte le cartelle della musica


def test_reload_only_the_folders_of_the_chosen_tracks(tmp_path):
    """Rileggi selezionati: solo la cartella dei brani scelti; un file nuovo altrove resta fuori finché non si
    rilegge tutto; una cartella sparita toglie i suoi brani."""
    import shutil
    from conftest import write_mp3
    from myeasymp3toiphone.config import AppSettings
    from myeasymp3toiphone.gui import main_window as mw
    app = QApplication.instance() or QApplication([])
    music = tmp_path / "musica"
    write_mp3(music / "Gruppo Finto" / "Disco A" / "a.mp3")
    write_mp3(music / "Gruppo Finto" / "Disco B" / "b.mp3")
    library = tmp_path / "libreria"
    library.mkdir()
    AppSettings(library_dir=str(library), last_opened=str(music)).save()
    window = mw.MainWindow()
    _wait(window, app)
    assert sorted(t.path.name for t in window.tracks) == ["a.mp3", "b.mp3"]
    write_mp3(music / "Gruppo Finto" / "Disco A" / "a2.mp3")
    write_mp3(music / "Gruppo Finto" / "Disco B" / "b2.mp3")
    finished = []
    window.reload_paths([music / "Gruppo Finto" / "Disco A" / "a.mp3"], then=lambda: finished.append(True))
    _wait(window, app)
    assert finished == [True]
    assert sorted(t.path.name for t in window.tracks) == ["a.mp3", "a2.mp3", "b.mp3"]   # b2 non ancora
    assert window._model.rowCount() == 3
    shutil.rmtree(music / "Gruppo Finto" / "Disco A")
    window.reload_paths([music / "Gruppo Finto" / "Disco A" / "a.mp3"])
    _wait(window, app)
    assert sorted(t.path.name for t in window.tracks) == ["b.mp3"]
    window.reload_paths([tmp_path / "altrove" / "x.mp3"], then=lambda: finished.append(True))   # fuori: niente
    assert finished == [True, True] and not window.runner.is_busy


def test_music_folders_of_this_computer(tmp_path):
    """Più cartelle della musica per questo computer: si aprono insieme, la Libreria è una di loro, l'ordine vale tra
    copie uguali; le cartelle di un altro computer non si usano."""
    from conftest import write_mp3
    from myeasymp3toiphone.config import AppSettings, computer_name
    from myeasymp3toiphone.gui import main_window as mw
    app = QApplication.instance() or QApplication([])
    first = tmp_path / "Musica"
    second = tmp_path / "Archivio FLAC"
    write_mp3(first / "Gruppo" / "a.mp3")
    write_mp3(second / "Gruppo" / "b.mp3")
    write_mp3(second / "Gruppo" / "c.mp3")
    settings = AppSettings(last_opened=mw.MUSIC_MARK)
    settings.set_music_dirs([str(first), str(second)], str(second))
    settings.music_folders["ALTRO-PC"] = {"folders": ["Z:\\Altrove"], "library": "Z:\\Altrove"}
    settings.save()
    loaded = AppSettings.load()
    assert loaded.music_dirs() == [first, second] and loaded.library_path() == second
    assert loaded.library_dir == str(second)                    # una versione precedente trova la Libreria
    assert loaded.other_computers() == {"ALTRO-PC": ["Z:\\Altrove"]} and computer_name() in loaded.music_folders
    window = mw.MainWindow()
    _wait(window, app)
    assert window.root_folders == [first, second] and len(window.tracks) == 3 and window.showing_music()
    assert window.root_folder is None and window.is_open(second / "Gruppo" / "b.mp3")
    assert window.preferred_order()[-2:] == (str(first), str(second))
    assert window._folders_combo.currentIndex() == 0 and window._folders_combo.count() == 4   # tutte, 2, altra…
    assert "(Libreria)" in window._folders_combo.itemText(2)
    window.load_folder(first)                                   # una sola dall'elenco
    _wait(window, app)
    assert window.root_folder == first and not window.showing_music() and window._folders_combo.currentIndex() == 1
    window._exit_checked = True
    window.close()


def test_nested_music_folders_read_once(tmp_path, monkeypatch):
    """Una cartella della musica dentro un'altra (la Libreria dentro la cartella principale) si legge una volta sola;
    in Impostazioni la stessa cartella scritta con "/" non si aggiunge due volte."""
    from pathlib import Path
    from conftest import write_mp3
    from myeasymp3toiphone.config import AppSettings
    from myeasymp3toiphone.gui import main_window as mw
    from myeasymp3toiphone.gui.settings_dialog import SettingsDialog
    app = QApplication.instance() or QApplication([])
    main = tmp_path / "Musica"
    library = main / "Libreria"
    write_mp3(main / "Gruppo" / "a.mp3")
    write_mp3(library / "Gruppo" / "b.mp3")
    assert mw.outermost_folders([library, main, Path(str(main).upper())]) == [main]
    assert mw.outermost_folders([main, tmp_path / "Musica2"]) == [main, tmp_path / "Musica2"]
    scanned = []
    original = mw.scan_folder

    def counting(folder, *args):
        scanned.append(folder)
        result = original(folder, *args)
        return result

    monkeypatch.setattr(mw, "scan_folder", counting)
    settings = AppSettings(last_opened=mw.MUSIC_MARK)
    settings.set_music_dirs([str(main), str(library)], str(library))
    settings.save()
    window = mw.MainWindow()
    _wait(window, app)
    assert scanned == [main] and len(window.tracks) == 2 and window.showing_music()
    window._exit_checked = True
    window.close()
    dialog = SettingsDialog(AppSettings.load())
    count = dialog.f_list.count()
    assert not dialog.add_music_folder(str(main).replace("\\", "/"))
    assert dialog.add_music_folder(str(tmp_path / "Altro").replace("\\", "/"))
    assert dialog.f_list.count() == count + 1 and dialog.music_folders()[-1] == str(tmp_path / "Altro")
    dialog.reject()

    # Associa sorgenti: le cartelle che ci sono (una volta sola), quelle scollegate a parte, il campo vuoto non vale
    from myeasymp3toiphone.gui.iphone_panel import adopt_folders
    gone = tmp_path / "Disco scollegato"
    assert adopt_folders([main, library, gone]) == ([main], [str(gone)])
    assert adopt_folders([Path("")]) == ([], [])


def test_settings_folders_tab_remove_library_open_folder_and_excluded(tmp_path):
    """Impostazioni → Cartelle della musica: la Libreria si toglie se resta un'altra cartella (diventa Libreria la
    prima che resta), la cartella aperta con Apri cartella si aggiunge con un pulsante, le cartelle escluse sono
    hidden_folders."""
    from myeasymp3toiphone.config import AppSettings
    from myeasymp3toiphone.gui.settings_dialog import SettingsDialog
    QApplication.instance() or QApplication([])
    library = tmp_path / "Libreria"
    opened = tmp_path / "Musica"
    opened.mkdir()
    settings = AppSettings(library_dir=str(library), last_opened=str(opened),
                           hidden_folders=[str(opened / "Vecchie")])
    dialog = SettingsDialog(settings)
    assert dialog.music_folders() == [str(library)]
    dialog.f_list.setCurrentRow(0)
    assert not dialog.f_remove.isEnabled()                       # l'ultima cartella non si toglie
    assert dialog.open_folder() == str(opened) and not dialog.f_add_open.isHidden()
    dialog._add_open_folder()
    assert dialog.music_folders() == [str(library), str(opened)] and dialog.open_folder() == ""
    assert dialog.f_add_open.isHidden()
    dialog.f_list.setCurrentRow(0)
    assert dialog.f_remove.isEnabled()
    dialog._remove_folder()                                       # la Libreria: diventa Libreria quella che resta
    assert dialog.music_folders() == [str(opened)] and dialog._library == str(opened)
    assert dialog.excluded_folders() == [str(opened / "Vecchie")]
    assert dialog.add_excluded_folder(str(opened / "Suonerie").replace("\\", "/"))
    assert not dialog.add_excluded_folder(str(opened / "SUONERIE"))
    dialog.x_list.setCurrentRow(0)
    dialog._remove_excluded()
    dialog.accept()
    assert settings.hidden_folders == [str(opened / "Suonerie")]
    assert settings.music_dirs() == [opened] and settings.library_path() == opened


def test_hide_folder_in_pc_tab(tmp_path):
    """Nascondi la cartella: i suoi brani (e quelli delle sottocartelle) spariscono dalla scheda PC, si ricorda, si
    mostrano di nuovo. I file non cambiano."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from pathlib import Path
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.config import AppSettings
    from myeasymp3toiphone.gui.main_window import MainWindow
    from myeasymp3toiphone.library import Track, assign_groups
    from myeasymp3toiphone.tags import TrackTags
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        tracks = []
        for folder, title in (("A", "Uno"), ("A/CD2", "Due"), ("AB", "Tre"), ("B", "Quattro")):
            tracks.append(Track(path=Path(f"C:/musica/{folder}/{title}.mp3"),
                                tags=TrackTags(title=title, artist="X", album="Y")))
        assign_groups(tracks)
        window._all_tracks = list(tracks)
        window.tracks = list(tracks)
        window._rebuild_views()
        window.hide_folders([Path("C:/musica/A")])
        assert sorted(track.title for track in window.tracks) == ["Quattro", "Tre"]     # "AB" non è dentro "A"
        assert AppSettings.load().hidden_folders == [str(Path("C:/musica/A"))]
        assert window._hidden_button.text().startswith("Cartelle nascoste (1)")
        window.app_settings.hidden_folders = []
        window._apply_hidden()
        assert len(window.tracks) == 4
    finally:
        window.close()
        app.processEvents()


def test_clipboard_menu_copies_folder_names_and_paths():
    """Copia negli appunti: nome e percorso della cartella, ogni cartella una volta sola."""
    from pathlib import Path
    from PySide6.QtWidgets import QMenu
    from myeasymp3toiphone.gui.file_actions import add_file_entries
    app = QApplication.instance() or QApplication([])
    paths = [Path("C:/m/Gruppo Finto/Disco Uno/1.mp3"), Path("C:/m/Gruppo Finto/Disco Uno/2.mp3"),
             Path("C:/m/Gruppo Finto/Disco Due/1.mp3")]
    said = []
    menu = QMenu()
    add_file_entries(menu, paths, said.append)
    clipboard = menu.actions()[0].menu()
    actions = {}
    for action in clipboard.actions():
        actions[action.text()] = action
    assert list(actions) == ["Nome del file (3)", "Percorso completo (3)", "Nome della cartella (2)",
                             "Percorso della cartella (2)"]
    actions["Nome della cartella (2)"].trigger()
    assert app.clipboard().text() == "Disco Uno\nDisco Due"
    actions["Percorso della cartella (2)"].trigger()
    assert app.clipboard().text().splitlines() == [str(paths[0].parent), str(paths[2].parent)]
    assert said[-1] == "Copiati negli appunti i percorsi di 2 cartelle"


def test_changing_an_album_row_is_not_a_click_on_its_iphone_tick():
    """Una spunta "sull'iPhone" a metà (album solo in parte sull'iPhone) non deve diventare "toglilo" quando la riga
    cambia per altro (l'icona della Verifica online): era successo, con 45 brani messi in coda da eliminare."""
    from types import SimpleNamespace
    _app = QApplication.instance() or QApplication([])
    browser = LibraryBrowser()
    browser.phone_state = lambda tracks: (Qt.PartiallyChecked, False)
    browser.set_data(group_by_album(_tracks()), {})
    emitted = []
    browser.phone_toggled.connect(lambda tracks, checked: emitted.append((len(tracks), checked)))
    result = SimpleNamespace(status="incomplete", status_text=lambda: "Incompleto")
    browser.refresh_check_icons({("Queen", "Innuendo"): result})
    item = None
    for index in range(browser.albums.topLevelItemCount()):
        if browser.albums.topLevelItem(index).data(0, KEY_ROLE) == ("Queen", "Innuendo"):
            item = browser.albums.topLevelItem(index)
    item.setToolTip(0, "un altro cambio della riga")                 # anche senza segnali fermi: niente
    item.setText(0, "Innuendo")
    assert emitted == []
    item.setCheckState(0, Qt.Unchecked)                              # il clic vero sulla spunta
    assert emitted == [(3, False)]


def test_all_the_compilations_row():
    """"(Tutte le compilation)": subito sotto "(Tutti gli artisti)", in entrambi i versi; sceglierla mostra gli album
    con la spunta Compilation o con "artisti vari" come artista dell'album."""
    _app = QApplication.instance() or QApplication([])
    tracks = _tracks()
    from pathlib import Path
    for number, artist in enumerate(("Rossi", "Bianchi"), start=1):
        tracks.append(Track(path=Path(f"C:/m/Estate/{number}.mp3"),
                            tags=TrackTags(title=f"E{number}", artist=artist, album_artist="AA.VV.", album="Estate")))
    tracks.append(Track(path=Path("C:/m/Hits/1.mp3"),
                        tags=TrackTags(title="H1", artist="Queen", album="Hits", compilation=True)))
    assign_groups(tracks)
    browser = LibraryBrowser()
    browser.set_data(group_by_album(tracks), {})
    texts = _texts(browser.artists)
    assert texts[0].startswith("(Tutti gli artisti") and texts[1] == "(Tutte le compilation: 2)"
    browser.artists.sortByColumn(0, Qt.DescendingOrder)
    assert _texts(browser.artists)[1] == "(Tutte le compilation: 2)"           # anche al contrario
    row = [browser.artists.topLevelItem(i) for i in range(browser.artists.topLevelItemCount())
           if browser.artists.topLevelItem(i).text(0).startswith("(Tutte le compilation")][0]
    row.setSelected(True)
    assert browser.track_filter() == (set(), {("AA.VV.", "Estate"), ("Queen", "Hits")})
    assert sorted(_texts(browser.albums)[1:]) == ["Estate", "Hits"]
    assert _texts(browser.albums)[0].startswith("(Tutti gli album delle compilation: 2)")
    assert len(browser.tracks_of(row)) == 3
    browser.set_data(group_by_album(tracks), {})                                 # i dati ricaricati: resta scelta
    assert browser.compilations_chosen()


def test_copy_to_the_clipboard_also_without_files():
    """Copia negli appunti con i testi (titoli, artisti) anche senza file (un brano dell'iPhone senza sorgente); i
    titoli di sezione non si cliccano."""
    app = QApplication.instance() or QApplication([])
    from PySide6.QtWidgets import QMenu
    from myeasymp3toiphone.gui.file_actions import add_file_entries, add_section
    menu = QMenu()
    add_section(menu, "Testi e file della sorgente")
    said = []
    add_file_entries(menu, [], said.append, texts=[("Titolo", ["Uno", "Due"])],
                     explorer_text="Apri la cartella della sorgente")
    actions = menu.actions()
    assert actions[0].text() == "Testi e file della sorgente" and not actions[0].isEnabled()
    clipboard = actions[1].menu()
    assert actions[1].isEnabled() and [action.text() for action in clipboard.actions()] == ["Titolo (2)"]
    clipboard.actions()[0].trigger()
    assert app.clipboard().text() == "Uno\nDue" and said == ["Copiati negli appunti: Titolo (2)"]
    assert actions[2].text() == "Apri la cartella della sorgente (0)" and not actions[2].isEnabled()


def _choose_artist(browser, name):
    for index in range(browser.artists.topLevelItemCount()):
        item = browser.artists.topLevelItem(index)
        if item.data(0, KEY_ROLE) == name:
            item.setSelected(True)


def test_search_outside_a_forgotten_artist_offers_search_everywhere(tmp_path):
    """Scheda PC: un artista rimasto scelto negli elenchi e una ricerca che trova solo brani di un altro: non "0 brani"
    in silenzio, ma "Cerchi solo in «Queen»…" con Cerca in tutti, che toglie la scelta e tiene la ricerca."""
    from myeasymp3toiphone.gui import main_window as mw
    _app = QApplication.instance() or QApplication([])
    window = mw.MainWindow()
    try:
        window.tracks = _tracks()
        window._rebuild_views()
        _choose_artist(window.browser, "Queen")
        window._search.setText("arrival")
        chips = window._chips
        assert window._model.rowCount() == 0
        assert not chips._scope_note.isHidden() and not chips._scope_reset.isHidden()
        assert chips._scope_note.text() == ("Cerchi solo in «Queen»: la ricerca trova altri 4 brani fuori dalla "
                                            "scelta")
        chips._scope_reset.click()
        assert window.browser.track_filter() is None and window._search.text() == "arrival"
        assert window._model.rowCount() == 4 and chips._scope_note.isHidden()
        _choose_artist(window.browser, "Queen")
        window._search.setText("innuendo")                              # trova solo nella scelta: niente nota
        assert window._model.rowCount() == 3 and chips._scope_note.isHidden()
    finally:
        window.close()


def test_search_outside_a_forgotten_artist_on_the_iphone_tab(tmp_path):
    """Scheda iPhone: la stessa nota e lo stesso Cerca in tutti."""
    from myeasymp3toiphone.gui import main_window as mw
    from myeasymp3toiphone.phone_library import PhoneTrack
    _app = QApplication.instance() or QApplication([])
    window = mw.MainWindow()
    try:
        phone = []
        for pid, (artist, album) in enumerate([("Queen", "Innuendo"), ("ABBA", "Arrival"), ("ABBA", "Arrival")]):
            tags = TrackTags(title=f"{album} {pid}", artist=artist, album=album)
            phone.append(PhoneTrack(pid=pid + 1, remote_path=f"/iTunes_Control/Music/F01/{pid}.mp3", size=100,
                                    length=200.0, tags=tags))
        window.set_phone_tracks(phone, "iPhone di prova")
        panel = window.iphone_panel
        _choose_artist(panel._browser, "Queen")
        panel._search.setText("arrival")
        assert panel._count.text() == "0 di 3 brani"
        assert panel._show._scope_note.text() == ("Cerchi solo in «Queen»: la ricerca trova altri 2 brani fuori "
                                                  "dalla scelta")
        panel._show._scope_reset.click()
        assert panel._count.text() == "2 di 3 brani" and panel._show._scope_note.isHidden()
    finally:
        window.close()
