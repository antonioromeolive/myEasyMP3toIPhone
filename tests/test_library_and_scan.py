# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

import os
import time

import pytest
from mutagen.id3 import ID3

from conftest import write_mp3
from myeasymp3toiphone import scan
from myeasymp3toiphone.library import copy_organized, scan_folder, target_relative_path
from myeasymp3toiphone.tags import TrackTags, read_tags, write_tags


def _tagged(path, frames: int = 40, **values):
    write_mp3(path, frames)
    write_tags(path, TrackTags(**values))


def test_id3_saved_as_v23_with_year_readable(tmp_path):
    path = tmp_path / "a.mp3"
    _tagged(path, title="T", artist="A", album="B", year="1999", track_number=1)
    id3 = ID3(str(path), translate=False)  # come è scritto nel file, senza la conversione in memoria a v2.4
    assert id3.version[:2] == (2, 3)
    assert "TYER" in id3 and "TDRC" not in id3
    assert read_tags(path)[0].year == "1999"


def test_copy_skips_identical_updates_older_keeps_newer(tmp_path):
    source = tmp_path / "src" / "x.mp3"
    _tagged(source, title="Uno", artist="A", album="B", track_number=1)
    library = tmp_path / "lib"
    first = copy_organized(scan_folder(tmp_path / "src"), library)
    assert len(first.copied) == 1
    again = copy_organized(scan_folder(tmp_path / "src"), library)
    assert len(again.skipped) == 1
    # tag modificati: stessa dimensione, data più recente -> aggiornato
    tags = read_tags(source)[0]
    tags.genre = "Rock"
    write_tags(source, tags)
    later = time.time() + 60
    os.utime(source, (later, later))
    updated = copy_organized(scan_folder(tmp_path / "src"), library)
    assert len(updated.updated) == 1
    destination = library / target_relative_path(scan_folder(tmp_path / "src")[0])
    assert read_tags(destination)[0].genre == "Rock"
    older = time.time() - 3600
    os.utime(source, (older, older))
    kept = copy_organized(scan_folder(tmp_path / "src"), library)
    assert len(kept.kept_newer) == 1


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("failure", ["tag", "disco"])
def test_copy_failure_leaves_no_partial_file(tmp_path, monkeypatch, existing, failure):
    import errno
    from pathlib import Path

    from myeasymp3toiphone import library
    from myeasymp3toiphone.tags import TagError

    source = tmp_path / "src" / "a.mp3"
    _tagged(source, title="Nuvola", artist="Gruppo Finto", album="Alba")
    original = source.read_bytes()
    tracks = scan_folder(source.parent)
    root = tmp_path / "dest"
    destination = root / target_relative_path(tracks[0])
    destination.parent.mkdir(parents=True)
    if existing:
        destination.write_bytes(b"precedente")

    def full_disk(src, dst):
        Path(dst).write_bytes(b"parziale")
        raise OSError(errno.ENOSPC, "Disco pieno")

    def bad_tags(track, path):
        path.write_bytes(b"tag incompleti")
        raise TagError("Tag non scritti")

    if failure == "disco":
        monkeypatch.setattr(library.shutil, "copy2", full_disk)
    report = copy_organized(tracks, root, prepare=bad_tags, forced=lambda t: True)
    assert len(report.errors) == 1 and not report.copied and not report.updated
    assert source.read_bytes() == original
    files = {path: path.read_bytes() for path in destination.parent.iterdir()}
    assert files == ({destination: b"precedente"} if existing else {})


def test_copy_never_overwrites_a_file_created_during_preparation(tmp_path):
    _tagged(tmp_path / "src" / "a.mp3", title="Nuvola", artist="Gruppo Finto", album="Alba")
    tracks = scan_folder(tmp_path / "src")
    root = tmp_path / "dest"
    destination = root / target_relative_path(tracks[0])

    def prepare(track, path):
        destination.write_bytes(b"creato nel frattempo")
        path.write_bytes(b"copia pronta")

    report = copy_organized(tracks, root, prepare=prepare, forced=lambda t: True, overwrite=False)
    assert not report.copied and not report.updated
    assert report.errors or report.skipped
    assert list(destination.parent.iterdir()) == [destination]
    assert destination.read_bytes() == b"creato nel frattempo"


@pytest.mark.parametrize("titles", [
    ("Intro", "Intro"),
    ("Uno:due", "Uno?due"),
    ("L" * 100 + "a", "L" * 100 + "b"),
])
def test_copy_reserves_distinct_names_after_cleaning_titles(tmp_path, titles):
    from myeasymp3toiphone.tags import prepare_copy

    for name in ("a", "b"):
        _tagged(tmp_path / "src" / f"{name}.mp3", title=name, artist="Gruppo Finto", album="Alba")
    tracks = scan_folder(tmp_path / "src")
    for track, title in zip(tracks, titles):
        track.tags.title = title
        track.tags.genre = track.path.stem
    assert target_relative_path(tracks[0]) == target_relative_path(tracks[1])
    report = copy_organized(tracks, tmp_path / "dest", prepare=lambda t, path: prepare_copy(path, t.tags),
                            forced=lambda t: True)
    assert len(report.copied) == 2 and not report.updated and not report.errors
    for source, destination in report.copied:
        assert read_tags(destination)[0].genre == source.stem


