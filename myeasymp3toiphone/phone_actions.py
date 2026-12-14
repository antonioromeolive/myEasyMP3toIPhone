# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le azioni sull'app Musica dell'iPhone che la finestra offre: invia dal PC, rimpiazza con la versione del PC,
elimina, cambia i tag. Ogni azione è fatta di sessioni phone_sync.run_session, a gruppi; prima di ogni sessione si
scarica una copia fresca del database del telefono (identità, ancora, album e artisti già presenti).

I file del PC non si toccano: si invia una copia temporanea con le modifiche in sospeso (tags.prepare_copy).
Tutte le funzioni pubbliche sono bloccanti: vanno chiamate da un thread di lavoro."""

from __future__ import annotations

import asyncio

import logging
import random
import secrets
import shutil
import socket
import sqlite3
import string
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from . import iphone, phone_sync, provenance
from .library import UNKNOWN_ALBUM, UNKNOWN_ARTIST, is_cancelled, phone_group_key
from .phone_library import spelling_differences
from .pending import active_queue
from .phone_sync import PhoneSyncError
from .scan import VARIOUS_ARTISTS
from .tags import TagError, prepare_copy, read_cover

log = logging.getLogger(__name__)

BATCH_INSERTS = 25        # brani nuovi per sessione: l'audio di ognuno si carica mentre la sessione è aperta
RECHECK_DELETE_SECONDS = 3   # un brano da eliminare che il database non mostra: si guarda di nuovo dopo
BATCH_CHANGES = 400       # modifiche o eliminazioni per sessione (un file ne tiene al massimo 500)
VERIFY_TRIES = 6          # Ricopia: occhiate al database dell'iPhone per vedere sparito il brano (o l'album) tolto
VERIFY_SECONDS = 5        # tra un'occhiata e l'altra
DELETE_WAIT_NOTE = "L'iPhone toglie i file dei brani eliminati da solo, entro qualche minuto."

ProgressFn = Callable[[int, int, str], None]


@dataclass
class ActionReport:
    done: int = 0
    skipped: list = field(default_factory=list)   # (brano, motivo)
    errors: list = field(default_factory=list)    # (brano, messaggio)
    cancelled: bool = False
    sessions: int = 0
    sent_tracks: list = field(default_factory=list)    # i brani del PC copiati davvero (library.Track)
    done_sync_ids: list = field(default_factory=list)  # i brani dell'iPhone eliminati o cambiati davvero
    playlists_restored: list = field(default_factory=list)   # playlist rifatte con i brani rimpiazzati (nomi)
    done_keys: list = field(default_factory=list)   # le chiavi della coda delle azioni fatte (le suonerie)
    # Ricopia: i brani del PC il cui brano vecchio è stato tolto dall'iPhone ma la copia nuova non è partita
    # (library.Track): tornano in coda come Copia, così non si perdono
    lost_tracks: list = field(default_factory=list)
    retry_pairs: list = field(default_factory=list)  # vecchi brani ancora presenti dopo una Ricopia parziale
    partial_albums: dict = field(default_factory=dict)

    def add(self, other: "ActionReport") -> None:
        """Somma l'esito di un'altra azione (più azioni in un'operazione sola)."""
        self.done += other.done
        self.skipped += other.skipped
        self.errors += other.errors
        self.sent_tracks += other.sent_tracks
        self.done_sync_ids += other.done_sync_ids
        self.playlists_restored += other.playlists_restored
        self.done_keys += other.done_keys
        self.lost_tracks += other.lost_tracks
        self.retry_pairs += other.retry_pairs
        self.partial_albums.update(other.partial_albums)
        self.cancelled = self.cancelled or other.cancelled
        self.sessions += other.sessions

    def summary(self, verb: str) -> str:
        parts = [f"{self.done} brani {verb}"]
        if self.skipped:
            parts.append(f"{len(self.skipped)} saltati")
        if self.errors:
            parts.append(f"{len(self.errors)} non riusciti")
        if self.cancelled:
            parts.append("operazione annullata")
        result = ", ".join(parts)
        return result


def _now():
    result = datetime.now(timezone.utc).replace(tzinfo=None)
    return result


def _unsigned(value) -> int:
    result = int(value or 0) & 0xFFFFFFFFFFFFFFFF
    return result


class _Snapshot:
    """Una copia fresca del database dell'app Musica: quello che serve a preparare una sessione."""

    def __init__(self, folder: Path, identity, state) -> None:
        self.identity = identity
        self.state = state
        connection = sqlite3.connect(str(folder / "MediaLibrary.sqlitedb"))
        try:
            self.track_ids = self._ids(connection, "SELECT sync_id FROM item_store")
            self.album_ids = self._ids(connection, "SELECT sync_id FROM album")
            self.artist_ids = self._ids(connection, "SELECT sync_id FROM album_artist")
            # un sync_id che sull'iPhone hanno più righe (messo così da un altro programma: "Artisti Vari", e due
            # artisti con lo stesso numero, 2/12/2026) non si riusa: l'iPhone potrebbe attaccare il brano a una
            # qualsiasi di quelle righe. Senza, l'album o l'artista prende un numero nuovo (new_album_id,
            # new_artist_id)
            shared_artists = self._shared(connection, "SELECT sync_id FROM album_artist")
            shared_albums = self._shared(connection, "SELECT sync_id FROM album")
            self.artists = {}
            for name, sync_id in connection.execute("SELECT album_artist, sync_id FROM album_artist"):
                if name and sync_id and _unsigned(sync_id) not in shared_artists:
                    self.artists.setdefault(phone_group_key(str(name)), (_unsigned(sync_id), str(name)))
            self.albums = {}
            for album, artist, sync_id in connection.execute(
                    "SELECT a.album, aa.album_artist, a.sync_id FROM album a "
                    "LEFT JOIN album_artist aa ON aa.album_artist_pid = a.album_artist_pid"):
                if album and sync_id and _unsigned(sync_id) not in shared_albums:
                    key = (phone_group_key(str(album)), phone_group_key(str(artist or "")))
                    self.albums.setdefault(key, (_unsigned(sync_id), str(album)))
            self.folders = []
            for (path,) in connection.execute("SELECT path FROM base_location"):
                if str(path).startswith("iTunes_Control/Music/F"):
                    self.folders.append(str(path))
            self.locations = set()
            for (location,) in connection.execute("SELECT location FROM item_extra"):
                if location:
                    self.locations.add(str(location).upper())
            # i numeri delle copertine: un nuovo numero sta sopra a tutti quelli del telefono (rustunes, docs/04 §10)
            highest = 99
            for table in ("artwork_token", "artwork"):
                for (token,) in connection.execute(f"SELECT artwork_token FROM {table}"):
                    text = str(token or "")
                    if text.isdigit() and len(text) <= 10:
                        highest = max(highest, int(text))
            self.next_cache_id = highest + 1
        finally:
            connection.close()
        self.folders.sort()
        if not self.folders:
            self.folders = ["iTunes_Control/Music/F00"]

    @staticmethod
    def _ids(connection, query: str) -> set:
        result = set()
        for (value,) in connection.execute(query):
            result.add(_unsigned(value))
        return result

    @staticmethod
    def _shared(connection, query: str) -> set:
        """I sync_id (diversi da 0) che la query trova su più righe."""
        seen = set()
        result = set()
        for (value,) in connection.execute(query):
            if value:
                number = _unsigned(value)
                if number in seen:
                    result.add(number)
                seen.add(number)
        return result

    @staticmethod
    def _fresh(used: set) -> int:
        """Un sync_id nuovo, che non è in used. 63 bit e non 64: SQLite (il database dell'app Musica) e il plist delle
        operazioni tengono gli identificativi con il segno, e un numero con il bit alto acceso è negativo lì e positivo
        enorme qui (_signed, _unsigned, il registro in esadecimale): sempre positivo, è uguale dappertutto e un
        confronto non può sbagliare per il segno. "| 1": mai 0, che vuol dire "non messo da un computer"."""
        value = 0
        while value == 0 or value in used:
            value = secrets.randbits(63) | 1
        used.add(value)
        return value

    def new_track_id(self) -> int:
        result = self._fresh(self.track_ids)
        return result

    def new_album_id(self) -> int:
        result = self._fresh(self.album_ids)
        return result

    def new_artist_id(self) -> int:
        result = self._fresh(self.artist_ids)
        return result

    def new_cache_id(self) -> int:
        result = self.next_cache_id
        self.next_cache_id += 1
        return result

    def destination(self, pid: int, extension: str) -> str:
        """Fnn/ABCD.ext come le sceglie l'host di Apple: una cartella dell'iPhone e quattro lettere nuove."""
        folder = f"iTunes_Control/Music/F{pid % 50:02d}"
        if folder not in self.folders:
            folder = random.choice(self.folders)
        name = ""
        while not name or name.upper() in self.locations:
            name = "".join(random.choices(string.ascii_uppercase, k=4)) + extension
        self.locations.add(name.upper())
        result = f"{folder}/{name}"
        return result


async def _snapshot(lockdown, folder: Path) -> _Snapshot:
    from pymobiledevice3.services.afc import AfcService
    for old in folder.glob("MediaLibrary.sqlitedb*"):
        old.unlink()
    async with AfcService(lockdown) as afc:
        for name in ("MediaLibrary.sqlitedb", "MediaLibrary.sqlitedb-wal"):
            remote = "iTunes_Control/iTunes/" + name
            if await afc.exists(remote):
                (folder / name).write_bytes(await afc.get_file_contents(remote))
        identity = await phone_sync.read_identity(afc)
    state = phone_sync.read_catalog_state(folder / "MediaLibrary.sqlitedb")
    result = _Snapshot(folder, identity, state)
    return result


def _label(tags, fallback: str) -> str:
    result = f"{tags.album_artist or tags.artist or UNKNOWN_ARTIST} — {tags.title or fallback}"
    return result


async def _store_registry(lockdown, home: Optional[Path], registry) -> None:
    """Il registro della provenienza, dopo un'azione: nella cartella dati e sull'iPhone. Un errore qui non annulla
    l'azione già fatta: lo si scrive nel registro del programma e si rimedia al prossimo collegamento."""
    from pymobiledevice3.services.afc import AfcService
    if home is not None and registry is not None:
        try:
            registry.save(home)
            async with AfcService(lockdown) as afc:
                await provenance.write_phone_registry(afc, registry)
        except Exception as exc:  # noqa: BLE001 - il registro è un aiuto, non deve far fallire l'azione
            log.warning("Registro della provenienza non salvato sull'iPhone: %s", exc)


async def _link_for(sync_id: int, item, overlay):
    path = item.track.path
    info = path.stat()
    printed = await provenance.file_fingerprint(path)
    result = provenance.Link(sync_id=sync_id, pc=provenance.computer_name(), path=str(path), size=info.st_size,
                             mtime=info.st_mtime, signature=overlay.signature(path) if overlay is not None else "",
                             fingerprint=printed, how=provenance.HOW_SENT)
    return result


async def _run(lockdown, snapshot: _Snapshot, operations: list, uploads: list, report: ActionReport):
    session = await phone_sync.run_session(lockdown, snapshot.identity, snapshot.state, socket.gethostname(),
                                           operations, uploads, _now())
    report.sessions += 1
    if session.declined:
        log.info("Sessione %s: %d richieste dell'iPhone rifiutate (copertine o brani di altre sessioni)",
                 session.anchor_after, len(session.declined))
    return session


# --------------------------------------------------------------------------- invio e rimpiazzo

@dataclass
class _Pending:
    track: object             # library.Track (tag con le modifiche in sospeso)
    cover: Optional[bytes]
    replaces: int = 0         # sync_id del brano dell'iPhone da togliere dopo l'invio (rimpiazzo)
    sent_as: int = 0          # il sync_id che ha preso sull'iPhone
    prepared: Optional[Path] = None
    audio: Optional[phone_sync.AudioInfo] = None

    def prepare(self, folder: Path, index: int):
        if self.prepared is None:
            if self.track.error:
                raise TagError(self.track.error)
            copy = folder / f"{index}{self.track.path.suffix.lower()}"
            shutil.copyfile(self.track.path, copy)
            prepare_copy(copy, self.track.tags, self.cover)
            self.audio = phone_sync.audio_info(copy)
            if self.cover is None:
                self.cover = read_cover(copy)
            self.prepared = copy
        tags = self.track.tags.copy()
        tags.title = tags.title or self.track.title
        if tags.compilation and not tags.album_artist:
            tags.album_artist = VARIOUS_ARTISTS
        return tags


def _prepare_replacements(items: list, folder: Path, progress, cancel, report: ActionReport) -> list:
    """Le stesse copie verificate qui restano disponibili fino alla fine del reinvio."""
    ready = []
    for index, item in enumerate(items):
        if not is_cancelled(cancel):
            path = item.track.path
            if progress is not None:
                progress(index, len(items), f"preparazione: {path.name}")
            try:
                tags = item.prepare(folder, index)
                # Verifica anche i vincoli sui tag, prima di conoscere gli identificativi della nuova sessione.
                phone_sync.insert_track(1, 2, 3, tags, item.audio)
                ready.append(item)
            except (PhoneSyncError, TagError, OSError, ValueError) as exc:
                report.errors.append((str(path), str(exc)))
    report.cancelled = is_cancelled(cancel)
    return ready


def _album_of(item) -> tuple:
    """L'album di un brano da inviare, come lo raggruppa l'iPhone (artista dell'album, album)."""
    tags = item.track.tags
    result = (phone_group_key(tags.album_artist or tags.artist or ""), phone_group_key(tags.album or ""))
    return result


def by_album(pending: list) -> list:
    """I brani da inviare in ordine di album (dentro l'album, l'ordine di prima): così Ferma si ferma tra un album e
    l'altro."""
    first_seen = {}
    for position, item in enumerate(pending):
        first_seen.setdefault(_album_of(item), position)
    result = sorted(pending, key=lambda item: first_seen[_album_of(item)])
    return result


def batch_end(pending: list, start: int, stopping: bool) -> int:
    """Dove finisce il prossimo gruppo da inviare (pending in ordine di album). Ogni gruppo è una sessione che entra
    tutta o per niente: un brano non resta mai a metà. Con stopping (Ferma) si finisce solo l'album già cominciato:
    il gruppo si ferma al suo ultimo brano, e se l'album è finito il gruppo è vuoto (end == start)."""
    limit = min(start + BATCH_INSERTS, len(pending))
    if stopping:
        current = _album_of(pending[start - 1]) if start > 0 else None
        end = start
        while end < limit and current is not None and _album_of(pending[end]) == current:
            end += 1
    else:
        end = limit
    result = end
    return result


async def _send_batches(pending: list, progress: Optional[ProgressFn], cancel, report: ActionReport,
                        registry=None, overlay=None, home: Optional[Path] = None) -> list:
    """Invia i brani a gruppi, in ordine di album. Restituisce i _Pending inviati davvero; con un registro, ne registra
    la provenienza. Ferma (cancel) non lascia un album a metà: si finisce quello già cominciato (batch_end)."""
    sent = []
    pending = by_album(pending)
    work = Path(tempfile.mkdtemp(prefix="myEasyMP3toIPhone_invio_"))
    lockdown = await iphone._open_lockdown()
    try:
        start = 0
        failed = False
        end = batch_end(pending, start, is_cancelled(cancel))
        while start < len(pending) and not failed and end > start:
            batch = pending[start:end]
            if is_cancelled(cancel) and progress is not None:
                progress(start, len(pending), "Ferma: finisco l'album già cominciato")
            snapshot = await _snapshot(lockdown, work)
            operations = []
            uploads = []
            included = []
            new_albums = {}
            new_artists = {}
            for index, item in enumerate(batch):
                track = item.track
                if progress is not None:
                    progress(start + index, len(pending), f"preparazione: {track.path.name}")
                try:
                    tags = item.prepare(work, start + index)
                    audio = item.audio
                    artist_name = tags.album_artist or tags.artist or UNKNOWN_ARTIST
                    album_name = tags.album or UNKNOWN_ALBUM
                    artist_key = phone_group_key(artist_name)
                    album_key = (phone_group_key(album_name), artist_key)
                    if artist_key in snapshot.artists:
                        artist_pid, phone_name = snapshot.artists[artist_key]
                        if tags.album_artist:
                            tags.album_artist = phone_name   # la grafia dell'iPhone: niente artisti doppi
                    else:
                        artist_pid = new_artists.setdefault(artist_key, snapshot.new_artist_id())
                    if album_key in snapshot.albums:
                        album_pid, tags.album = snapshot.albums[album_key]
                    else:
                        album_pid = new_albums.setdefault(album_key, snapshot.new_album_id())
                    pid = snapshot.new_track_id()
                    item.sent_as = pid
                    cover = item.cover
                    cache_id = 0
                    checksum = 0
                    if phone_sync.is_supported_cover(cover):
                        cache_id = snapshot.new_cache_id()
                        checksum = phone_sync.cover_checksum(cover, audio.extension)
                    else:
                        cover = b""
                    operations.append(phone_sync.insert_track(pid, album_pid, artist_pid, tags, audio, cache_id,
                                                              checksum))
                    uploads.append(phone_sync.Upload(pid, item.prepared, snapshot.destination(pid, audio.extension), cover))
                    included.append(item)
                except (PhoneSyncError, TagError, OSError) as exc:
                    # il messaggio nomina il file del PC, non la copia temporanea ("0.mp3")
                    message = str(exc).replace(f"{start + index}{track.path.suffix.lower()}", track.path.name, 1)
                    report.errors.append((_label(track.tags, track.path.stem), message))
            if operations:
                if progress is not None:
                    progress(start, len(pending), f"invio all'iPhone di {len(operations)} brani")
                try:
                    queue = active_queue.get()
                    if queue is not None and home is not None:
                        queue.checkpoint(included)
                    await _run(lockdown, snapshot, operations, uploads, report)
                    if queue is not None and home is not None:
                        queue.checkpoint(included, sent=True)
                    report.done += len(included)
                    sent += included
                    for item in included:
                        report.sent_tracks.append(item.track)
                    if registry is not None:
                        for item in included:
                            try:
                                registry.record(await _link_for(item.sent_as, item, overlay))
                            except Exception as exc:  # noqa: BLE001 - l'invio è fatto: il registro non lo annulla
                                log.warning("Provenienza non registrata per %s: %s", item.track.path, exc)
                except PhoneSyncError as exc:
                    failed = True
                    for item in included:
                        report.errors.append((_label(item.track.tags, item.track.path.stem), str(exc)))
            for leftover in work.iterdir():
                if leftover.is_file() and not leftover.name.startswith("MediaLibrary"):
                    leftover.unlink()
            start = end
            end = batch_end(pending, start, is_cancelled(cancel))
        report.cancelled = is_cancelled(cancel)
        if sent:
            await _store_registry(lockdown, home, registry)
    finally:
        await lockdown.close()
        shutil.rmtree(work, ignore_errors=True)
    return sent


async def _delete_batches(sync_ids: list, progress: Optional[ProgressFn], report: ActionReport, registry=None,
                          home: Optional[Path] = None) -> None:
    work = Path(tempfile.mkdtemp(prefix="myEasyMP3toIPhone_elimina_"))
    lockdown = await iphone._open_lockdown()
    try:
        start = 0
        failed = False
        while start < len(sync_ids) and not failed:
            batch = sync_ids[start:start + BATCH_CHANGES]
            if progress is not None:
                progress(start, len(sync_ids), f"eliminazione di {len(batch)} brani")
            snapshot = await _snapshot(lockdown, work)
            missing = []
            for sync_id in batch:
                if sync_id not in snapshot.track_ids:
                    missing.append(sync_id)
            if missing:
                # subito dopo un invio il database dell'iPhone può non essere ancora a posto: una seconda occhiata
                # dopo qualche secondo prima di dire che il brano non c'è
                await asyncio.sleep(RECHECK_DELETE_SECONDS)
                snapshot = await _snapshot(lockdown, work)
            present = []
            for sync_id in batch:
                if sync_id in snapshot.track_ids:
                    present.append(sync_id)
                else:
                    report.skipped.append((f"{sync_id:016x}", "non è più sull'iPhone"))
            operations = []
            for sync_id in present:
                operations.append(phone_sync.delete_track(sync_id))
            if operations:
                try:
                    await _run(lockdown, snapshot, operations, [], report)
                    report.done += len(operations)
                    report.done_sync_ids += present
                    if registry is not None:
                        for sync_id in present:
                            registry.forget(sync_id)
                except PhoneSyncError as exc:
                    failed = True
                    report.errors.append((f"{len(operations)} brani", str(exc)))
            start += BATCH_CHANGES
        if report.done:
            await _store_registry(lockdown, home, registry)
    finally:
        await lockdown.close()
        shutil.rmtree(work, ignore_errors=True)


def send_tracks(tracks: list, overlay, progress: Optional[ProgressFn] = None,
                cancel: Optional[threading.Event] = None, home: Optional[Path] = None) -> ActionReport:
    """I brani del PC (con le modifiche in sospeso già in track.tags) nell'app Musica dell'iPhone. Con home (la
    cartella dati), la provenienza di ogni brano inviato va nel registro, sul PC e sull'iPhone."""
    report = ActionReport()
    pending = []
    for track in tracks:
        if track.error:
            report.skipped.append((_label(track.tags, track.path.stem), track.error))
        else:
            pending.append(_Pending(track, overlay.cover_for(track.path) if overlay is not None else None))
    if pending:
        registry = provenance.Registry.load(home) if home is not None else None
        iphone._run(_send_batches(pending, progress, cancel, report, registry, overlay, home))
    return report


async def _playlists_with(sync_ids: set) -> list:
    """Le playlist messe da un computer che contengono questi brani: [(PhonePlaylist, [sync_id in ordine])]. Si
    leggono prima di un rimpiazzo, che toglie il brano vecchio da tutte le playlist."""
    from .phone_library import DATABASE_NAME, playlist_members
    work = Path(tempfile.mkdtemp(prefix="myEasyMP3toIPhone_playlist_"))
    lockdown = await iphone._open_lockdown()
    try:
        await _snapshot(lockdown, work)
        found = []
        for playlist, members in playlist_members(work / DATABASE_NAME):
            touched = False
            for sync_id in members:
                if sync_id in sync_ids:
                    touched = True
            if playlist.from_computer and touched:
                found.append((playlist, members))
    finally:
        await lockdown.close()
        shutil.rmtree(work, ignore_errors=True)
    return found


def restored_members(members: list, replaced: dict, present: set) -> tuple:
    """I brani di una playlist dopo un rimpiazzo: ogni brano vecchio al suo posto con quello nuovo (replaced {vecchio:
    nuovo}), senza quelli che sull'iPhone non ci sono più. (brani, True se tutti i brani nuovi ci sono già: se no la
    playlist resta com'è, per non perderli)."""
    result = []
    complete = True
    for sync_id in members:
        new_id = replaced.get(sync_id, sync_id)
        if new_id in present:
            result.append(new_id)
        elif sync_id in replaced:
            complete = False
    outcome = (result, complete)
    return outcome


async def _restore_playlists(before: list, replaced: dict, progress: Optional[ProgressFn],
                             report: ActionReport) -> None:
    """Rifà le playlist (messe da un computer) che contenevano i brani rimpiazzati: stesso nome, stesso ordine, il
    brano nuovo al posto di quello vecchio; poi cancella quella vecchia. Le playlist fatte sul telefono il computer
    non le può cambiare."""
    from .phone_library import DATABASE_NAME, container_ids
    changed = []
    for playlist, members in before:
        touched = False
        for sync_id in members:
            if sync_id in replaced:
                touched = True
        if touched:
            changed.append((playlist, members))
    if changed:
        work = Path(tempfile.mkdtemp(prefix="myEasyMP3toIPhone_playlist_"))
        lockdown = await iphone._open_lockdown()
        try:
            if progress is not None:
                progress(0, 0, f"playlist con i brani nuovi: {len(changed)}")
            snapshot = await _snapshot(lockdown, work)
            expected = set(replaced.values())
            if not expected <= snapshot.track_ids:
                await asyncio.sleep(RECHECK_DELETE_SECONDS)   # l'iPhone può mostrare i brani nuovi un po' dopo
                snapshot = await _snapshot(lockdown, work)
            used = container_ids(work / DATABASE_NAME)
            start = 0
            while start < len(changed):
                operations = []
                names = []
                for playlist, members in changed[start:start + BATCH_PLAYLISTS // 2]:
                    new_members, complete = restored_members(members, replaced, snapshot.track_ids)
                    if complete and new_members:
                        operations.append(phone_sync.insert_playlist(_Snapshot._fresh(used), playlist.name,
                                                                     new_members, _now()))
                        operations.append(phone_sync.delete_playlist(playlist.sync_id))
                        names.append(playlist.name)
                    else:
                        report.errors.append((playlist.name, "playlist non rifatta: i brani nuovi non risultano "
                                                             "ancora sull'iPhone e mancano dalla playlist"))
                if operations:
                    try:
                        await _run(lockdown, snapshot, operations, [], report)
                        report.playlists_restored += names
                    except PhoneSyncError as exc:
                        report.errors.append((f"{len(names)} playlist", "non rifatte con i brani nuovi: " + str(exc)))
                    if start + BATCH_PLAYLISTS // 2 < len(changed):
                        snapshot = await _snapshot(lockdown, work)
                start += BATCH_PLAYLISTS // 2
        finally:
            await lockdown.close()
            shutil.rmtree(work, ignore_errors=True)


async def _restore_safely(before: list, replaced: dict, progress: Optional[ProgressFn], report: ActionReport) -> None:
    """_restore_playlists dopo un rimpiazzo già fatto: un errore lo dice, non annulla il rimpiazzo."""
    try:
        await _restore_playlists(before, replaced, progress, report)
    except Exception as exc:  # noqa: BLE001 - i brani sono già rimpiazzati
        log.warning("Playlist non rifatte dopo il rimpiazzo: %s", exc)
        report.errors.append(("playlist", f"non rifatte con i brani nuovi (mancano dalle playlist): {exc}"))


def _in_playlists(phone_tracks: list) -> set:
    """I sync_id dei brani che stanno in almeno una playlist (senza: niente da leggere né da rifare)."""
    result = set()
    for phone_track in phone_tracks:
        if phone_track.playlists:
            result.add(phone_track.sync_id)
    return result


def _replaced_ids(sent: list, removed: list) -> dict:
    """{sync_id vecchio: sync_id nuovo} dei brani rimpiazzati davvero (inviato il nuovo e tolto il vecchio)."""
    gone = set(removed)
    result = {}
    for item in sent:
        if item.replaces and item.replaces in gone:
            result[item.replaces] = item.sent_as
    return result


def _lost(ready: list, sent: list, report: ActionReport) -> None:
    """I brani tolti dall'iPhone per ricopiarli (ready, _Pending) la cui copia nuova non è partita: in
    report.lost_tracks, perché tornino in coda come Copia."""
    sent_ids = set()
    for item in sent:
        sent_ids.add(id(item))
    for item in ready:
        if id(item) not in sent_ids:
            report.lost_tracks.append(item.track)


def replace_tracks(pairs: list, overlay, progress: Optional[ProgressFn] = None,
                   cancel: Optional[threading.Event] = None, home: Optional[Path] = None) -> ActionReport:
    """pairs: (PhoneTrack, Track del PC). Prima si toglie la versione vecchia e si guarda nel database dell'iPhone che
    sia sparita davvero (_wait_gone), poi si invia quella del PC: un brano che resta non si ricopia (sarebbero due
    copie) e l'errore lo dice; una copia che non parte dopo l'eliminazione va in report.lost_tracks (torna in coda
    come Copia). Se il resto dell'album è ancora sull'iPhone, il brano nuovo torna in quell'album (con il suo artista
    dell'album): per cambiarlo si ricopia l'album intero (align_spelling). Si perdono i conteggi degli ascolti; le
    playlist messe da un computer che contenevano il brano vecchio si rifanno con quello nuovo (_restore_playlists),
    quelle fatte sul telefono no."""
    report = ActionReport()
    pending = []
    for phone_track, track in pairs:
        if not phone_track.from_computer:
            report.skipped.append((_label(phone_track.tags, ""), "non è stato messo da un computer"))
        elif track.error:
            report.skipped.append((_label(track.tags, track.path.stem), track.error))
        else:
            cover = overlay.cover_for(track.path) if overlay is not None else None
            pending.append(_Pending(track, cover, phone_track.sync_id))

    registry = provenance.Registry.load(home) if home is not None else None
    phone_tracks = []
    for phone_track, _track in pairs:
        phone_tracks.append(phone_track)
    listed = _in_playlists(phone_tracks)

    async def work():
        before = []
        if listed:
            try:
                before = await _playlists_with(listed)
            except Exception as exc:  # noqa: BLE001 - senza le playlist il rimpiazzo si fa lo stesso
                log.warning("Playlist non lette prima del rimpiazzo: %s", exc)
                report.errors.append(("playlist", f"non lette prima di ricopiare: non si rifanno da sole ({exc})"))
        old = []
        for item in pending:
            old.append(item.replaces)
        removal = ActionReport()
        queue = active_queue.get()
        if queue is not None:
            queue.checkpoint(pending)
        await _delete_batches(old, progress, removal, registry, home)
        for name, message in removal.errors:
            report.errors.append((name, "eliminazione della versione vecchia: " + message))
        if progress is not None:
            progress(0, 0, "controllo dell'eliminazione sull'iPhone")
        _albums_left, _artists_left, left = await _wait_gone(old, progress=progress)
        ready = []
        for item in pending:
            if item.replaces in left:
                report.errors.append((_label(item.track.tags, item.track.path.stem),
                                      "la versione vecchia è ancora sull'iPhone: non ricopiato (riprova più tardi)"))
            else:
                ready.append(item)
        # tolto il vecchio, il nuovo si manda tutto (Ferma non vale più: altrimenti il brano sparirebbe)
        sent = await _send_batches(ready, progress, None, report, registry, overlay, home)
        _lost(ready, sent, report)
        if before:
            await _restore_safely(before, _replaced_ids(sent, removal.done_sync_ids), progress, report)

    if pending and not is_cancelled(cancel):
        with tempfile.TemporaryDirectory(prefix="myEasyMP3toIPhone_ricopia_") as folder:
            pending = _prepare_replacements(pending, Path(folder), progress, cancel, report)
            if pending and not report.cancelled:
                iphone._run(work())
    elif pending:
        report.cancelled = True
    return report


# --------------------------------------------------------------------------- allinea la grafia degli album

SERVICE_NAME = "myEasyMP3toIPhone servizio"   # album, artista e titolo dei brani di servizio
SERVICE_MINIMUM = 100     # brani tolti nell'ultima sessione: con 100 l'iPhone ha cancellato album e artisti vuoti
SERVICE_FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 413   # MPEG1 Layer III 128 kbit/s 44,1 kHz, silenzio
SERVICE_FRAMES = 120      # circa 3 secondi, 50 kB
SERVICE_SIZE = len(SERVICE_FRAME) * SERVICE_FRAMES


def is_service_track(tags) -> bool:
    """Un brano di servizio rimasto sull'iPhone (un'operazione interrotta): si toglie alla prossima."""
    result = (tags.album or "") == SERVICE_NAME
    return result


def service_padding(removed: int) -> int:
    """Quanti brani di servizio servono perché l'ultima sessione di eliminazione (BATCH_CHANGES per sessione) ne tolga
    almeno SERVICE_MINIMUM. La regola dell'iPhone non è nota (rustunes, docs/05: 16, 32, 100, 200 e 499 brani hanno
    pulito, 4, 8 e 90 no; qui 3 e 19 no, 100 sì)."""
    rest = removed % BATCH_CHANGES
    result = SERVICE_MINIMUM - rest if 0 < rest < SERVICE_MINIMUM else 0
    if removed == 0:
        result = SERVICE_MINIMUM
    return result


def _service_pending(count: int, folder: Path) -> list:
    from .library import Track
    from .tags import TrackTags
    result = []
    for number in range(1, count + 1):
        path = folder / f"servizio{number}.mp3"
        path.write_bytes(SERVICE_FRAME * SERVICE_FRAMES)
        tags = TrackTags(title=f"{SERVICE_NAME} {number}", artist=SERVICE_NAME, album_artist=SERVICE_NAME,
                         album=SERVICE_NAME, track_number=number, genre=SERVICE_NAME)
        result.append(_Pending(Track(path=path, tags=tags, length=3.0), None))
    return result


async def _groups_left(album_keys: set, artist_keys: set) -> tuple:
    """(album rimasti, artisti rimasti, sync_id dei brani) secondo una copia fresca del database dell'iPhone."""
    folder = Path(tempfile.mkdtemp(prefix="myEasyMP3toIPhone_controllo_"))
    lockdown = await iphone._open_lockdown()
    try:
        snapshot = await _snapshot(lockdown, folder)
    finally:
        await lockdown.close()
        shutil.rmtree(folder, ignore_errors=True)
    albums = set()
    for key in album_keys:
        if key in snapshot.albums:
            albums.add(key)
    artists = set()
    for key in artist_keys:
        if key in snapshot.artists:
            artists.add(key)
    result = (albums, artists, snapshot.track_ids)
    return result


async def _wait_gone(sync_ids: list, album_keys: frozenset = frozenset(), artist_keys: frozenset = frozenset(),
                     progress: Optional[ProgressFn] = None) -> tuple:
    """Dopo un'eliminazione: guarda il database dell'iPhone (quello che mostra l'app Musica) finché i brani tolti, e
    gli album e gli artisti (phone_group_key) da far sparire, non ci sono più; al massimo VERIFY_TRIES volte, a
    VERIFY_SECONDS l'una dall'altra. (album rimasti, artisti rimasti, sync_id dei brani rimasti)."""
    wanted = set(sync_ids)
    albums_left, artists_left, present = await _groups_left(set(album_keys), set(artist_keys))
    left = wanted & present
    tries = 1
    while (left or albums_left or artists_left) and tries < VERIFY_TRIES:
        if progress is not None:
            progress(0, 0, "aspetto che l'app Musica dell'iPhone mostri l'eliminazione")
        await asyncio.sleep(VERIFY_SECONDS)
        albums_left, artists_left, present = await _groups_left(set(album_keys), set(artist_keys))
        left = wanted & present
        tries += 1
    result = (albums_left, artists_left, left)
    return result


def align_spelling(pairs: list, overlay, progress: Optional[ProgressFn] = None,
                   cancel: Optional[threading.Event] = None, home: Optional[Path] = None,
                   leftovers: tuple = (), extra: tuple = ()) -> ActionReport:
    """Gli album interi da togliere e reinviare dal PC: quelli che il PC scrive in modo diverso (prendono la grafia
    del PC) e quelli che una Ricopia manderebbe in un altro album (l'artista dell'album cambiato: goes_to_other_album,
    se l'utente sceglie l'album intero); pairs (PhoneTrack, Track del PC). L'iPhone tiene il nome e l'artista di un
    album finché la sua riga esiste, anche vuota, e la cancella solo in certe sessioni di eliminazione (con 100 brani
    sì). Quindi: brani di servizio (service_padding), una sessione che toglie i brani degli album e quelli di
    servizio, l'attesa che brani, album e artisti vecchi spariscano dal database (_wait_gone), il reinvio dal PC dei
    brani spariti. Il reinvio si fa anche se le righe degli album sono rimaste (non si annulla: i brani sono già stati
    tolti): allora tornano con i nomi vecchi, e l'errore lo dice. Una copia che non parte va in report.lost_tracks.
    leftovers: brani di servizio rimasti, da togliere. Ricopia l'album intero (rebuild_album): in pairs il brano del
    PC può mancare (None: il brano si toglie e basta) ed extra sono i brani del PC da inviare in più, dopo."""
    report = ActionReport()
    registry = provenance.Registry.load(home) if home is not None else None
    album_keys = set()
    artist_keys = set()
    for phone_track, track in pairs:
        artist = phone_track.tags.album_artist or phone_track.tags.artist or ""
        album_keys.add((phone_group_key(phone_track.tags.album or ""), phone_group_key(artist)))
        if track is not None and "album_artist" in spelling_differences(track.tags, phone_track.tags):
            artist_keys.add(phone_group_key(artist))     # solo gli artisti da riscrivere: gli altri restano

    phone_tracks = []
    for phone_track, _track in pairs:
        phone_tracks.append(phone_track)
    listed = _in_playlists(phone_tracks)

    async def work():
        folder = Path(tempfile.mkdtemp(prefix="myEasyMP3toIPhone_servizio_"))
        try:
            before = []
            if listed:
                try:
                    before = await _playlists_with(listed)
                except Exception as exc:  # noqa: BLE001 - senza le playlist si va avanti lo stesso
                    log.warning("Playlist non lette prima di allineare la grafia: %s", exc)
                    report.errors.append(("playlist", f"non lette prima di ricopiare: non si rifanno da sole ({exc})"))
            service = _service_pending(service_padding(len(pairs) + len(leftovers)), folder)
            service_report = ActionReport()
            sent_service = await _send_batches(service, progress, cancel, service_report)
            report.errors += service_report.errors
            if is_cancelled(cancel) or len(sent_service) < len(service):
                report.cancelled = is_cancelled(cancel)
                if sent_service:
                    service_ids = []
                    for item in sent_service:
                        service_ids.append(item.sent_as)
                    await _delete_batches(service_ids, progress, ActionReport())
            else:
                ids = []
                for phone_track, _track in pairs:
                    ids.append(phone_track.sync_id)
                for item in leftovers:
                    ids.append(item.sync_id)
                for item in sent_service:
                    ids.append(item.sent_as)
                removal = ActionReport()
                queue = active_queue.get()
                if queue is not None:
                    queue.checkpoint(list(prepared.values()))
                await _delete_batches(ids, progress, removal, registry, home)
                for name, message in removal.errors:
                    report.errors.append((name, "eliminazione: " + message))
                if progress is not None:
                    progress(0, 0, "controllo dell'eliminazione sull'iPhone")
                removed_ids = []
                for phone_track, _track in pairs:
                    removed_ids.append(phone_track.sync_id)
                albums_left, artists_left, present = await _wait_gone(removed_ids, frozenset(album_keys),
                                                                      frozenset(artist_keys), progress)
                pending = []
                for phone_track, track in pairs:
                    if phone_track.sync_id in present:
                        report.retry_pairs.append((phone_track, track))
                        report.errors.append((_label(phone_track.tags, ""),
                                              "ancora sull'iPhone: non ricopiato (riprova più tardi)"))
                    elif track is not None:                     # tolto davvero: si reinvia
                        pending.append(prepared[id(track)])
                for track in extra:                             # i brani che sull'iPhone non c'erano
                    pending.append(prepared[id(track)])
                resent = await _send_batches(pending, progress, None, report, registry, overlay, home)
                _lost(pending, resent, report)
                if before:
                    await _restore_safely(before, _replaced_ids(resent, removal.done_sync_ids), progress, report)
                if albums_left or artists_left:
                    report.errors.append((f"{len(albums_left)} album e {len(artists_left)} artisti",
                                          "l'iPhone non ha cancellato i nomi vecchi: i brani sono tornati con la "
                                          "grafia dell'iPhone (si può riprovare più tardi)"))
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    with tempfile.TemporaryDirectory(prefix="myEasyMP3toIPhone_album_") as folder:
        prepared = {}
        for phone_track, track in pairs:
            if track is not None:
                cover = overlay.cover_for(track.path) if overlay is not None else None
                prepared[id(track)] = _Pending(track, cover, phone_track.sync_id)
        for track in extra:
            cover = overlay.cover_for(track.path) if overlay is not None else None
            prepared[id(track)] = _Pending(track, cover)
        ready = _prepare_replacements(list(prepared.values()), Path(folder), progress, cancel, report)
        if ready and len(ready) == len(prepared) and not report.cancelled:
            iphone._run(work())
    return report


def _song_key(tags) -> tuple:
    """Lo stesso brano in due copie dell'album: disco, numero e titolo (come li raggruppa l'iPhone)."""
    result = (tags.disc_number or 1, tags.track_number or 0, phone_group_key(tags.title or ""))
    return result


def album_pairs(phone_tracks: list, tracks: list) -> tuple:
    """Ricopia l'album intero: ogni brano dell'album sull'iPhone con il suo brano del PC, se c'è (stesso disco, numero
    e titolo, o almeno lo stesso titolo), così le playlist messe da un computer si rifanno con il brano nuovo.
    (coppie (PhoneTrack, Track o None), brani del PC senza un brano sull'iPhone)."""
    by_song = {}
    by_title = {}
    for track in tracks:
        by_song.setdefault(_song_key(track.tags), track)
        by_title.setdefault(phone_group_key(track.tags.title or ""), track)
    used = set()
    pairs = []
    for phone_track in phone_tracks:
        match = by_song.get(_song_key(phone_track.tags))
        if match is None or id(match) in used:
            match = by_title.get(phone_group_key(phone_track.tags.title or ""))
        if match is not None and id(match) in used:
            match = None
        if match is not None:
            used.add(id(match))
        pairs.append((phone_track, match))
    extra = []
    for track in tracks:
        if id(track) not in used:
            extra.append(track)
    result = (pairs, extra)
    return result


def rebuild_album(key: str, phone_tracks: list, tracks: list, overlay, progress: Optional[ProgressFn] = None,
                  cancel: Optional[threading.Event] = None, home: Optional[Path] = None,
                  leftovers: tuple = ()) -> ActionReport:
    """Ricopia l'album intero da PC a iPhone (voce key della coda): toglie tutti i brani dell'album sull'iPhone
    (phone_tracks, che siano associati o no), aspetta che l'album sparisca, poi invia tutti i brani del PC (tracks),
    con align_spelling. I brani non messi da un computer non si possono togliere: restano, e con loro la riga
    dell'album (l'errore lo dice). report.done_keys: key solo se l'intero lavoro è riuscito."""
    removable = []
    report = ActionReport()
    for item in phone_tracks:
        if item.from_computer:
            removable.append(item)
        else:
            report.skipped.append((_label(item.tags, ""), "non è stato messo da un computer: l'iPhone non lo "
                                                          "lascia togliere (l'album resta con il nome vecchio)"))
    pairs, extra = album_pairs(removable, tracks)
    if pairs:
        report.add(align_spelling(pairs, overlay, progress, cancel, home, leftovers, tuple(extra)))
    else:
        queue = active_queue.get()
        if queue is not None:
            queue.checkpoint([_Pending(track, None) for track in tracks])
        report.add(send_tracks(list(tracks), overlay, progress, cancel, home))   # sull'iPhone non c'era
    sent = {id(track) for track in report.sent_tracks}
    if sent and all(id(track) in sent for track in tracks) and not report.retry_pairs:
        report.done_keys.append(key)
    elif sent or report.lost_tracks:
        report.partial_albums[key] = (len(sent), len(tracks))
        still_present = {id(track) for _phone, track in report.retry_pairs}
        report.lost_tracks = [track for track in tracks if id(track) not in sent and id(track) not in still_present]
    return report


def delete_tracks(phone_tracks: list, progress: Optional[ProgressFn] = None,
                  home: Optional[Path] = None) -> ActionReport:
    report = ActionReport()
    sync_ids = []
    for item in phone_tracks:
        if item.from_computer:
            sync_ids.append(item.sync_id)
        else:
            report.skipped.append((_label(item.tags, ""), "non è stato messo da un computer"))
    if sync_ids:
        registry = provenance.Registry.load(home) if home is not None else None
        iphone._run(_delete_batches(sync_ids, progress, report, registry, home))
    return report


# --------------------------------------------------------------------------- modifica dei tag

EDITABLE_FIELDS = ("title", "album", "genre", "year", "track_number", "disc_number", "compilation")


def _update_item(phone_track, values: dict, snapshot: _Snapshot, new_albums: dict) -> Optional[dict]:
    """I campi di update_track per un brano, con le regole sicure; None se il brano va rimandato alla sessione dopo
    (un album nuovo che un altro brano di questa sessione sta già creando)."""
    item = {}
    deferred = False
    album_pid = phone_track.album_sync_id
    album = values.get("album")
    if album is not None:
        album = album.strip()
        if not album:
            raise PhoneSyncError("l'album non può essere vuoto")
        artist = phone_track.tags.album_artist or phone_track.tags.artist
        key = (phone_group_key(album), phone_group_key(artist))
        if key in snapshot.albums:
            album_pid, album = snapshot.albums[key]
        elif key in new_albums:
            deferred = True
        else:
            album_pid = snapshot.new_album_id()
            new_albums[key] = album_pid
        item["album"] = album
        item["sort_album"] = album
    title = values.get("title")
    if title is not None:
        title = title.strip()
        if not title:
            raise PhoneSyncError("il titolo non può essere vuoto")
        item["title"] = title
        item["sort_name"] = title
    if "album" in item or "title" in item:
        if not album_pid:
            raise PhoneSyncError("il brano non ha un album con identificativo: usa Ricopia da PC a iPhone")
        item["album_pid"] = album_pid
    genre = values.get("genre")
    if genre is not None:
        genre = genre.strip()
        if not genre:
            raise PhoneSyncError("il genere non si può svuotare sull'iPhone")
        item["genre"] = genre
    for name in ("year", "track_number", "disc_number"):
        if values.get(name) is not None:
            item[name] = int(values[name])
    if item.get("disc_number") == 0:
        item["disc_number"] = 1      # l'iPhone tiene il disco 1 per un brano che non ne nomina
    if item.get("track_number") == 0:
        item["track_count"] = 0      # si svuotano insieme, come fa l'host di Apple
    if values.get("compilation") is not None:
        item["is_compilation"] = bool(values["compilation"])
    result = None if deferred else item
    return result


def edit_tracks(phone_tracks: list, values: dict, progress: Optional[ProgressFn] = None) -> ActionReport:
    """Gli stessi valori su tutti i brani (values: i campi di EDITABLE_FIELDS da cambiare; year 0 lo svuota).
    Artista e artista dell'album no: sull'iPhone cambiarli rinominerebbe l'artista per tutti i suoi brani."""
    entries = []
    for item in phone_tracks:
        entries.append((item, values))
    result = edit_each(entries, progress)
    return result


def edit_each(entries: list, progress: Optional[ProgressFn] = None) -> ActionReport:
    """Come edit_tracks, con valori diversi per ogni brano: entries (PhoneTrack, values)."""
    report = ActionReport()
    pending = []
    for item, values in entries:
        if item.from_computer:
            pending.append((item, values))
        else:
            report.skipped.append((_label(item.tags, ""), "non è stato messo da un computer"))

    async def work():
        folder = Path(tempfile.mkdtemp(prefix="myEasyMP3toIPhone_tag_"))
        lockdown = await iphone._open_lockdown()
        try:
            remaining = list(pending)
            failed = False
            while remaining and not failed:
                snapshot = await _snapshot(lockdown, folder)
                operations = []
                changed = []          # i sync_id delle modifiche di questa sessione
                deferred = []
                new_albums = {}
                for phone_track, values in remaining:
                    if len(operations) >= BATCH_CHANGES:
                        deferred.append((phone_track, values))
                    elif phone_track.sync_id not in snapshot.track_ids:
                        report.skipped.append((_label(phone_track.tags, ""), "non è più sull'iPhone"))
                    else:
                        try:
                            item = _update_item(phone_track, values, snapshot, new_albums)
                            if item is None:
                                deferred.append((phone_track, values))
                            elif item:
                                operations.append(phone_sync.update_track(phone_track.sync_id, item))
                                changed.append(phone_track.sync_id)
                            else:
                                report.done_sync_ids.append(phone_track.sync_id)   # già così: niente da fare
                        except PhoneSyncError as exc:
                            report.errors.append((_label(phone_track.tags, ""), str(exc)))
                if progress is not None:
                    progress(len(pending) - len(remaining), len(pending), f"modifica di {len(operations)} brani")
                if operations:
                    try:
                        await _run(lockdown, snapshot, operations, [], report)
                        report.done += len(operations)
                        report.done_sync_ids += changed
                    except PhoneSyncError as exc:
                        failed = True
                        report.errors.append((f"{len(operations)} brani", str(exc)))
                if not operations and deferred:
                    failed = True     # non dovrebbe succedere: niente sessioni a vuoto
                    report.errors.append((f"{len(deferred)} brani", "modifica non applicabile"))
                remaining = deferred
        finally:
            await lockdown.close()
            shutil.rmtree(folder, ignore_errors=True)

    if pending:
        iphone._run(work())
    return report


# --------------------------------------------------------------------------- dal PC all'iPhone

REPLACE_ONLY = {"artist", "album_artist"}     # sull'iPhone non si cambiano senza rinominare l'artista per tutti


def _phone_value(name: str, value):
    """Un tag del PC come lo vuole _update_item: anno e numeri interi (0 = vuoto), compilation booleana."""
    if name == "year":
        digits = str(value or "").strip()[:4]
        result = int(digits) if digits.isdigit() else 0
    elif name in ("track_number", "disc_number"):
        result = int(value or 0)
    elif name == "compilation":
        result = bool(value)
    else:
        result = str(value or "").strip()
    return result


def plan_updates(pairs: list, cover_changed: frozenset = frozenset()) -> tuple:
    """pairs: (PhoneTrack, Track del PC) dopo una modifica sul PC. (modifiche [(PhoneTrack, values)] per edit_each,
    rimpiazzi [(PhoneTrack, Track)] per replace_tracks): si rimpiazzano i brani con artista o artista dell'album
    diversi, con una copertina nuova (cover_changed: i percorsi) o con un titolo, album o genere da svuotare."""
    from .phone_library import changed_fields
    edits = []
    replacements = []
    for phone_track, track in pairs:
        if phone_track.from_computer:
            needs_replace = str(track.path) in cover_changed
            values = {}
            for name in changed_fields(track.tags, phone_track.tags):
                value = _phone_value(name, getattr(track.tags, name))
                if name in REPLACE_ONLY or (name in ("title", "album", "genre") and not value):
                    needs_replace = True
                else:
                    values[name] = value
            if needs_replace:
                replacements.append((phone_track, track))
            elif values:
                edits.append((phone_track, values))
    result = (edits, replacements)
    return result


def update_from_pc(edits: list, replacements: list, overlay, progress: Optional[ProgressFn] = None,
                   cancel: Optional[threading.Event] = None, home: Optional[Path] = None) -> ActionReport:
    """Le modifiche fatte sul PC anche sull'iPhone: prima i campi sicuri (edit_each), poi i rimpiazzi."""
    report = edit_each(edits, progress) if edits else ActionReport()
    if replacements and not is_cancelled(cancel):
        report.add(replace_tracks(replacements, overlay, progress, cancel, home))
    return report


# --------------------------------------------------------------------------- playlist

BATCH_PLAYLISTS = 100     # playlist create o cancellate per sessione


@dataclass
class PlaylistReport:
    created: list = field(default_factory=list)      # nomi delle playlist create
    deleted: list = field(default_factory=list)      # nomi delle playlist cancellate
    deleted_ids: list = field(default_factory=list)  # i loro sync_id
    skipped: list = field(default_factory=list)      # (nome, motivo)
    errors: list = field(default_factory=list)       # (che cosa, errore)
    sessions: int = 0
    cancelled: bool = False


def _playlist_operations(batch: list, snapshot: _Snapshot, folder: Path, report: PlaylistReport,
                         only_empty: bool = False) -> tuple:
    """Le operazioni di un gruppo [(crea?, playlist)], controllate sul database appena scaricato: (operazioni,
    [(crea?, nome, sync_id)]). only_empty: si cancellano solo le playlist ancora vuote."""
    from .phone_library import DATABASE_NAME, container_ids, read_playlists
    used = container_ids(folder / DATABASE_NAME)
    deletable = set()
    not_empty = set()
    for playlist in read_playlists(folder / DATABASE_NAME):
        if playlist.from_computer:
            deletable.add(playlist.sync_id)
            if playlist.count:
                not_empty.add(playlist.sync_id)
    operations = []
    names = []
    for create, playlist in batch:
        if create:
            members = []
            for sync_id in playlist.members:
                if sync_id in snapshot.track_ids:
                    members.append(sync_id)
            if members:
                operations.append(phone_sync.insert_playlist(_Snapshot._fresh(used), playlist.name, members, _now()))
                names.append((True, playlist.name, 0))
            else:
                report.skipped.append((playlist.name, "nessuno dei suoi brani è più sull'iPhone"))
        elif only_empty and playlist.sync_id in not_empty:
            report.skipped.append((playlist.name, "non è più vuota: non si cancella"))
        elif playlist.sync_id in deletable:
            operations.append(phone_sync.delete_playlist(playlist.sync_id))
            names.append((False, playlist.name, playlist.sync_id))
        else:
            report.skipped.append((playlist.name, "non è più sull'iPhone"))
    result = (operations, names)
    return result


async def _playlist_batches(steps: list, progress: Optional[ProgressFn], cancel, report: PlaylistReport,
                            only_empty: bool = False) -> None:
    work = Path(tempfile.mkdtemp(prefix="myEasyMP3toIPhone_playlist_"))
    lockdown = await iphone._open_lockdown()
    try:
        start = 0
        failed = False
        while start < len(steps) and not failed and not is_cancelled(cancel):
            batch = steps[start:start + BATCH_PLAYLISTS]
            if progress is not None:
                progress(start, len(steps), f"playlist: {start} di {len(steps)}")
            snapshot = await _snapshot(lockdown, work)
            operations, names = _playlist_operations(batch, snapshot, work, report, only_empty)
            if operations:
                try:
                    await _run(lockdown, snapshot, operations, [], report)
                    for create, name, sync_id in names:
                        if create:
                            report.created.append(name)
                        else:
                            report.deleted.append(name)
                            report.deleted_ids.append(sync_id)
                except PhoneSyncError as exc:
                    failed = True
                    report.errors.append((f"{len(operations)} playlist", str(exc)))
            start += BATCH_PLAYLISTS
        report.cancelled = is_cancelled(cancel)
    finally:
        await lockdown.close()
        shutil.rmtree(work, ignore_errors=True)


def rebuild_playlists(create: list, delete: list, progress: Optional[ProgressFn] = None,
                      cancel: Optional[threading.Event] = None) -> PlaylistReport:
    """Crea le playlist create (playlists.PlannedPlaylist), poi cancella quelle in delete (PhonePlaylist messe da un
    computer). Prima le nuove: se una sessione non riesce, le vecchie ci sono ancora. I brani non cambiano."""
    report = PlaylistReport()
    steps = []
    for playlist in create:
        steps.append((True, playlist))
    for playlist in delete:
        if playlist.from_computer:
            steps.append((False, playlist))
        else:
            report.skipped.append((playlist.name, "fatta sul telefono: il computer non la può cancellare"))
    if steps:
        iphone._run(_playlist_batches(steps, progress, cancel, report))
    return report


def delete_empty_playlists(items: list, progress: Optional[ProgressFn] = None,
                           cancel: Optional[threading.Event] = None) -> ActionReport:
    """Applica: cancella le playlist vuote messe da un computer, items [(chiave della coda, PhonePlaylist)] (Controlli
    dell'iPhone, I5). Una playlist che nel frattempo ha dei brani non si cancella. report.done_keys: le chiavi delle
    playlist cancellate davvero."""
    result = ActionReport()
    steps = []
    key_of = {}
    for key, playlist in items:
        if playlist.from_computer:
            steps.append((False, playlist))
            key_of[playlist.sync_id] = key
        else:
            result.skipped.append((playlist.name, "fatta sul telefono: il computer non la può cancellare"))
    if steps:
        report = PlaylistReport()
        iphone._run(_playlist_batches(steps, progress, cancel, report, only_empty=True))
        for sync_id in report.deleted_ids:
            if sync_id in key_of:
                result.done_keys.append(key_of[sync_id])
        result.skipped += report.skipped
        result.errors += report.errors
        result.sessions += report.sessions
        result.cancelled = report.cancelled
    return result
