# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le azioni sull'iPhone in attesa: spunte, voci per file e per brano dell'iPhone, riconciliazione, salvataggio, il
formato vecchio. Valori inventati."""

import json
from pathlib import Path

from myeasymp3toiphone.library import Track
from myeasymp3toiphone.overlay import path_key
from myeasymp3toiphone.pending import (
    DELETE, EDIT, PENDING_FILE, REMOVE, REPLACE, SEND, UPDATE, Pending, edit_needed, file_gone, phone_key, still_needed,
    toggled, wanted,
)
from myeasymp3toiphone.phone_library import DEVICE_ABSENT, DEVICE_SAME, DEVICE_STALE
from myeasymp3toiphone.tags import TrackTags


class _Phone:
    def __init__(self, pid, **tags):
        self.pid = pid
        self.tags = TrackTags(**tags)


def test_toggle_rules():
    assert toggled(DEVICE_ABSENT, False, "", True) == SEND
    assert toggled(DEVICE_ABSENT, False, SEND, False) == ""              # annulla l'invio
    assert toggled(DEVICE_SAME, True, "", False) == REMOVE                # collegato: si toglie
    assert toggled(DEVICE_SAME, False, "", False) == ""                   # solo per i tag: mai
    assert toggled(DEVICE_STALE, False, UPDATE, False) == UPDATE
    assert toggled(DEVICE_SAME, True, REMOVE, True) == ""                 # annulla il "togli"
    assert toggled(DEVICE_STALE, True, UPDATE, True) == UPDATE
    assert toggled(DEVICE_STALE, True, REPLACE, True) == REPLACE          # Ricopia resta
    assert wanted(DEVICE_ABSENT, SEND) and not wanted(DEVICE_SAME, REMOVE) and wanted(DEVICE_STALE, "")
    assert not wanted(DEVICE_SAME, DELETE) and wanted(DEVICE_SAME, REPLACE)
    assert not still_needed(DEVICE_SAME, SEND) and still_needed(DEVICE_SAME, REMOVE)
    assert not still_needed(DEVICE_SAME, UPDATE) and still_needed(DEVICE_STALE, UPDATE)


def test_one_entry_per_file_with_the_phone_index(tmp_path):
    """L'indice delle voci dell'iPhone (per non scorrere tutta la coda a ogni brano) resta giusto: una voce nuova per
    lo stesso file toglie quella vecchia, nei due versi."""
    first, second = Path("C:/musica/a.mp3"), Path("C:/musica/b.mp3")
    pending = Pending(tmp_path)
    pending.set_phone(1, REPLACE, first)
    assert pending.get(first) == REPLACE
    pending.set(first, SEND)                                             # la voce del brano dell'iPhone esce
    assert pending.get(first) == SEND and pending.get_phone(1) == "" and pending.total() == 1
    pending.set_phone(2, UPDATE, first)                                  # e la voce del file esce
    assert pending.get(first) == UPDATE and pending.total() == 1
    pending.set_phone(3, DELETE, second)
    pending.set_phone(2, REPLACE, second)                                # stesso file: la 3 esce
    assert pending.get_phone(3) == "" and pending.get(second) == REPLACE and pending.get(first) == ""
    for index in range(2000):
        pending.set(Path(f"C:/musica/{index}.mp3"), SEND)
    assert pending.total() == 2001 and pending.get(second) == REPLACE


def test_saved_and_reconciled(tmp_path):
    tracks = [Track(path=Path(f"C:/musica/{name}.mp3"), tags=TrackTags(title=name)) for name in ("a", "b", "c")]
    pending = Pending(tmp_path)
    pending.set(tracks[0].path, SEND)
    pending.set(tracks[1].path, REMOVE)
    pending.set(Path("D:/altro/x.mp3"), UPDATE)                          # non nella cartella aperta
    pending.save()
    again = Pending(tmp_path)
    counts = again.counts()
    assert (counts[SEND], counts[REMOVE], counts[UPDATE], again.total()) == (1, 1, 1, 3)
    assert again.get(tracks[0].path) == SEND
    statuses = {"a": DEVICE_SAME, "b": DEVICE_SAME, "c": DEVICE_ABSENT}   # "a" inviato; "b" non ancora tolto
    assert again.reconcile(tracks, lambda track: statuses[track.tags.title]) == 1
    assert again.get(tracks[0].path) == "" and again.get(tracks[1].path) == REMOVE
    assert again.get(Path("D:/altro/x.mp3")) == UPDATE
    (tmp_path / PENDING_FILE).write_text("non json", encoding="utf-8")
    assert Pending(tmp_path).total() == 0


def test_entries_of_missing_files_are_dropped(tmp_path):
    """Una voce per un file del PC spostato o rinominato non partirebbe mai ("1 in attesa" con Applica spento): si
    toglie. Restano le voci senza file (Elimina, Cambia i tag) e quelle di un disco non collegato."""
    here = tmp_path / "a.mp3"
    here.write_bytes(b"x")
    moved = tmp_path / "spostato" / "b.mp3"
    pending = Pending(tmp_path)
    pending.set(here, SEND)
    pending.set(moved, SEND)
    pending.set_phone(1, REPLACE, tmp_path / "c.mp3")                    # sparito anche lui
    pending.set_phone(2, DELETE)
    pending.set_phone(3, EDIT, values={"title": "x"})
    assert pending.drop_missing_files() == 2
    assert pending.get(here) == SEND and pending.get(moved) == ""
    assert pending.get_phone(1) == "" and pending.get_phone(2) == DELETE and pending.get_phone(3, True) == EDIT
    pending.set(moved, SEND)
    assert pending.drop_missing_files(lambda path: False) == 0 and pending.total() == 4   # disco scollegato: resta
    assert file_gone(moved) and not file_gone(here)


def test_old_format_is_read(tmp_path):
    old = {"version": 1, "items": {"c:\\musica\\a.mp3": SEND, "c:\\musica\\b.mp3": "boh"}}
    (tmp_path / PENDING_FILE).write_text(json.dumps(old), encoding="utf-8")
    pending = Pending(tmp_path)
    assert pending.total() == 1 and pending.get(Path("C:/musica/a.mp3")) == SEND


def test_invalid_edit_is_skipped_as_a_unit(tmp_path):
    queue = Pending(tmp_path)
    for number, values in enumerate(({"year": "20xx", "genre": "Pop"}, {"year": -1}, {"title": 12},
                                     {"disc_number": True}, {"compilation": "no"}, {"track_number": 10000}), 1):
        queue.set_phone(number, EDIT, values=values)
    queue.set_phone(7, EDIT, values={"year": 2001})
    queue.save()
    loaded = Pending(tmp_path)
    assert loaded.invalid == 6 and loaded.total() == 1
    assert loaded.reconcile_phone([_Phone(7, year="2001")], None) == 1


def test_ringtone_on_disconnected_drive(tmp_path, monkeypatch):
    from myeasymp3toiphone import pending
    path = tmp_path / "Squillo.m4r"
    queue = Pending(tmp_path)
    queue.set_ringtone(path, pending.RING_SEND)
    monkeypatch.setattr(pending, "file_gone", lambda path: False)
    assert queue.reconcile_ringtones(lambda path: True) == 0
    path.touch()
    assert queue.reconcile_ringtones(lambda path: False) == 0 and queue.total() == 1
    assert queue.reconcile_ringtones(lambda path: True) == 1


def test_two_albums_same_folder(tmp_path):
    from myeasymp3toiphone.pending import album_key
    queue = Pending(tmp_path)
    for name in ("Uno", "Due"):
        key = album_key(tmp_path, ".mp3", ("Gruppo", name))
        queue.set_album(key, [tmp_path / (name + ".mp3")], [5], name)
    queue.save()
    loaded = Pending(tmp_path)
    assert loaded.total() == 2 and loaded.remove([key]) == 1
    assert loaded.entries()[0][1]["name"] == "Uno"


def test_phone_entries_one_action_per_song(tmp_path):
    pending = Pending(tmp_path)
    song = Path("C:/musica/a.mp3")
    pending.set(song, UPDATE)                                             # dalla scheda PC
    pending.set_phone(7, REPLACE, song)                                   # dalla scheda iPhone: prende il posto
    assert pending.total() == 1 and pending.get(song) == REPLACE and pending.get_phone(7) == REPLACE
    pending.set(song, SEND)                                               # di nuovo per file: la voce iPhone va via
    assert pending.get_phone(7) == "" and pending.get(song) == SEND
    pending.set_phone(8, EDIT, values={"genre": "Rock"})
    pending.set_phone(8, EDIT, values={"year": 1999})                    # i valori si sommano
    assert pending.items[phone_key(8)]["values"] == {"genre": "Rock", "year": 1999}
    assert pending.get_phone(8) == "" and pending.get_phone(8, include_edit=True) == EDIT
    pending.set_phone(9, DELETE)
    pending.save()
    again = Pending(tmp_path)
    assert again.entries() == pending.entries()
    assert again.remove([phone_key(9), "pid:inesistente"]) == 1 and again.total() == 2


def test_phone_entries_reconciled(tmp_path):
    pending = Pending(tmp_path)
    pending.set_phone(1, DELETE)                                          # c'è ancora: resta
    pending.set_phone(2, DELETE)                                          # non c'è più: fatto
    pending.set_phone(3, EDIT, values={"genre": "Rock", "year": 2001})   # già così: fatto
    pending.set_phone(4, EDIT, values={"genre": "Jazz"})                 # ancora diverso: resta
    pending.set_phone(5, UPDATE, Path("C:/musica/e.mp3"))                 # update_needed decide
    phone = [_Phone(1), _Phone(3, genre="Rock", year="2001"), _Phone(4, genre="Pop"), _Phone(5)]
    assert edit_needed(phone[2], {"genre": "Jazz"}) and not edit_needed(phone[1], {"year": 2001})
    assert pending.reconcile_phone(phone, lambda item, path: False) == 3
    assert sorted(pending.items) == [phone_key(1), phone_key(4)]


def test_replace_leaves_the_queue_once_the_file_was_sent(tmp_path):
    """Una Ricopia esce dalla coda quando il registro mostra il file mandato all'iPhone dopo che è entrata in coda;
    una voce senza ora (versioni precedenti) vale da sempre. Prima restava e un altro Applica mandava un'altra copia."""
    pending = Pending(tmp_path)
    song = Path("C:/musica/a.mp3")
    pending.set(song, REPLACE)
    queued_at = pending.items[next(iter(pending.items))]["at"]
    pending.items["file:vecchia"] = {"action": REPLACE}                  # senza ora: una versione precedente
    sent = {}
    assert pending.reconcile_sent(lambda key, since: sent.get(key, "") >= since and key in sent) == 0
    sent["vecchia"] = "2026-01-01 10:00:00"                             # mandata: anche prima, vale
    sent[path_key(song)] = "2000-01-01 00:00:00"                         # mandata PRIMA di entrare in coda: no
    assert pending.reconcile_sent(lambda key, since: key in sent and sent[key] >= since) == 1
    assert pending.get(song) == REPLACE
    sent[path_key(song)] = queued_at                                     # mandata dopo: fatta
    assert pending.reconcile_sent(lambda key, since: key in sent and sent[key] >= since) == 1
    assert pending.total() == 0