def test_move_never_overwrites(tmp_path):
    root = tmp_path / "root"
    _tagged(root / "a" / "1.mp3", title="Intro", artist="A", album="B")
    _tagged(root / "b" / "2.mp3", frames=50, title="Intro", artist="A", album="B")
    report = copy_organized(scan_folder(root), root, move=True, source_root=root)
    assert len(report.copied) == 2
    assert len(scan_folder(root)) == 2


def test_file_problems_are_informational_and_files_untouched(tmp_path):
    stale = tmp_path / "v1.mp3"
    _tagged(stale, title="Nuovo titolo", artist="A", album="B")
    with stale.open("ab") as handle:  # un vecchio ID3v1 con un altro titolo, in fondo
        handle.write(b"TAG" + b"Vecchio titolo".ljust(30, b"\x00") + b"A".ljust(30, b"\x00")
                     + b"B".ljust(30, b"\x00") + b"1999" + b"\x00" * 30 + b"\x00")
    v24 = tmp_path / "v24.mp3"
    _tagged(v24, title="X", artist="A", album="B")
    ID3(str(v24)).save(str(v24), v2_version=4)
    before = {path.name: path.read_bytes() for path in tmp_path.glob("*.mp3")}
    issues = scan.detect_file_problems(scan_folder(tmp_path))
    by_rule = {issue.rule_id: issue for issue in issues}
    assert set(by_rule) == {"R2"}
    assert [p.name for p in by_rule["R2"].files] == ["v1.mp3"]
    assert by_rule["R2"].severity == scan.SEVERITY_LOW               # la correzione c'è, ma il controllo non scrive
    assert by_rule["R2"].fix.changes == [(stale, {"vecchio_id3v1": "tolto"})]
    assert {path.name: path.read_bytes() for path in tmp_path.glob("*.mp3")} == before


def test_few_tracks_and_split_collections(tmp_path):
    album = tmp_path / "Compilation"
    _tagged(album / "01.mp3", title="Uno", artist="Rossi", album="Estate 2020", track_number=1, track_total=10)
    _tagged(album / "02.mp3", title="Due", artist="Bianchi", album="Estate 2020", track_number=2, track_total=10)
    _tagged(tmp_path / "Band" / "a.mp3", title="A", artist="The Band", album="Live (CD 1)", track_number=1)
    _tagged(tmp_path / "Band2" / "b.mp3", title="B", artist="the band", album="Live (CD 2)", track_number=1)
    tracks = scan_folder(tmp_path)
    issues = scan.rule_issues(tracks, check_files=False)
    titles = " | ".join(issue.title for issue in issues)
    # a livelli: i brani mancanti si contano sull'album già riunito dalla correzione della cartella (R11)
    assert "mancano 8 numeri di traccia (2 brani qui, l'album ne ha almeno 10)" in titles
    assert "\"The Band\" scritto anche come \"the band\"" in titles                  # R23: le maiuscole contano
    folder_split = [i for i in issues if i.rule_id.startswith("R11")]
    assert folder_split and folder_split[0].fix is not None
    name_split = [i for i in issues if i.rule_id.startswith("R12")]
    assert name_split
    changes = dict((p.name, v) for p, v in name_split[0].fix.changes)
    assert changes["b.mp3"]["disc_number"] == 2 and changes["b.mp3"]["album"] == "Live"
    from myeasymp3toiphone.overlay import TagOverlay
    overlay = TagOverlay(tmp_path / "home")
    tracks = scan_folder(album)
    by_path = {str(t.path): t for t in tracks}
    for path, values in scan.tag_changes_of(folder_split[0].fix):
        track = by_path[str(path)]
        new_tags = track.tags.copy()
        for name, value in values.items():
            setattr(new_tags, name, value)
        overlay.set_tags(track, new_tags)
    overlay.save()
    reloaded = scan_folder(album)
    assert {t.album_key for t in reloaded} == {("Bianchi", "Estate 2020"), ("Rossi", "Estate 2020")}  # disco intatto
    TagOverlay(tmp_path / "home").apply(reloaded)
    from myeasymp3toiphone.library import assign_groups
    assign_groups(reloaded)
    assert {t.album_key for t in reloaded} == {(scan.VARIOUS_ARTISTS, "Estate 2020")}


class FakeProvider:
    def __init__(self, reply):
        self.reply = reply
        self.profile = type("P", (), {"name": "finto"})()
        self.seen = ""

    def ask_json(self, system, user, schema):
        self.seen = user
        return self.reply


