# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le azioni sull'iPhone in attesa: tutto ciò che scrive sull'iPhone non parte subito, va qui; *Applica* le mostra in
una finestra (ognuna si può togliere) e le fa tutte insieme quando l'iPhone è connesso.

Due specie di voci, salvate nella cartella dati (iphone_in_attesa.json):

- per un **file del PC** (chiave "file:" + overlay.path_key): Copia da PC a iPhone (SEND), la spunta tolta (REMOVE),
  Usa i tag da PC a iPhone (UPDATE), Ricopia da PC a iPhone (REPLACE). Valgono per i brani delle cartelle aperte:
  il brano dell'iPhone si ritrova con il registro della provenienza al momento di Applica. Le spunte della colonna
  iPhone (scheda PC) scrivono queste: una spunta tolta toglie dall'iPhone solo un brano collegato dal registro;
- per un **brano dell'iPhone** (chiave "pid:" + il suo identificativo): Elimina dall'iPhone (DELETE), Cambia i tag
  (EDIT, con i valori), Ricopia e Usa i tag scelti nella scheda iPhone (REPLACE, UPDATE, con il file del PC in
  "path"). Valgono anche per un file del PC fuori dalle cartelle aperte.

- per le **suonerie**: Invia come suoneria da PC a iPhone (RING_SEND, chiave "suoneria:" + overlay.path_key del .m4r,
  con il file in "path") ed Elimina la suoneria dall'iPhone (RING_DELETE, chiave "suoneria_iphone:" + il nome del file
  sull'iPhone, con "path", "pid" e "name"). Una versione precedente del programma le salta (e salvando le perde).

- per le **playlist vuote** messe da un computer (Controlli dell'iPhone, I5): Elimina la playlist dall'iPhone
  (PLAYLIST_DELETE, chiave "playlist:" + il suo sync_id, con "sync_id" e "name"). Anche queste una versione
  precedente le salta.

- per **Ricopia l'album intero da PC a iPhone** (scheda PC): una voce per copia dell'album (ALBUM, chiave
  "album_intero:" + la cartella dell'album e il formato), con i file del PC ("paths"), le righe dell'album sull'iPhone
  da togliere ("albums": album_sync_id), i brani da togliere che stanno in altre righe ("tracks": sync_id) e il nome.
  Ad Applica: si tolgono tutti quei brani, si aspetta che l'album sparisca e si reinviano tutti i file. I file della voce contano come in attesa (get). Anche
  queste una versione precedente le salta.

Un brano ha al massimo un'azione (Cambia i tag a parte): una nuova voce per lo stesso file toglie quella vecchia.
Dopo ogni lettura dell'iPhone quelle già fatte, o non più possibili, si tolgono da sole (reconcile,
reconcile_phone, reconcile_playlists; drop_missing_files per i file del PC che non ci sono più). La versione 1 del
file (solo voci per file) si legge ancora."""

from __future__ import annotations

import json
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from .config import UnreadableData, read_json, write_json
from .overlay import path_key
from .phone_library import DEVICE_ABSENT, DEVICE_STALE

PENDING_FILE = "iphone_in_attesa.json"
PENDING_VERSION = 2
OLD_VERSION = 1
SEND = "invia"
REMOVE = "togli"
UPDATE = "aggiorna"
REPLACE = "ricopia"
DELETE = "elimina"
EDIT = "cambia_tag"
RING_SEND = "suoneria_invia"
RING_DELETE = "suoneria_elimina"
PLAYLIST_DELETE = "playlist_elimina"
ALBUM = "album_intero"
FILE_ACTIONS = (SEND, REMOVE, UPDATE, REPLACE)
PHONE_ACTIONS = (DELETE, EDIT, UPDATE, REPLACE)
RING_ACTIONS = (RING_SEND, RING_DELETE)
ACTIONS = (SEND, REMOVE, UPDATE, REPLACE, DELETE, EDIT, RING_SEND, RING_DELETE, PLAYLIST_DELETE, ALBUM)
FILE_PREFIX = "file:"
PHONE_PREFIX = "pid:"
RING_PREFIX = "suoneria:"
RING_PHONE_PREFIX = "suoneria_iphone:"
PLAYLIST_PREFIX = "playlist:"
ALBUM_PREFIX = "album_intero:"
EDIT_FIELDS = ("title", "album", "genre", "year", "track_number", "disc_number", "compilation")
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"     # "at": quando la voce è entrata in coda (come le date del registro)
active_queue: ContextVar[Pending | None] = ContextVar("active_queue", default=None)


def _now() -> str:
    result = time.strftime(TIME_FORMAT)
    return result


def _numbers(values) -> list:
    """Gli identificativi (interi diversi da 0) di una lista letta dal file; [] se non è una lista."""
    result = []
    if isinstance(values, list):
        for value in values:
            if isinstance(value, int) and not isinstance(value, bool) and value:
                result.append(value)
    return result


def album_key(folder, suffix: str, album: tuple = ()) -> str:
    """Le vecchie chiavi senza artista e album restano leggibili."""
    result = ALBUM_PREFIX + path_key(folder) + "|" + suffix.lower()
    if album:
        result += "|" + json.dumps(album, ensure_ascii=False)
    return result


def file_gone(path) -> bool:
    """Il file del PC non c'è più, ma il suo disco sì: spostato, rinominato o cancellato (un disco esterno scollegato
    o una cartella di rete che non risponde non contano: lì il file potrebbe ancora esserci)."""
    target = Path(path)
    try:
        result = bool(target.anchor) and Path(target.anchor).exists() and not target.is_file()
    except OSError:
        result = False
    return result


def wanted(status: str, action: str) -> bool:
    """La spunta: il brano sarà sull'iPhone dopo Applica?"""
    if action in (SEND, ALBUM):
        result = True
    elif action in (REMOVE, DELETE):
        result = False
    else:
        result = status != DEVICE_ABSENT
    return result