def test_whole_album_entry(tmp_path):
    """Ricopia l'album intero: una voce per la copia dell'album; i suoi file contano come in attesa, una voce nuova
    per uno dei file la toglie, si rilegge uguale e se un file non c'è più esce dalla coda."""
    from myeasymp3toiphone.pending import ALBUM, album_key
    files = [tmp_path / "Disco" / "01.mp3", tmp_path / "Disco" / "02.mp3"]
    files[0].parent.mkdir()
    for path in files:
        path.write_bytes(b"x")
    pending = Pending(tmp_path)
    pending.set(files[0], REPLACE)
    key = album_key(files[0].parent, ".MP3")
    pending.set_album(key, files, [7, 7, 0], "Gruppo — Disco", [99])
    assert pending.total() == 1 and pending.get(files[0]) == ALBUM and pending.get(files[1]) == ALBUM
    assert pending.items[key]["albums"] == [7] and pending.items[key]["tracks"] == [99]
    pending.save()
    again = Pending(tmp_path)
    assert again.items == pending.items and again.counts()[ALBUM] == 1
    assert again.drop_missing_files() == 0
    files[1].unlink()
    assert again.drop_missing_files() == 1 and again.total() == 0
    pending.set(files[0], SEND)                                          # un file solo: l'album esce
    assert pending.get(files[0]) == SEND and key not in pending.items