def test_ai_review_maps_albums_and_marks_false_positives(tmp_path):
    _tagged(tmp_path / "a" / "1.mp3", title="X", artist="Queen", album="Greatest Hits", track_number=1, year="1981")
    _tagged(tmp_path / "b" / "1.mp3", title="Y", artist="ABBA", album="Greatest Hits", track_number=1, year="1981")
    tracks = scan_folder(tmp_path)
    rules = scan.rule_issues(tracks, check_files=False)
    split = [i for i in rules if i.rule_id.startswith("R13")][0]              # lo stesso anno: probabile raccolta
    reply = {"issues": [{"kind": "tag_mancanti", "severity": "bassa", "title": "Genere mancante", "explanation": "e",
                         "albums": ["A1", "A99"], "fix_album": "", "fix_album_artist": "", "fix_artist": "",
                         "fix_year": "19x", "fix_genre": "Pop"}],
             "false_positives": [{"rule_id": split.rule_id, "reason": "album diversi"}]}
    provider = FakeProvider(reply)
    found, errors = scan.ai_review(provider, tracks, rules)
    assert errors == []
    assert split.ai_note == "album diversi"
    assert len(found) == 1 and found[0].fix is not None
    assert all(values == {"genre": "Pop"} for _path, values in found[0].fix.changes)
    assert "A1 | album artist:" in provider.seen


def test_album_batches_stop_at_the_first_limit_and_never_split_an_album():
    groups = {"a": [1] * 3, "b": [1] * 3, "c": [1] * 10, "d": [1] * 2, "e": [1]}
    keys = ["a", "b", "c", "d", "e"]
    assert scan.album_batches(keys, groups, 5, 8) == [["a", "b"], ["c"], ["d", "e"]]    # "c" da solo, intero
    assert scan.album_batches(keys, groups, 2, 100) == [["a", "b"], ["c", "d"], ["e"]]
    assert scan.album_batches(keys, groups, 1, 2) == [["a"], ["b"], ["c"], ["d"], ["e"]]
    assert scan.album_batches([], groups, 5, 8) == []


def test_ai_review_follows_the_profile_limits(tmp_path):
    for name in ("Uno", "Due", "Tre"):
        _tagged(tmp_path / name / "1.mp3", title="X", artist="Gruppo", album=name, track_number=1)
    tracks = scan_folder(tmp_path)
    provider = FakeProvider({"issues": [], "false_positives": []})
    calls = []
    provider.ask_json = lambda system, user, schema: calls.append(user) or {"issues": [], "false_positives": []}
    provider.profile.batch_albums = 2
    provider.profile.batch_tracks = 400
    scan.ai_review(provider, tracks, [])
    assert len(calls) == 2 and "A2 |" in calls[0] and "A2 |" not in calls[1]


def test_case_variants_are_one_group_shown_with_capitals(tmp_path):
    _tagged(tmp_path / "a" / "1.mp3", title="X", artist="Queen", album="Live at Wembley", track_number=1)
    _tagged(tmp_path / "b" / "2.mp3", title="Y", artist="queen", album="live at  wembley", track_number=2)
    from myeasymp3toiphone.library import group_by_album
    groups = group_by_album(scan_folder(tmp_path))
    assert list(groups) == [("Queen", "Live at Wembley")]
    # diversi solo per le maiuscole: R14 no (punteggiatura e ordine), li trova R23, e R24 il nome dell'album (D-1, D-2)
    assert scan.detect_artist_variants(scan_folder(tmp_path)) == []
    issues = scan.rule_issues(scan_folder(tmp_path), check_files=False)
    by_rule = {issue.rule_id.split(".")[0]: issue for issue in issues}
    assert {"R21", "R23", "R24"} <= set(by_rule)
    assert by_rule["R23"].fix.description == "Scrivi ovunque \"Queen\""
    assert [values for _path, values in by_rule["R24"].fix.changes] == [{"album": "Live at Wembley"}]


def test_same_song_on_different_albums_is_not_a_duplicate(tmp_path):
    _tagged(tmp_path / "Hits" / "Song.mp3", title="Song", artist="A", album="Original", track_number=1)
    _tagged(tmp_path / "Hits" / "Song (2).mp3", frames=50, title="Song", artist="A", album="Raccolta",
            track_number=1)
    assert scan.detect_duplicates(scan_folder(tmp_path)) == []
    _tagged(tmp_path / "Same" / "Song.mp3", title="Song", artist="A", album="Uno", track_number=1)
    _tagged(tmp_path / "Same" / "Song (2).mp3", frames=50, title="Song", artist="A", album="Uno", track_number=1)
    issues = scan.detect_duplicates(scan_folder(tmp_path))
    assert {issue.rule_id for issue in issues} == {"R7", "R8"}
    assert all(issue.fix is None for issue in issues)  # quale tenere lo decide l'utente