def toggled(status: str, linked: bool, action: str, checked: bool) -> str:
    """L'azione in attesa dopo aver messo (checked) o tolto la spunta. linked: il brano dell'iPhone viene da questo
    file (registro), l'unico caso in cui togliere la spunta lo toglie dall'iPhone."""
    present = status != DEVICE_ABSENT
    if checked and present:
        result = action if action in (UPDATE, REPLACE) else ""   # annulla un "togli"; Usa i tag e Ricopia restano
    elif checked:
        result = SEND
    elif not present:
        result = ""                                        # annulla un "invia"
    elif linked:
        result = REMOVE
    else:
        result = action                                    # abbinato solo per i tag: non si toglie
    return result


def still_needed(status: str, action: str) -> bool:
    """Un'azione in attesa per un file del PC che non è ancora fatta (dopo una lettura dell'iPhone)."""
    if action == SEND:
        result = status == DEVICE_ABSENT
    elif action in (REMOVE, DELETE, REPLACE):
        result = status != DEVICE_ABSENT
    elif action == UPDATE:
        result = status == DEVICE_STALE
    else:
        result = False
    return result


def _same_value(name: str, current, value) -> bool:
    """Un valore di Cambia i tag è già quello del brano dell'iPhone (anno e numeri come numeri, 0 = vuoto)."""
    if name == "compilation":
        result = bool(current) == bool(value)
    elif name in ("year", "track_number", "disc_number"):
        digits = str(current or "").strip()[:4]
        result = (int(digits) if digits.isascii() and digits.isdigit() else 0) == int(value or 0)
    else:
        result = str(current or "").strip() == str(value or "").strip()
    return result


def edit_needed(phone_track, values: dict) -> bool:
    """Cambia i tag: almeno un valore è ancora diverso da quello del brano dell'iPhone."""
    result = False
    for name, value in values.items():
        if not _same_value(name, getattr(phone_track.tags, name, None), value):
            result = True
    return result


@dataclass
class Job:
    """Un'azione in attesa pronta per Applica: la chiave (per toglierla), l'azione, il brano del PC e/o
    dell'iPhone, i valori di Cambia i tag."""
    key: str
    action: str
    track: object = None
    phone: object = None
    values: dict = field(default_factory=dict)


def file_key(path) -> str:
    result = FILE_PREFIX + path_key(path)
    return result