def test_overlay_never_touches_files_and_copies_get_changes(tmp_path):
    from myeasymp3toiphone.overlay import TagOverlay
    from myeasymp3toiphone.tags import TagError, is_protected, prepare_copy, protect_folder, read_cover
    source = tmp_path / "musica" / "a.mp3"
    _tagged(source, title="Vecchio", artist="A", album="B", track_number=1)
    with source.open("ab") as handle:
        handle.write(b"TAG" + b"Vecchio".ljust(30, b"\x00") + b"A".ljust(90, b"\x00") + b"\x00" * 35)
    protect_folder(tmp_path / "musica")
    assert is_protected(source)
    original = source.read_bytes()
    try:
        write_tags(source, TrackTags(title="X"))
        raised = False
    except TagError:
        raised = True
    assert raised and source.read_bytes() == original
    track = scan_folder(tmp_path / "musica")[0]
    overlay = TagOverlay(tmp_path / "home")
    new_tags = track.tags.copy()
    new_tags.title = "Nuovo"
    overlay.set_tags(track, new_tags)
    overlay.set_cover(track, b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    signature = overlay.signature(track.path)
    overlay.save()
    assert source.read_bytes() == original
    assert track.tags.title == "Nuovo" and track.original_tags.title == "Vecchio"
    # la copia esportata riceve le modifiche, l'originale no
    from myeasymp3toiphone.library import copy_organized
    report = copy_organized([track], tmp_path / "export", prepare=lambda t, c: prepare_copy(c, t.tags,
                            overlay.cover_for(t.path)), forced=lambda t: overlay.is_edited(t.path))
    copy = report.copied[0][1]
    assert read_tags(copy)[0].title == "Nuovo" and read_cover(copy) is not None
    assert b"TAG" not in copy.read_bytes()[-128:-125]   # niente ID3v1 nella copia
    assert source.read_bytes() == original
    # una modifica nuova: la copia si rifà
    again = track.tags.copy()
    again.genre = "Rock"   # un campo che non cambia il nome del file: la stessa copia va rifatta
    overlay.set_tags(track, again)
    assert overlay.signature(track.path) != signature
    report = copy_organized([track], tmp_path / "export", prepare=lambda t, c: prepare_copy(c, t.tags, None),
                            forced=lambda t: overlay.is_edited(t.path))
    assert report.updated and read_tags(report.updated[0][1])[0].genre == "Rock"
    overlay.clear(track)
    assert track.tags.title == "Vecchio" and not overlay.is_edited(track.path)


def test_import_never_overwrites(tmp_path):
    from myeasymp3toiphone.library import copy_organized
    _tagged(tmp_path / "tmp" / "a.mp3", frames=50, title="Uno", artist="A", album="B", track_number=1)
    _tagged(tmp_path / "lib" / "A" / "B" / "01 - Uno.mp3", title="Uno", artist="A", album="B", track_number=1)
    existing = (tmp_path / "lib" / "A" / "B" / "01 - Uno.mp3").read_bytes()
    report = copy_organized(scan_folder(tmp_path / "tmp"), tmp_path / "lib", move=True, overwrite=False)
    assert report.skipped and (tmp_path / "lib" / "A" / "B" / "01 - Uno.mp3").read_bytes() == existing


def test_tag_cache_reuses_unchanged_files(tmp_path):
    from myeasymp3toiphone.tag_cache import TagCache
    _tagged(tmp_path / "m" / "a.mp3", title="Uno", artist="A", album="B", track_number=1)
    _tagged(tmp_path / "m" / "b.mp3", frames=45, title="Due", artist="A", album="B", track_number=2)
    cache = TagCache(tmp_path / "home")
    first = scan_folder(tmp_path / "m", cache=cache)
    assert [t.title for t in first] == ["Uno", "Due"] and len(cache) == 2
    again = TagCache(tmp_path / "home")   # riletta dal file
    assert again.lookup(tmp_path / "m" / "a.mp3")[0].title == "Uno"
    tags = read_tags(tmp_path / "m" / "a.mp3")[0]
    tags.title = "Uno bis"
    write_tags(tmp_path / "m" / "a.mp3", tags)
    later = time.time() + 30
    os.utime(tmp_path / "m" / "a.mp3", (later, later))
    assert again.lookup(tmp_path / "m" / "a.mp3") is None   # file cambiato: si rilegge
    assert [t.title for t in scan_folder(tmp_path / "m", cache=again)] == ["Uno bis", "Due"]


def test_tag_cache_retries_after_write_error_without_new_changes(tmp_path, monkeypatch):
    from myeasymp3toiphone import tag_cache

    source = tmp_path / "src" / "a.mp3"
    _tagged(source, title="Nuvola", artist="Gruppo Finto", album="Alba")
    home = tmp_path / "home"
    cache = tag_cache.TagCache(home)
    cache.store(scan_folder(source.parent)[0])

    def full_disk(path, data):
        raise OSError("Disco pieno")

    with monkeypatch.context() as patch:
        patch.setattr(tag_cache, "write_json", full_disk)
        cache.save()
    assert tag_cache.TagCache(home).lookup(source) is None
    cache.save()
    assert tag_cache.TagCache(home).lookup(source)[0].title == "Nuvola"


def test_tag_cache_cleaning_removes_only_missing_files_of_connected_drives(tmp_path, monkeypatch):
    from datetime import date

    from myeasymp3toiphone import tag_cache
    from myeasymp3toiphone.overlay import path_key
    from myeasymp3toiphone.tag_cache import TagCache
    _tagged(tmp_path / "m" / "a.mp3", title="Uno", artist="A", album="B", track_number=1)
    _tagged(tmp_path / "m" / "b.mp3", frames=45, title="Due", artist="A", album="B", track_number=2)
    cache = TagCache(tmp_path / "home")
    scan_folder(tmp_path / "m", cache=cache)
    cache.store_fingerprint(tmp_path / "m" / "a.mp3", "mp3:impronta")
    offline = "x:\\musica\\staccata\\c.mp3"
    cache._entries[offline] = {"s": 1, "m": 1.0, "t": {}, "l": 0.0, "e": ""}
    (tmp_path / "m" / "b.mp3").unlink()                      # cancellato: la voce non serve più
    real = tag_cache.drive_connected
    monkeypatch.setattr(tag_cache, "drive_connected", lambda key, known: key != offline and real(key, known))

    assert cache.clean_due(30)                               # mai pulita
    assert cache.clean() == (1, 1)                           # tolto b.mp3; il disco staccato resta
    assert path_key(tmp_path / "m" / "b.mp3") not in cache._entries and offline in cache._entries
    assert cache.fingerprint(tmp_path / "m" / "a.mp3") == "mp3:impronta"   # l'impronta del file che c'è resta
    assert cache.cleaned == date.today().isoformat() and not cache.clean_due(30) and not cache.clean_due(0)
    cache.save()
    again = TagCache(tmp_path / "home")
    assert again.cleaned == cache.cleaned and len(again) == 2
    assert again.clean_due(30, date.fromordinal(date.today().toordinal() + 30))
    assert again.clean(disconnected=True) == (1, 0) and len(again) == 1    # anche le voci dei dischi staccati


def test_reopening_uses_the_folder_listing_not_one_stat_per_file(tmp_path, monkeypatch):
    """Riaprire una cartella grande: dimensione e data vengono dall'elenco della cartella, non da un stat() per
    file (lento su dischi esterni e di rete); i valori sono gli stessi che la cache ha salvato."""
    from pathlib import Path

    from myeasymp3toiphone import library
    from myeasymp3toiphone.tag_cache import TagCache
    _tagged(tmp_path / "m" / "x" / "a.mp3", title="Uno", artist="A", album="B", track_number=1)
    _tagged(tmp_path / "m" / "b.mp3", frames=45, title="Due", artist="A", album="B", track_number=2)
    (tmp_path / "m" / "note.txt").write_text("non è musica")
    cache = TagCache(tmp_path / "home")
    scan_folder(tmp_path / "m", cache=cache)
    entries = library.find_audio_entries(tmp_path / "m")
    assert [path.name for path, _size, _mtime in entries] == ["b.mp3", "a.mp3"]
    assert library.find_audio_files(tmp_path / "m") == [path for path, _size, _mtime in entries]
    original_stat = Path.stat

    def no_stat_of_audio(self, *args, **kwargs):
        assert self.suffix != ".mp3", f"stat() su {self.name}: doveva bastare l'elenco della cartella"
        result = original_stat(self, *args, **kwargs)
        return result

    monkeypatch.setattr(Path, "stat", no_stat_of_audio)
    monkeypatch.setattr(library, "load_track", lambda path: pytest.fail(f"{path.name} riletto: era in cache"))
    again = scan_folder(tmp_path / "m", cache=TagCache(tmp_path / "home"))
    assert sorted(t.title for t in again) == ["Due", "Uno"]


def test_compilation_flag_read_written_and_proposed(tmp_path):
    """La spunta compilation: letta e scritta (MP3 in ID3 v2.3, FLAC), e la scansione la propone con "Artisti vari"."""
    from conftest import write_flac
    from myeasymp3toiphone.tags import prepare_copy
    write_mp3(tmp_path / "a.mp3", 40)
    write_flac(tmp_path / "b.flac")
    for name in ("a.mp3", "b.flac"):
        prepare_copy(tmp_path / name, TrackTags(title="T", artist="Uno", album_artist=scan.VARIOUS_ARTISTS,
                                                album="Raccolta", compilation=True))
        assert read_tags(tmp_path / name)[0].compilation
    assert ID3(str(tmp_path / "a.mp3")).version[:2] == (2, 3) and "TCMP" in ID3(str(tmp_path / "a.mp3"))
    tracks = scan_folder(tmp_path)
    changes = scan._unify_changes(tracks, {"album_artist": scan.VARIOUS_ARTISTS})
    assert changes == []            # già compilation e già "Artisti vari": niente da cambiare
    prepare_copy(tmp_path / "a.mp3", TrackTags(title="T", artist="Uno", album="Raccolta"))
    changes = scan._unify_changes(scan_folder(tmp_path), {"album_artist": scan.VARIOUS_ARTISTS})
    assert [(path.name, values) for path, values in changes] == [
        ("a.mp3", {"album_artist": scan.VARIOUS_ARTISTS, "compilation": True})]


def _song(path, title, artist, album, length):
    from pathlib import Path
    from myeasymp3toiphone.library import Track
    result = Track(path=Path(path), tags=TrackTags(title=title, artist=artist, album=album), length=length)
    return result


def test_same_songs_by_fingerprint_and_by_tags():
    """Un doppione è lo stesso brano due volte nello stesso album e nello stesso formato; la copia in FLAC, quella in
    una raccolta e una versione nominata nel titolo ("Unplugged", "live") vanno bene."""
    tracks = [_song("C:/m/Dalla/Album/01 - Caruso.mp3", "Caruso", "Lucio Dalla", "Album", 300.0),
              _song("C:/m/Raccolte/Hits/07 - Caruso.mp3", "Caruso (remaster)", "Lucio Dalla", "Hits", 300.4),
              _song("C:/m/Dalla/Album/02 - Caruso.flac", "Caruso", "Lucio Dalla", "Album", 301.0),
              _song("C:/m/Dalla/Album/04 - Caruso.mp3", "Caruso", "Lucio Dalla", "Album", 300.1),
              _song("C:/m/Dalla/Album/05 - Caruso.mp3", "Caruso (Unplugged)", "Lucio Dalla", "Album", 301.5),
              _song("C:/m/Dalla/Album/03 - Altro.mp3", "Altro", "Lucio Dalla", "Album", 200.0)]
    prints = {str(tracks[0].path): "mp3:a", str(tracks[1].path): "mp3:a", str(tracks[2].path): "flac:b",
              str(tracks[3].path): "mp3:a", str(tracks[4].path): "mp3:c", str(tracks[5].path): "mp3:d"}
    pairs = scan.suspicious_pairs(tracks, prints)
    names = sorted(sorted((a.path.name, b.path.name)) for a, b in pairs)
    assert ["01 - Caruso.mp3", "07 - Caruso.mp3"] not in names                  # stesso audio: non è sospetto
    assert ["02 - Caruso.flac", "05 - Caruso.mp3"] in names                     # entro 2 s, audio diverso
    issues, errors = scan.detect_same_songs(tracks, prints)
    assert errors == [] and len(issues) == 1
    issue = issues[0]
    assert issue.kind == scan.KIND_DUPLICATE and issue.fix is None and issue.title.startswith("Lucio Dalla")
    assert {path.name for path in issue.files} == {"01 - Caruso.mp3", "04 - Caruso.mp3"}   # stesso album, MP3
    assert "da controllare" not in issue.detail                                # l'Unplugged è un'altra registrazione


def test_only_chosen_checks_run(tmp_path):
    _tagged(tmp_path / "a" / "1.mp3", title="X", artist="Queen", album="Uno", track_number=1)
    _tagged(tmp_path / "a" / "2.mp3", title="Y", artist="The Queen", album="Due", track_number=5)
    tracks = scan_folder(tmp_path)
    everything = scan.scan_tracks(tracks, "prova", check_files=False)
    only_variants = scan.scan_tracks(tracks, "prova", check_files=False, checks=frozenset({scan.CHECK_VARIANTS}))
    assert len(everything.issues) > len(only_variants.issues) > 0
    assert all(issue.rule_id.startswith("R14") for issue in only_variants.issues)


def _album_track(path: str, title: str, album: str = "Raccolta Finta", album_artist: str = "Artisti Vari"):
    from pathlib import Path
    from myeasymp3toiphone.library import Track
    result = Track(path=Path(path), tags=TrackTags(title=title, artist="Gruppo Finto", album_artist=album_artist,
                                                   album=album))
    return result


def test_album_strays_marks_tracks_outside_the_main_folder():
    from pathlib import Path
    from myeasymp3toiphone.library import album_strays, assign_groups
    main = [_album_track(f"C:/m/Raccolta Finta/{n:02d}.mp3", f"Brano {n}") for n in range(1, 6)]
    stray = _album_track("C:/m/Altro Gruppo/Raccolta Finta (2012)/09.mp3", "Brano lontano")
    copy = _album_track("C:/m/Copie/Raccolta Finta/01.flac", "Brano 1")           # seconda copia: non conta
    discs = [_album_track("C:/m/Doppio/CD1/01.mp3", "Primo", album="Doppio Finto"),
             _album_track("C:/m/Doppio/CD2/01.mp3", "Secondo", album="Doppio Finto")]   # dischi: una cartella
    untagged = [_album_track("C:/m/A/01.mp3", "Senza album", album=""),
                _album_track("C:/m/B/01.mp3", "Senza album 2", album="")]
    # volumi accanto, una sottocartella, un'altra edizione con almeno metà dei brani: parti o copie, non brani persi
    volumes = [_album_track(f"C:/m/Serie/Vol.{v}/{n:02d}.mp3", f"V{v} {n}", album="Serie Finta")
               for v in (1, 2) for n in range(1, 5)]
    inside = [_album_track("C:/m/Raccolta Finta/MP3/20.mp3", "Brano interno")]
    edition = [_album_track(f"C:/z/Edizioni/Raccolta Finta Deluxe/{n:02d}.mp3", f"Remaster {n}") for n in range(1, 4)]
    tracks = main + [stray, copy] + discs + untagged + volumes + inside + edition
    assign_groups(tracks)
    strays = album_strays(tracks)
    assert strays == {id(stray): str(Path("C:/m/Raccolta Finta"))}


def test_stray_tracks_in_the_pc_table_and_filter():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from myeasymp3toiphone.gui.main_window import PC_CHIPS, MainWindow
    from myeasymp3toiphone.gui.track_model import COL_FOLDER, STRAY_COLOR
    _app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        main = [_album_track(f"C:/m/Raccolta Finta/{n:02d}.mp3", f"Brano {n}") for n in range(1, 4)]
        stray = _album_track("C:/m/Altro Gruppo/Raccolta Finta (2012)/09.mp3", "Brano lontano")
        window.tracks = main + [stray]
        window._rebuild_views()
        assert "stray" in window._categories(stray) and "stray" not in window._categories(main[0])
        keys = [key for key, _text, _tip in PC_CHIPS]
        window._chips.setCurrentIndex(keys.index("stray"))
        window._fill_table()
        model = window._model
        assert model.rows == [stray]
        index = model.index(0, COL_FOLDER)
        assert model.data(index, Qt.ForegroundRole).color() == STRAY_COLOR
        assert "Raccolta Finta" in model.data(index, Qt.ToolTipRole)
    finally:
        window.close()


def test_track_numbers_running_across_the_discs_are_not_missing():
    """Un cofanetto numerato di seguito su tutti i dischi (disco 1: 1-16, disco 2: 17-32…, tracce totali 40) non ha
    numeri mancanti; se ogni disco riparte da 1, si guarda disco per disco."""
    from pathlib import Path
    from myeasymp3toiphone.library import Track

    def album(numbers_by_disc, total):
        result = []
        for disc, numbers in numbers_by_disc.items():
            for number in numbers:
                tags = TrackTags(title=f"Brano {disc}-{number}", artist="Gruppo Finto", album="Cofanetto Finto",
                                 track_number=number, track_total=total, disc_number=disc, disc_total=3)
                result.append(Track(path=Path(f"C:/m/Cofanetto/{disc}-{number:02d}.flac"), tags=tags))
        return result

    running = album({1: range(1, 17), 2: range(17, 33), 3: range(33, 41)}, 40)
    assert scan.track_gaps(running) == [] and scan.detect_few_tracks(running) == []
    hole = album({1: range(1, 17), 2: [17, 18, 20], 3: range(21, 23)}, 22)          # manca il 19, davvero
    assert scan.track_gaps(hole) == ["19"]
    restarting = album({1: range(1, 11), 2: [1, 2, 4]}, 10)                         # ogni disco da 1: manca 2-3
    assert scan.track_gaps(restarting) == ["2-3", "2-5", "2-6", "2-7", "2-8", "2-9", "2-10"]
    per_disc_total = album({1: range(1, 11), 2: [1, 2, 3]}, 0)
    for track in per_disc_total[10:]:
        track.tags.track_total = 3                                                  # il disco 2 ne ha 3: completo
    assert scan.track_gaps(per_disc_total) == []


def test_an_album_chosen_in_part_is_judged_whole():
    """Scelto un brano solo ("traccia 2 di 4"), con gli altri tre dello stesso album in un'altra cartella: l'album non
    è incompleto. Senza i brani di contesto sembrerebbe "1 brano, mancano 1, 3, 4"."""
    from pathlib import Path
    from myeasymp3toiphone.library import Track, assign_groups

    def track(folder, number):
        tags = TrackTags(title=f"Brano {number}", artist="Cantante Finto", album="Modi Finti", track_number=number,
                         track_total=4)
        return Track(path=Path(f"C:/m/Cantante Finto/{folder}/{number:02d}.mp3"), tags=tags)

    chosen = [track("Modi Finti (1991)", 2)]
    everything = chosen + [track("Modi Finti", 1), track("Modi Finti", 3), track("Modi Finti", 4)]
    assign_groups(everything)
    alone = scan.detect_few_tracks(chosen)
    assert [issue.rule_id for issue in alone] == ["R9.1"]
    assert alone[0].title == "Cantante Finto — Modi Finti: mancano 3 numeri di traccia (1 brano qui, l'album ne ha " \
                             "almeno 4)"
    assert scan.detect_few_tracks(chosen, everything) == []
    report = scan.scan_tracks(chosen, "prova", check_files=False, album_context=everything)
    assert [issue.rule_id for issue in report.issues if issue.kind == scan.KIND_FEW_TRACKS] == []


def test_albums_with_few_tracks_are_a_problem_on_the_iphone_and_information_on_the_pc():
    """D-15: fino a scan.FEW_TRACKS brani (3, si cambia), sull'iPhone un album è un problema (I6: spesso un invio a metà
    o per errore, "va bene così" lo tiene), sul PC un'informazione (R10). Un album diviso (R12) lo dice già: il "pochi
    brani" della parte piccola non si ripete."""
    from pathlib import Path
    from myeasymp3toiphone.config import AppSettings
    from myeasymp3toiphone.library import Track, assign_groups

    def album(name, count, artist="Cantante Finto"):
        result = []
        for number in range(1, count + 1):
            tags = TrackTags(title=f"Brano {number}", artist=artist, album=name, track_number=number)
            result.append(Track(path=Path(f"C:/m/{artist}/{name}/{number:02d}.mp3"), tags=tags))
        return result

    tracks = album("Uno Solo", 1) + album("Tre Finti", 3) + album("Quattro Finti", 4)
    assign_groups(tracks)
    assert AppSettings().scan_few_tracks == scan.FEW_TRACKS == 3
    on_pc = scan.detect_few_tracks(tracks)
    assert [(issue.rule_id.split(".")[0], issue.title) for issue in on_pc] == [
        ("R10", "Cantante Finto — Tre Finti: solo 3 brani"), ("R10", "Cantante Finto — Uno Solo: solo 1 brano")]
    on_phone = scan.detect_few_tracks(tracks, phone=True)
    assert [(issue.rule_id.split(".")[0], issue.title) for issue in on_phone] == [
        ("I6", "Cantante Finto — Tre Finti: solo 3 brani sull'iPhone"),
        ("I6", "Cantante Finto — Uno Solo: solo 1 brano sull'iPhone")]
    assert [issue.title for issue in scan.detect_few_tracks(tracks, limit=1, phone=True)] == [
        "Cantante Finto — Uno Solo: solo 1 brano sull'iPhone"]

    fourteenth = album("Quattordici Finto", 1)
    fourteenth[0].tags.track_number = 14                                      # sull'iPhone solo il brano 14
    assign_groups(fourteenth)
    assert [issue.rule_id.split(".")[0] for issue in scan.detect_few_tracks(fourteenth)] == ["R9"]
    [alone] = scan.detect_few_tracks(fourteenth, phone=True)                   # non i numeri mancanti: I6 prima
    assert alone.rule_id == "I6.1" and alone.detail.endswith("Mancano i numeri di traccia 1, 2, 3, 4, 5, 6, 7, 8, 9, "
                                                             "10, 11, 12, 13.")

    phone = scan.rule_issues(tracks, False, checks=frozenset({scan.CHECK_FEW}), pc=False, few_tracks=2)
    assert [(issue.rule_id.split(".")[0], issue.severity) for issue in phone] == [("I6", scan.SEVERITY_LOW)]
    pc = scan.rule_issues(tracks, False, checks=frozenset({scan.CHECK_FEW}), few_tracks=2)
    assert [(issue.rule_id.split(".")[0], issue.severity) for issue in pc] == [("R10", scan.SEVERITY_INFO)]

    split = album("Diviso Finto", 5) + album("Diviso Finto", 1, artist="Cantante Finta")
    assign_groups(split)
    found = scan.rule_issues(split, False, checks=frozenset({scan.CHECK_FEW, scan.CHECK_SPLIT}), pc=False)
    rules = [issue.rule_id.split(".")[0] for issue in found]
    assert "R13" in rules and "I6" not in rules                                 # niente I6 per la parte di un brano


def test_the_same_box_set_in_two_formats_numbered_differently():
    """Lo stesso cofanetto in FLAC (ogni disco da 1) e in MP3 (numerato di seguito): ogni copia è completa, insieme
    sembrerebbero centinaia di numeri mancanti. Si conta copia per copia, vale la più completa."""
    from pathlib import Path
    from myeasymp3toiphone.library import Track

    tracks = []
    running = 0
    for disc, size in ((1, 4), (2, 5), (3, 3)):
        for number in range(1, size + 1):
            running += 1
            for suffix, track_number, total in ((".flac", number, size), (".mp3", running, 12)):
                tags = TrackTags(title=f"Brano {running}", artist="Artisti vari", album="Successi Finti",
                                 track_number=track_number, track_total=total, disc_number=disc, disc_total=3)
                tracks.append(Track(path=Path(f"C:/m/Successi/{disc}-{number:02d}{suffix}"), tags=tags))
    assert scan.track_gaps(tracks) != []                                       # mescolate: "mancano" numeri
    gaps, copy = scan.album_gaps(tracks)
    assert gaps == [] and len(copy) == 12
    assert scan.detect_few_tracks(tracks) == []
    incomplete = [track for track in tracks if not (track.path.suffix == ".mp3" and track.tags.track_number == 7)]
    gaps, copy = scan.album_gaps(incomplete)
    assert gaps == [] and copy[0].path.suffix == ".flac"                       # il FLAC è completo: vale quello
    single = [Track(path=Path(f"C:/m/Singolo/01{suffix}"), tags=TrackTags(title="Uno", artist="Cantante Finto",
                                                                           album="Singolo Finto", track_number=1))
              for suffix in (".flac", ".mp3")]
    assert [issue.title for issue in scan.detect_few_tracks(single)] == ["Cantante Finto — Singolo Finto: solo 1 brano"]


def test_the_title_of_an_album_written_in_several_ways_names_the_forms():
    """Con la forma giusta già presente il titolo dice le altre ("X" anche come "X - CD1", "X - CD2"), così si
    capisce perché le forme sono tre e se ne vedono due da correggere."""
    keys = [("Artisti Vari", "Estate Finta - CD1"), ("Artisti Vari", "Estate Finta - CD2"),
            ("Artisti Vari", "Estate Finta")]
    assert scan._spellings_title("Estate Finta", keys) == '"Estate Finta" anche come "Estate Finta - CD1", ' \
                                                          '"Estate Finta - CD2"'
    assert scan._spellings_title("Estate Finta", keys[:2]) == '"Estate Finta" scritto in 2 modi diversi: ' \
                                                              '"Estate Finta - CD1", "Estate Finta - CD2"'
    same_name = [("ABBA", "Oro Finto"), ("Abba", "Oro Finto")]
    assert scan._spellings_title("Oro Finto", same_name) == '"Oro Finto" scritto in 2 modi diversi'