def phone_key(pid) -> str:
    result = PHONE_PREFIX + str(pid)
    return result


def key_pid(key: str):
    """Il pid di una chiave "pid:…" (None per le altre)."""
    result = None
    if key.startswith(PHONE_PREFIX):
        text = key[len(PHONE_PREFIX):]
        digits = text.removeprefix("-")
        if digits.isascii() and digits.isdigit() and len(digits) <= 20:
            result = int(text)
    return result


def _valid_edit(values) -> bool:
    valid = isinstance(values, dict) and bool(values)
    if valid:
        for name, value in values.items():
            if name in ("year", "track_number", "disc_number"):
                good = type(value) is int and 0 <= value <= 9999
            elif name == "compilation":
                good = isinstance(value, bool)
            else:
                good = name in EDIT_FIELDS and isinstance(value, str) and bool(value.strip())
            valid = valid and good
    return valid


class Pending:
    """{chiave: {"action": …, "path": il file del PC (voci "pid:"), "values": {…}}} salvato nella cartella dati."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.device_id = ""
        self.device_name = ""         # il nome dell'iPhone della coda, da mostrare quando non è collegato
        self.invalid = 0
        self.recovery = {}
        self.needs_refresh = False
        self.items = {}
        self._version = 0             # cresce a ogni cambio delle voci (la cache di _phone_paths)
        self._paths_cache = None
        data = read_json(home / PENDING_FILE, protected=True)
        if data is not None and (not isinstance(data.get("items"), dict)
                                 or data.get("version") not in (OLD_VERSION, PENDING_VERSION)
                                 or not isinstance(data.get("recovery", {}), dict)
                                 or not isinstance(data.get("device_id", ""), str)):
            raise UnreadableData(home / PENDING_FILE)
        if isinstance(data, dict) and isinstance(data.get("items"), dict):
            if isinstance(data.get("device_id"), str):
                self.device_id = data["device_id"]
            if isinstance(data.get("device_name"), str):
                self.device_name = data["device_name"]
            self.needs_refresh = data.get("needs_refresh") is True
            recovery = data.get("recovery")
            if isinstance(recovery, dict):
                for path, record in recovery.items():
                    if (path and isinstance(record, dict) and type(record.get("old")) is int
                            and type(record.get("new")) is int and type(record.get("sent")) is bool):
                        self.recovery[path] = record
                    else:
                        raise UnreadableData(home / PENDING_FILE)
            if data.get("version") == OLD_VERSION:
                for key, action in data["items"].items():
                    if action in (SEND, REMOVE, UPDATE):
                        self.items[FILE_PREFIX + str(key)] = {"action": action}
            elif data.get("version") == PENDING_VERSION:
                for key, entry in data["items"].items():
                    self._load_entry(str(key), entry)
                    if key not in self.items:
                        self.invalid += 1
                if self.invalid:
                    logging.getLogger(__name__).warning("Voci della coda non valide: %d", self.invalid)

    def _load_entry(self, key: str, entry) -> None:
        if isinstance(entry, dict):
            action = entry.get("action")
            good_file = key.startswith(FILE_PREFIX) and action in FILE_ACTIONS
            good_phone = key_pid(key) is not None and action in PHONE_ACTIONS
            good_ring = ((key.startswith(RING_PREFIX) and action == RING_SEND) or
                         (key.startswith(RING_PHONE_PREFIX) and action == RING_DELETE))
            good_playlist = (key.startswith(PLAYLIST_PREFIX) and action == PLAYLIST_DELETE and
                             isinstance(entry.get("sync_id"), int) and entry["sync_id"] != 0)
            good_album = (key.startswith(ALBUM_PREFIX) and action == ALBUM and isinstance(entry.get("paths"), list)
                          and bool(entry["paths"]))
            if good_ring:
                self._load_ring_entry(key, entry)
            elif good_album:
                paths = []
                for path in entry["paths"]:
                    if isinstance(path, str) and path:
                        paths.append(path)
                kept = {"action": ALBUM, "paths": paths, "albums": _numbers(entry.get("albums")),
                        "tracks": _numbers(entry.get("tracks")), "name": str(entry.get("name") or "")}
                if isinstance(entry.get("at"), str):
                    kept["at"] = entry["at"]
                if (len(paths) == len(entry["paths"]) and isinstance(entry.get("albums"), list)
                        and isinstance(entry.get("tracks", []), list)
                        and len(kept["albums"]) == len(entry["albums"])
                        and len(kept["tracks"]) == len(entry.get("tracks", []))):
                    self.items[key] = kept
            elif good_playlist:
                kept = {"action": action, "sync_id": entry["sync_id"], "name": str(entry.get("name") or "")}
                if isinstance(entry.get("at"), str):
                    kept["at"] = entry["at"]
                self.items[key] = kept
            elif good_file or good_phone:
                kept = {"action": action}
                if isinstance(entry.get("path"), str) and entry["path"]:
                    kept["path"] = entry["path"]
                if isinstance(entry.get("at"), str):
                    kept["at"] = entry["at"]
                if action == EDIT and _valid_edit(entry.get("values")):
                    kept["values"] = entry["values"]
                if action != EDIT or kept.get("values"):
                    self.items[key] = kept

    def _load_ring_entry(self, key: str, entry: dict) -> None:
        """Una voce delle suonerie: serve il percorso (e per l'eliminazione il pid dell'iPhone)."""
        path = entry.get("path")
        pid = entry.get("pid")
        if isinstance(path, str) and path and (entry["action"] == RING_SEND or isinstance(pid, int)):
            kept = {"action": entry["action"], "path": path}
            if entry["action"] == RING_DELETE:
                kept["pid"] = pid
                kept["name"] = str(entry.get("name") or "")
            if isinstance(entry.get("at"), str):
                kept["at"] = entry["at"]
            self.items[key] = kept

    # ------------------------------------------------------------------ per file del PC

    def get(self, path) -> str:
        """L'azione in attesa per un file del PC: la sua voce, o quella di un brano dell'iPhone che viene da lui."""
        key = path_key(path)
        entry = self.items.get(FILE_PREFIX + key)
        if entry is not None:
            result = entry["action"]
        else:
            result = self._phone_paths().get(key, "")
        return result

    def _phone_paths(self) -> dict:
        """{path_key del file del PC: azione} delle voci per brano dell'iPhone (Cambia i tag no)."""
        result = self._phone_index()[0]
        return result

    def _phone_index(self) -> tuple:
        """({path_key: azione}, {path_key: [chiavi delle voci]}) delle voci per brano dell'iPhone con un file del PC
        (Cambia i tag no), rifatto solo quando cambiano le voci dell'iPhone: get() si chiama per ogni brano mostrato e
        set() per ogni brano messo in coda (una Copia di migliaia di brani)."""
        if self._paths_cache is None or self._paths_cache[0] != self._version:
            paths = {}
            keys = {}
            for item_key, item in self.items.items():
                if item["action"] != EDIT and item_key.startswith(PHONE_PREFIX) and item.get("path"):
                    file_key = path_key(item["path"])
                    paths[file_key] = item["action"]
                    keys.setdefault(file_key, []).append(item_key)
                elif item_key.startswith(ALBUM_PREFIX):       # i file di Ricopia l'album intero
                    for path in item["paths"]:
                        file_key = path_key(path)
                        paths[file_key] = ALBUM
                        keys.setdefault(file_key, []).append(item_key)
            self._paths_cache = (self._version, (paths, keys))
        result = self._paths_cache[1]
        return result

    def set(self, path, action: str) -> None:
        """La voce di un file del PC ("" la toglie); toglie le altre azioni sullo stesso file (Cambia i tag a parte).
        Le voci dei file non entrano nell'indice dell'iPhone: _version cresce solo se se ne toglie una dell'iPhone."""
        key = path_key(path)
        self._drop_path(key)
        if action:
            self.items[FILE_PREFIX + key] = {"action": action, "at": _now()}

    def _drop_path(self, key: str) -> None:
        self.items.pop(FILE_PREFIX + key, None)
        phone_keys = list(self._phone_index()[1].get(key, []))
        for item_key in phone_keys:
            if self.items.pop(item_key, None) is not None:
                self._version += 1

    # ------------------------------------------------------------------ per brano dell'iPhone

    def get_phone(self, pid, include_edit: bool = False) -> str:
        entry = self.items.get(phone_key(pid))
        result = ""
        if entry is not None and (include_edit or entry["action"] != EDIT):
            result = entry["action"]
        return result

    def set_phone(self, pid, action: str, path=None, values: dict = None) -> None:
        """La voce di un brano dell'iPhone; path: il suo file del PC (Ricopia, Usa i tag), le cui altre voci si
        tolgono. Cambia i tag (EDIT) unisce i valori nuovi a quelli già in attesa."""
        key = phone_key(pid)
        if path and action != EDIT:
            self._drop_path(path_key(path))   # con l'indice prima che cambi (_version qui sotto)
        self._version += 1
        if action == EDIT:
            entry = self.items.get(key)
            merged = dict(entry.get("values", {})) if entry is not None and entry["action"] == EDIT else {}
            merged.update(values or {})
            self.items[key] = {"action": EDIT, "values": merged, "at": _now()}
        else:
            self.items.pop(key, None)
            entry = {"action": action, "at": _now()}
            if path:
                entry["path"] = str(path)
            self.items[key] = entry

    # ------------------------------------------------------------------ suonerie

    def ringtone_action(self, path) -> str:
        """L'azione in attesa per un .m4r del PC ("" se non c'è)."""
        entry = self.items.get(RING_PREFIX + path_key(path))
        result = entry["action"] if entry is not None else ""
        return result

    def set_ringtone(self, path, action: str) -> None:
        """Invia come suoneria (RING_SEND) un .m4r del PC; "" toglie la voce."""
        key = RING_PREFIX + path_key(path)
        self.items.pop(key, None)
        if action:
            self.items[key] = {"action": action, "path": str(path), "at": _now()}

    def phone_ringtone_action(self, file_name: str) -> str:
        entry = self.items.get(RING_PHONE_PREFIX + file_name.lower())
        result = entry["action"] if entry is not None else ""
        return result

    def set_phone_ringtone(self, ringtone, action: str) -> None:
        """Elimina dall'iPhone (RING_DELETE) una suoneria messa da un computer (phone_ringtones.PhoneRingtone); ""
        toglie la voce."""
        key = RING_PHONE_PREFIX + ringtone.file_name.lower()
        self.items.pop(key, None)
        if action:
            self.items[key] = {"action": action, "path": ringtone.path, "pid": int(ringtone.pid),
                               "name": ringtone.name, "at": _now()}

    def reconcile_ringtones(self, on_phone, phone_ringtones=None) -> int:
        """Toglie le azioni sulle suonerie già fatte o non più possibili: un .m4r da inviare che non c'è più o che
        sull'iPhone c'è già (on_phone(path) -> bool); con l'elenco dell'iPhone (phone_ringtones), una suoneria da
        togliere che lì non c'è più. Restituisce quante ne ha tolte."""
        present = None
        if phone_ringtones is not None:
            present = set()
            for ringtone in phone_ringtones:
                present.add(ringtone.file_name.lower())
        removed = 0
        for key in list(self.items):
            entry = self.items[key]
            drop = False
            if key.startswith(RING_PREFIX):
                path = Path(entry["path"])
                drop = file_gone(path) or (path.is_file() and on_phone(path))
            elif key.startswith(RING_PHONE_PREFIX) and present is not None:
                drop = key[len(RING_PHONE_PREFIX):] not in present
            if drop:
                del self.items[key]
                removed += 1
        return removed

    # ------------------------------------------------------------------ album interi

    def set_album(self, key: str, paths: list, albums: list, name: str, tracks: list = ()) -> None:
        """Ricopia l'album intero da PC a iPhone (ALBUM): key (album_key()), i file del PC da inviare, gli
        album_sync_id delle righe dell'album sull'iPhone da togliere prima e i sync_id dei brani da togliere che
        stanno in altre righe. Le altre azioni sugli stessi file si tolgono (un file ha un'azione sola)."""
        for path in paths:
            self._drop_path(path_key(path))
        self._version += 1
        self.items.pop(key, None)
        stored = []
        for path in paths:
            stored.append(str(path))
        numbers = []
        for album in albums:
            if album and int(album) not in numbers:
                numbers.append(int(album))
        singles = []
        for sync_id in tracks:
            if sync_id and int(sync_id) not in singles:
                singles.append(int(sync_id))
        self.items[key] = {"action": ALBUM, "paths": stored, "albums": numbers, "tracks": singles, "name": name,
                           "at": _now()}

    # ------------------------------------------------------------------ playlist vuote

    def set_playlist(self, playlist, action: str) -> None:
        """Elimina dall'iPhone (PLAYLIST_DELETE) una playlist vuota messa da un computer (phone_library.PhonePlaylist);
        "" toglie la voce."""
        key = PLAYLIST_PREFIX + str(playlist.sync_id)
        self.items.pop(key, None)
        if action:
            self.items[key] = {"action": action, "sync_id": int(playlist.sync_id), "name": playlist.name,
                               "at": _now()}

    def playlist_action(self, sync_id) -> str:
        entry = self.items.get(PLAYLIST_PREFIX + str(sync_id))
        result = entry["action"] if entry is not None else ""
        return result

    def reconcile_playlists(self, playlists) -> int:
        """Dopo una lettura dell'iPhone con le playlist (PhonePlaylist; None: non lette, non si tocca niente): toglie
        le voci delle playlist che non ci sono più (già cancellate) e di quelle che non sono più vuote (non si cancella
        mai una playlist con dei brani). Restituisce quante ne ha tolte."""
        removed = 0
        if playlists is not None:
            empty = set()
            for playlist in playlists:
                if playlist.from_computer and playlist.count == 0:
                    empty.add(int(playlist.sync_id))
            for key in list(self.items):
                if key.startswith(PLAYLIST_PREFIX) and self.items[key]["sync_id"] not in empty:
                    del self.items[key]
                    removed += 1
        return removed

    # ------------------------------------------------------------------ insieme

    def remove(self, keys) -> int:
        removed = 0
        self._version += 1
        forgotten = set()
        for key in keys:
            entry = self.items.pop(key, None)
            if entry is not None:
                removed += 1
                if self.recovery:
                    if key.startswith(FILE_PREFIX):
                        forgotten.add(key[len(FILE_PREFIX):])
                    elif entry["action"] == ALBUM:
                        forgotten.update(path_key(path) for path in entry["paths"])
                    elif entry.get("path"):
                        forgotten.add(path_key(entry["path"]))
        if forgotten:
            self.recovery = {path: info for path, info in self.recovery.items() if path_key(path) not in forgotten}
        return removed

    def entries(self) -> list:
        result = list(self.items.items())
        return result

    def counts(self) -> dict:
        result = {}
        for action in ACTIONS:
            result[action] = 0
        for entry in self.items.values():
            result[entry["action"]] += 1
        return result

    def total(self) -> int:
        result = len(self.items)
        return result

    def clear(self) -> None:
        self.items = {}
        self.recovery.clear()
        self._version += 1

    def checkpoint(self, items: list, sent: bool = False) -> None:
        """Nel thread di Applica, prima di togliere i vecchi brani e a cavallo di ogni gruppo di invii."""
        for item in items:
            self.recovery[str(item.track.path)] = {"old": item.replaces, "new": item.sent_as, "sent": sent}
        self.needs_refresh = True
        self.save()

    def recover(self, tracks: list) -> None:
        """Solo su un elenco fresco del dispositivo previsto. Nessuna scrittura sul telefono."""
        present = {item.sync_id: item for item in tracks if item.sync_id}
        for path, record in self.recovery.items():
            old = present.get(record["old"])
            if record["sent"] or record["new"] in present:
                self.set(path, "")
            elif old is not None:
                self.set_phone(old.pid, REPLACE, path)
            else:
                self.set(path, SEND)
        self.recovery.clear()
        self.needs_refresh = False
        self.save()

    def finish(self, keys: list, report) -> None:
        """Esito certo: una sola scrittura per azioni riuscite e recuperi, prima di rileggere l'iPhone."""
        self.remove(keys)
        self.remove(report.partial_albums)
        for track in report.lost_tracks:
            self.set(track.path, SEND)
        for phone, track in report.retry_pairs:
            if track is None:
                self.set_phone(phone.pid, DELETE)
            else:
                self.set_phone(phone.pid, REPLACE, track.path)
        self.recovery.clear()
        self.needs_refresh = True
        self.save()

    def reconcile(self, tracks: list, status_of) -> int:
        """Toglie le azioni già fatte o non più possibili per i file del PC tra i brani (status_of(track) -> stato); i
        file che non sono tra i brani (un'altra cartella aperta) restano. Restituisce quante ne ha tolte."""
        removed = 0
        self._version += 1
        for track in tracks:
            key = FILE_PREFIX + path_key(track.path)
            entry = self.items.get(key)
            if entry is not None and not still_needed(status_of(track), entry["action"]):
                del self.items[key]
                removed += 1
        return removed

    def drop_missing_files(self, gone=None) -> int:
        """Toglie le voci che non potranno mai partire perché il loro file del PC non c'è più (spostato, rinominato,
        nel Cestino): tutte quelle per file e, per un brano dell'iPhone, Ricopia e Usa i tag. Senza questo una voce
        così restava in coda per sempre ("1 in attesa" con Applica spento). gone(percorso) -> bool (di serie
        file_gone: un file di un disco non collegato non è sparito). Restituisce quante ne ha tolte."""
        check = gone if gone is not None else file_gone
        removed = 0
        self._version += 1
        for key in list(self.items):
            entry = self.items[key]
            gone = False
            if key.startswith(FILE_PREFIX):
                gone = check(key[len(FILE_PREFIX):])
            elif key_pid(key) is not None and entry["action"] in (UPDATE, REPLACE) and entry.get("path"):
                gone = check(entry["path"])
            elif key.startswith(ALBUM_PREFIX):
                for path in entry["paths"]:            # un file dell'album spostato: l'album va rifatto da lì
                    gone = gone or check(path)
            if gone:
                del self.items[key]
                removed += 1
        return removed

    def reconcile_phone(self, phone_tracks: list, update_needed) -> int:
        """Dopo una lettura dell'iPhone: toglie le voci dei brani che non ci sono più (eliminati, ricopiati: il brano
        nuovo ha un altro identificativo), quelle di Cambia i tag già fatte e quelle di Usa i tag senza più differenze
        (update_needed(PhoneTrack, path) -> bool). Restituisce quante ne ha tolte."""
        by_pid = {}
        for item in phone_tracks:
            by_pid[item.pid] = item
        removed = 0
        self._version += 1
        for key in list(self.items):
            pid = key_pid(key)
            if pid is not None:
                entry = self.items[key]
                phone_track = by_pid.get(pid)
                if phone_track is None:
                    keep = False
                elif entry["action"] == EDIT:
                    keep = edit_needed(phone_track, entry.get("values", {}))
                elif entry["action"] == UPDATE:
                    keep = update_needed(phone_track, entry.get("path", ""))
                else:
                    keep = True
                if not keep:
                    del self.items[key]
                    removed += 1
        return removed

    def reconcile_sent(self, sent_since) -> int:
        """Toglie le Ricopia già fatte: sent_since(chiave del file, ora) dice se quel file è stato mandato
        all'iPhone da quell'ora in poi (registro della provenienza). Una voce senza ora (versioni precedenti) vale da
        sempre. Restituisce quante ne ha tolte."""
        removed = 0
        self._version += 1
        for key in list(self.items):
            entry = self.items[key]
            if entry["action"] == REPLACE:
                if key.startswith(FILE_PREFIX):
                    target = key[len(FILE_PREFIX):]
                else:
                    target = path_key(entry["path"]) if entry.get("path") else ""
                if target and sent_since(target, entry.get("at", "")):
                    del self.items[key]
                    removed += 1
        return removed

    def save(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        write_json(self.home / PENDING_FILE, {"version": PENDING_VERSION, "device_id": self.device_id,
                                              "device_name": self.device_name,
                                              "needs_refresh": self.needs_refresh, "recovery": self.recovery,
                                              "items": self.items})
