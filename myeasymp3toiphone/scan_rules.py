# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le regole dei Controlli aggiunte con checks_requirements.md (R18-R31), più RuleView: i brani come li vedono le
regole, con le correzioni delle regole già passate.

Le regole girano a livelli (checks_requirements.md, sezione 6): file, campi del brano, nomi, coerenza dell'album,
completezza, doppioni. Ogni livello vede le correzioni proposte da quelli prima come già fatte (RuleView.apply), così
due regole non propongono due correzioni diverse dello stesso campo. Le regole sui nomi e sugli album guardano tutta
la musica (RuleView.all), ma segnalano solo quello che tocca i brani controllati (RuleView.selected)."""

from __future__ import annotations

import re
from dataclasses import replace
from functools import lru_cache

from . import cue
from .library import UNKNOWN_ALBUM, album_folder, assign_groups, group_by_album, is_various_artists, phone_group_key
from .names import (
    LEVEL_ACCENTS, LEVEL_CASE, LEVEL_PUNCT, POLICY_FIRST, POLICY_MOST, REPLACEMENT_CHAR, choose_spelling,
    clean_spaces, fold, repaired_mojibake,
)
from .scan import (
    FIX_TAGS, KIND_DUPLICATE, KIND_FEW_TRACKS, KIND_FORMAT, KIND_MISSING_TAGS, KIND_NAMES, KIND_SPLIT,
    KIND_UNREADABLE, SEVERITY_HIGH, SEVERITY_LOW, SEVERITY_MEDIUM, Fix, Issue, _tracks_text,
)
from .tags import OLD_TAG_NAMES

SUPPORTED_MUSIC = (".mp3", ".flac", ".m4a")          # D-7 (con M4A, D-9): gli altri si segnalano
MAX_PATH = 260                                        # Windows: oltre, molti programmi non aprono il file
NEAR_MAX_PATH = 240
NAME_FIELDS = ("title", "artist", "album_artist", "album")
ARTIST_FIELDS = ("artist", "album_artist")
NUMBERED_TITLE = re.compile(r"^\s*0*(\d{1,3})\s*[-–._]\s+(\S.*)$")
FILE_NUMBER = re.compile(r"^\s*(?:(\d{1,2})-)?(\d{1,3})(?=[\s._-])")    # "05 - …", "05. …", "1-05 - …" (disco 1)
MANY = 15                                             # quanti nomi o brani si elencano nel dettaglio
MP3_TOP = 315                    # kbps: da qui un MP3 è "a 320" (i 320 kbps veri a volte si leggono un po' sotto)
BITRATE_MARGIN = 16              # kbps: due MP3 sono di qualità diversa solo con almeno questa differenza
SAME_LENGTH = 3                  # secondi: due brani con lo stesso titolo e durate così vicine sono la stessa registrazione


# --------------------------------------------------------------------------- i brani visti dalle regole

class RuleView:
    """Copie dei brani: selected quelli controllati, all anche il resto della musica (context), quando si controlla
    una parte. Le regole lavorano su queste copie; apply ci scrive le correzioni proposte, così le regole dopo le
    vedono come già fatte. I brani veri non cambiano."""

    def __init__(self, tracks: list, context: list = None) -> None:
        self.by_path = {}
        self.selected = []
        self.all = []
        for track in tracks:
            copy = self._copy(track)
            self.by_path[str(track.path)] = copy
            self.selected.append(copy)
            self.all.append(copy)
        for track in context or []:
            if str(track.path) not in self.by_path:
                copy = self._copy(track)
                self.by_path[str(track.path)] = copy
                self.all.append(copy)
        self.partial = len(self.all) > len(self.selected)
        assign_groups(self.all)

    @staticmethod
    def _copy(track):
        result = replace(track, tags=track.tags.copy(), group_key=None)
        return result

    def apply(self, issues: list) -> None:
        """Le correzioni dei tag dei problemi, sulle copie; poi gli album si raggruppano di nuovo."""
        changed = False
        for issue in issues:
            if issue.fix is not None and issue.fix.action == FIX_TAGS:
                for path, values in issue.fix.changes:
                    track = self.by_path.get(str(path))
                    if track is not None:
                        for name, value in values.items():
                            if name not in OLD_TAG_NAMES:
                                setattr(track.tags, name, value)
                                changed = True
        if changed:
            assign_groups(self.all)

    def selected_paths(self) -> set:
        result = set()
        for track in self.selected:
            result.add(str(track.path))
        return result

    def selected_albums(self) -> dict:
        """{album_key: tutti i brani dell'album (anche quelli non controllati)} degli album dei brani controllati."""
        wanted = set()
        for track in self.selected:
            wanted.add(track.album_key)
        groups = group_by_album(self.all)
        result = {}
        for key, album_tracks in groups.items():
            if key in wanted:
                result[key] = album_tracks
        return result


def _changes_list(wanted: dict) -> list:
    """{percorso: {campo: valore}} -> [(percorso, valori)], nell'ordine in cui sono arrivati."""
    result = []
    for path, values in wanted.items():
        if values:
            result.append((path, values))
    return result


def _set(wanted: dict, track, name: str, value) -> None:
    if getattr(track.tags, name) != value:
        wanted.setdefault(track.path, {})[name] = value


def _names_line(names: list) -> str:
    quoted = []
    for name in names[:MANY]:
        quoted.append(f"\"{name}\"")
    result = ", ".join(quoted)
    if len(names) > MANY:
        result += f" e altri {len(names) - MANY}"
    return result


# --------------------------------------------------------------------------- livello 1: file

def detect_unsupported_formats(tracks: list) -> list:
    """R18: i file musicali che non sono MP3, FLAC o M4A (D-7)."""
    by_format = {}
    for track in tracks:
        suffix = track.path.suffix.lower()
        if suffix not in SUPPORTED_MUSIC:
            by_format.setdefault(suffix.lstrip(".").upper(), []).append(track.path)
    issues = []
    if by_format:
        files = []
        parts = []
        for name in sorted(by_format):
            files += by_format[name]
            parts.append(f"{name} {len(by_format[name])}")
        issues.append(Issue(
            KIND_FORMAT, SEVERITY_MEDIUM, f"{_tracks_text(len(files))} in un formato non supportato ({', '.join(parts)})",
            "Il programma lavora con MP3, FLAC e M4A. Gli altri formati non si inviano all'iPhone come si deve: l'app "
            "Musica non suona OGG, Opus e WMA, e in WAV e AIFF i tag (titolo, artista, album) non arrivano.",
            files, rule_id="R18"))
    return issues


def long_path_files(tracks: list) -> tuple:
    """(percorsi troppo lunghi, percorsi vicini al limite)."""
    too_long = []
    near = []
    for track in tracks:
        length = len(str(track.path))
        if length >= MAX_PATH:
            too_long.append(track.path)
        elif length >= NEAR_MAX_PATH:
            near.append(track.path)
    result = (too_long, near)
    return result


def detect_long_paths(tracks: list) -> list:
    """R19: percorsi oltre il limite di Windows (260 caratteri: molti programmi non aprono il file, e il programma
    lo vede illeggibile) o vicini (240)."""
    too_long, near = long_path_files(tracks)
    issues = []
    if too_long:
        issues.append(Issue(
            KIND_UNREADABLE, SEVERITY_HIGH, f"{_tracks_text(len(too_long))} con il percorso troppo lungo",
            f"Il percorso completo (cartelle + nome del file) supera i {MAX_PATH} caratteri, il limite di Windows: "
            "molti programmi non aprono questi file, e copiarli o inviarli può non riuscire.", too_long,
            rule_id="R19.1"))
    if near:
        issues.append(Issue(
            KIND_UNREADABLE, SEVERITY_LOW, f"{_tracks_text(len(near))} con il percorso vicino al limite",
            f"Il percorso completo supera i {NEAR_MAX_PATH} caratteri: un nome di cartella un po' più lungo lo porta "
            f"oltre il limite di Windows ({MAX_PATH}).", near, rule_id="R19.2"))
    return issues


# --------------------------------------------------------------------------- livello 2: campi del brano

def _title_without_prefix(track) -> str:
    """Il titolo senza il numero di traccia ("05 - Titolo", con 5 il numero del brano) o senza l'artista davanti
    ("Artista - Titolo"); "" se non c'è niente da togliere."""
    title = track.tags.title or ""
    result = ""
    match = NUMBERED_TITLE.match(title)
    if match and track.tags.track_number and int(match.group(1)) == track.tags.track_number:
        result = match.group(2).strip()
    artist = track.tags.artist or ""
    prefix = f"{artist} - "
    if not result and artist and len(title) > len(prefix) and fold(title[:len(prefix)], LEVEL_CASE) == \
            fold(prefix, LEVEL_CASE):
        result = title[len(prefix):].strip()
    return result


def detect_title_prefixes(tracks: list) -> list:
    """R20: titoli con davanti il numero di traccia o l'artista."""
    changes = []
    for track in tracks:
        if not track.error:
            title = _title_without_prefix(track)
            if title:
                changes.append((track.path, {"title": title}))
    issues = []
    if changes:
        files = []
        for path, _values in changes:
            files.append(path)
        issues.append(Issue(
            KIND_MISSING_TAGS, SEVERITY_LOW, f"{_tracks_text(len(changes))} con il numero o l'artista nel titolo",
            "Il titolo comincia con il numero di traccia (\"05 - Titolo\") o con il nome dell'artista (\"Artista - "
            "Titolo\"): sull'iPhone si vede due volte. La correzione lascia solo il titolo.", files,
            Fix(FIX_TAGS, "Togli numero e artista dal titolo", changes=changes), rule_id="R20"))
    return issues


def detect_spaces(tracks: list) -> list:
    """R21: spazi all'inizio, alla fine o doppi, e lettere accentate salvate in due modi diversi (D-3)."""
    changes = []
    for track in tracks:
        if not track.error:
            wanted = {}
            for name in NAME_FIELDS:
                value = getattr(track.tags, name) or ""
                cleaned = clean_spaces(value)
                if cleaned != value:
                    wanted[name] = cleaned
            if wanted:
                changes.append((track.path, wanted))
    issues = []
    if changes:
        files = []
        for path, _values in changes:
            files.append(path)
        issues.append(Issue(
            KIND_MISSING_TAGS, SEVERITY_LOW, f"{_tracks_text(len(changes))} con spazi in più nei tag",
            "Titolo, artista, artista dell'album o album hanno spazi all'inizio, alla fine o doppi (o una lettera "
            "accentata salvata in un modo diverso dal solito, che a schermo non si vede). Il programma li considera "
            "uguali agli altri, ma l'iPhone tiene la grafia del primo brano che riceve: meglio che sia pulita.",
            files, Fix(FIX_TAGS, "Togli gli spazi in più", changes=changes), rule_id="R21"))
    return issues


def detect_mojibake(tracks: list) -> list:
    """R22: caratteri rovinati da una codifica sbagliata ("PerchÃ©"): con la correzione quando il testo giusto è
    certo, a mano quando c'è il carattere "�" (l'originale è perso)."""
    changes = []
    lost = []
    for track in tracks:
        if not track.error:
            wanted = {}
            broken = False
            for name in NAME_FIELDS:
                value = getattr(track.tags, name) or ""
                repaired = repaired_mojibake(value)
                if repaired:
                    wanted[name] = repaired
                elif REPLACEMENT_CHAR in value:
                    broken = True
            if wanted:
                changes.append((track.path, wanted))
            if broken:
                lost.append(track.path)
    issues = []
    if changes:
        files = []
        for path, _values in changes:
            files.append(path)
        issues.append(Issue(
            KIND_MISSING_TAGS, SEVERITY_MEDIUM, f"{_tracks_text(len(changes))} con lettere accentate rovinate",
            "Testi come \"PerchÃ©\" invece di \"Perché\": il tag è stato scritto con una codifica e letto con un'altra. "
            "Sull'iPhone diventano un artista o un album in più. La correzione rimette le lettere giuste.", files,
            Fix(FIX_TAGS, "Rimetti le lettere accentate", changes=changes), rule_id="R22.1"))
    if lost:
        issues.append(Issue(
            KIND_MISSING_TAGS, SEVERITY_MEDIUM, f"{_tracks_text(len(lost))} con il carattere \"{REPLACEMENT_CHAR}\" nei tag",
            f"Al posto di qualche lettera (di solito accentata) c'è \"{REPLACEMENT_CHAR}\": la lettera giusta è persa e "
            "il programma non la può indovinare.", lost, rule_id="R22.2"))
    return issues


# --------------------------------------------------------------------------- livello 3: nomi

def _name_usage(tracks: list, key_of) -> dict:
    """{chiave: ([grafie in ordine], {grafia: brani}, {percorso dei brani})} per i nomi di artista e artista
    dell'album; ogni brano conta una volta per grafia."""
    result = {}
    for track in tracks:
        seen = set()
        for name in ARTIST_FIELDS:
            value = getattr(track.tags, name) or ""
            if value and value not in seen:
                seen.add(value)
                key = key_of(value)
                if key:
                    spellings, counts, paths = result.setdefault(key, ([], {}, set()))
                    if value not in counts:
                        spellings.append(value)
                        counts[value] = 0
                    counts[value] += 1
                    paths.add(str(track.path))
    return result


def _rename_changes(tracks: list, spellings: set, chosen: str) -> list:
    """Le correzioni che scrivono chosen al posto di ognuna delle grafie, in artista e artista dell'album."""
    wanted = {}
    for track in tracks:
        for name in ARTIST_FIELDS:
            value = getattr(track.tags, name) or ""
            if value in spellings and value != chosen:
                wanted.setdefault(track.path, {})[name] = chosen
    result = _changes_list(wanted)
    return result


def detect_spelling_variants(view: RuleView) -> list:
    """R23: lo stesso nome d'artista scritto con maiuscole, accenti o spazi diversi, in tutta la musica (D-1, D-2,
    D-3). Vince la grafia con le iniziali maiuscole più usata; con accenti diversi ("Perché"/"Perchè") il problema
    dice di controllare."""
    usage = _name_usage(view.all, lambda value: fold(value, LEVEL_ACCENTS))
    selected = view.selected_paths()
    issues = []
    number = 0
    for key in sorted(usage):
        spellings, counts, paths = usage[key]
        if len(spellings) > 1 and paths & selected:
            number += 1
            choice = choose_spelling(spellings, counts, POLICY_MOST)
            chosen = choice.spelling
            others = []
            for spelling in spellings:
                if spelling != chosen:
                    others.append(spelling)
            changes = _rename_changes(view.all, set(spellings), chosen)
            files = []
            for path, _values in changes:
                files.append(path)
            lines = []
            for spelling in spellings:
                lines.append(f"\"{spelling}\" ({_tracks_text(counts[spelling])})")
            detail = (f"Lo stesso nome compare come {', '.join(lines)}. Il programma li mostra insieme, ma l'iPhone "
                      "tiene la grafia del primo brano che riceve e non la cambia più: meglio una grafia sola. Vince "
                      "quella con le iniziali maiuscole, la più usata.")
            title = f"\"{chosen}\" scritto anche come {_names_line(others)}"
            severity = SEVERITY_MEDIUM
            if choice.accents_differ:
                title = f"Accenti diversi: {title}"
                detail += (" Attenzione: le grafie hanno accenti diversi e il programma non sa quale è giusto: ha "
                           f"scelto \"{chosen}\". Controlla prima di applicare.")
                severity = SEVERITY_LOW
            issues.append(Issue(KIND_NAMES, severity, title, detail, files,
                                Fix(FIX_TAGS, f"Scrivi ovunque \"{chosen}\"", changes=changes),
                                rule_id=f"R23.{number}"))
    return issues


# --------------------------------------------------------------------------- livello 4: coerenza dell'album

def _album_label(key: tuple) -> str:
    result = f"{key[0]} — {key[1]}"
    return result


def _distinct(values: list) -> list:
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


def detect_album_name_spellings(view: RuleView) -> list:
    """R24: il nome dell'album scritto in modi diversi (maiuscole, accenti, spazi) nello stesso album: vince il più
    usato, a parità il primo nell'ordine dei brani (D-9)."""
    issues = []
    number = 0
    albums = view.selected_albums()
    for key in sorted(albums, key=lambda k: (k[0].casefold(), k[1].casefold())):
        album_tracks = albums[key]
        values = []
        counts = {}
        for track in album_tracks:
            value = track.tags.album or ""
            if value:
                values.append(value)
                counts[value] = counts.get(value, 0) + 1
        spellings = _distinct(values)
        if len(spellings) > 1:
            number += 1
            chosen = choose_spelling(spellings, counts, POLICY_MOST, capitals=False).spelling
            wanted = {}
            for track in album_tracks:
                if track.tags.album and track.tags.album != chosen:
                    _set(wanted, track, "album", chosen)
            changes = _changes_list(wanted)
            others = []
            for spelling in spellings:
                if spelling != chosen:
                    others.append(spelling)
            issues.append(Issue(
                KIND_SPLIT, SEVERITY_MEDIUM, f"{_album_label(key)}: il nome dell'album scritto anche come "
                f"{_names_line(others)}",
                "I brani dello stesso album hanno il nome scritto con maiuscole, accenti o spazi diversi. L'iPhone tiene "
                "la grafia del primo brano che riceve: meglio una sola. Vince la più usata nell'album.",
                [track.path for track in album_tracks],
                Fix(FIX_TAGS, f"Album \"{chosen}\" su tutti i brani", changes=changes), rule_id=f"R24.{number}"))
    return issues


def detect_album_artist_spellings(view: RuleView) -> list:
    """R25 (D-1): l'artista dell'album identico su tutti i brani dell'album, anche fra le grafie di "artisti vari"
    ("AA.VV." e "Artisti Vari") e sui brani dove è vuoto. Vince la grafia con le iniziali maiuscole, a parità la
    prima nell'ordine dei brani."""
    issues = []
    number = 0
    albums = view.selected_albums()
    for key in sorted(albums, key=lambda k: (k[0].casefold(), k[1].casefold())):
        album_tracks = albums[key]
        values = []
        empty = 0
        for track in album_tracks:
            if track.tags.album_artist:
                values.append(track.tags.album_artist)
            else:
                empty += 1
        spellings = _distinct(values)
        if len(spellings) > 1 or (spellings and empty):
            number += 1
            chosen = choose_spelling(spellings, policy=POLICY_FIRST).spelling
            wanted = {}
            for track in album_tracks:
                _set(wanted, track, "album_artist", chosen)
            changes = _changes_list(wanted)
            parts = []
            if len(spellings) > 1:
                parts.append("scritto in modi diversi: " + _names_line(spellings))
            if empty:
                parts.append(f"vuoto su {_tracks_text(empty)}")
            issues.append(Issue(
                KIND_SPLIT, SEVERITY_HIGH if len(spellings) > 1 else SEVERITY_MEDIUM,
                f"{_album_label(key)}: artista dell'album {'; '.join(parts)}",
                "L'artista dell'album deve essere identico su tutti i brani dell'album, anche nelle maiuscole: con "
                "grafie diverse (per esempio \"AA.VV.\" e \"Artisti Vari\") l'iPhone divide l'album in due. Vince la "
                "grafia con le iniziali maiuscole; i brani senza artista dell'album lo ricevono.",
                [track.path for track in album_tracks],
                Fix(FIX_TAGS, f"Artista dell'album \"{chosen}\" su tutti i brani", changes=changes),
                rule_id=f"R25.{number}"))
    return issues


def _single_artist(album_tracks: list) -> str:
    """L'artista dei brani, se è lo stesso (identico) su tutti; "" altrimenti."""
    artists = set()
    for track in album_tracks:
        artists.add(track.tags.artist or "")
    result = ""
    if len(artists) == 1:
        result = artists.pop()
    return result


def detect_album_artist_from_artist(view: RuleView) -> list:
    """R26 (D-1, D-9): un album con tutti i brani dello stesso artista prende quell'artista come artista dell'album,
    quando l'artista dell'album è vuoto, o è "artisti vari" (una compilation segnata per sbaglio: si toglie anche la
    spunta compilation)."""
    issues = []
    number = 0
    albums = view.selected_albums()
    for key in sorted(albums, key=lambda k: (k[0].casefold(), k[1].casefold())):
        album_tracks = albums[key]
        artist = _single_artist(album_tracks)
        album_artists = set()
        for track in album_tracks:
            album_artists.add(track.tags.album_artist or "")
        empty = album_artists == {""}
        various = len(album_artists) == 1 and is_various_artists(next(iter(album_artists))) and len(album_tracks) > 1
        if artist and key[1] != UNKNOWN_ALBUM and (empty or various):
            number += 1
            wanted = {}
            for track in album_tracks:
                _set(wanted, track, "album_artist", artist)
                if various:
                    _set(wanted, track, "compilation", False)
            if various:
                title = f"{_album_label(key)}: \"artisti vari\" ma i brani sono tutti di {artist}"
                detail = ("L'artista dell'album dice che è una compilation, ma tutti i brani sono dello stesso artista: "
                          "sull'iPhone l'album finisce tra le compilation invece che sotto l'artista. La correzione "
                          f"mette \"{artist}\" come artista dell'album e toglie la spunta Compilation.")
                severity = SEVERITY_MEDIUM
            else:
                title = f"{_album_label(key)}: senza artista dell'album"
                detail = ("Nessun brano ha l'artista dell'album e sono tutti dello stesso artista: la correzione lo "
                          "scrive anche come artista dell'album, così l'album resta intero anche se un brano un "
                          "giorno avrà un ospite.")
                severity = SEVERITY_LOW
            issues.append(Issue(
                KIND_SPLIT, severity, title, detail, [track.path for track in album_tracks],
                Fix(FIX_TAGS, f"Artista dell'album \"{artist}\"", changes=_changes_list(wanted)),
                rule_id=f"R26.{number}"))
    return issues


def detect_compilation_flags(view: RuleView) -> list:
    """R27: la spunta Compilation uguale su tutti i brani dell'album e d'accordo con l'artista dell'album: accesa
    con "artisti vari", spenta se i brani sono tutti dello stesso artista, altrimenti come la maggior parte dei brani."""
    issues = []
    number = 0
    albums = view.selected_albums()
    for key in sorted(albums, key=lambda k: (k[0].casefold(), k[1].casefold())):
        album_tracks = albums[key]
        flags = []
        album_artist = ""
        for track in album_tracks:
            flags.append(bool(track.tags.compilation))
            if not album_artist and track.tags.album_artist:
                album_artist = track.tags.album_artist
        various = bool(album_artist) and is_various_artists(album_artist)
        single = bool(_single_artist(album_tracks))
        on = flags.count(True)
        if various:
            target = True
            why = f"l'artista dell'album è \"{album_artist}\": è una compilation"
        elif single:
            target = False
            why = "i brani sono tutti dello stesso artista: non è una compilation"
        else:
            target = on * 2 >= len(flags)
            why = "vale quello che ha la maggior parte dei brani"
        wanted = {}
        for track in album_tracks:
            _set(wanted, track, "compilation", target)
        changes = _changes_list(wanted)
        if changes and key[1] != UNKNOWN_ALBUM:
            number += 1
            mixed = 0 < on < len(flags)
            if mixed:
                title = f"{_album_label(key)}: la spunta Compilation c'è su {on} brani su {len(flags)}"
            elif target:
                title = f"{_album_label(key)}: manca la spunta Compilation"
            else:
                title = f"{_album_label(key)}: spunta Compilation su un album di un solo artista"
            if target:
                action = f"La correzione la accende su tutti i brani ({why})."
                described = "Compilation accesa su tutti i brani"
            else:
                action = f"La correzione la spegne su tutti i brani ({why})."
                described = "Compilation spenta su tutti i brani"
            issues.append(Issue(
                KIND_SPLIT, SEVERITY_MEDIUM if mixed or target else SEVERITY_LOW, title,
                "Sull'iPhone la spunta Compilation decide se l'album sta tra le compilation; diversa tra i brani, "
                f"l'album può dividersi. {action}", [track.path for track in album_tracks],
                Fix(FIX_TAGS, described, changes=changes), rule_id=f"R27.{number}"))
    return issues


def detect_phone_merges(view: RuleView) -> list:
    """R28: album diversi sul PC che l'iPhone unisce, perché per lui gli zeri davanti ai numeri non contano
    ("Raccolta 01" = "Raccolta 1", library.phone_group_key): l'album sull'iPhone prende il nome arrivato prima. La
    correzione scrive su tutti il nome più usato."""
    groups = group_by_album(view.all)
    by_phone = {}
    for key in groups:
        if key[1] != UNKNOWN_ALBUM:
            phone_key = (phone_group_key(key[0]), phone_group_key(key[1]))
            by_phone.setdefault(phone_key, []).append(key)
    selected = view.selected_paths()
    issues = []
    number = 0
    for phone_key in sorted(by_phone):
        keys = by_phone[phone_key]
        album_tracks = []
        for key in keys:
            album_tracks += groups[key]
        touched = False
        for track in album_tracks:
            if str(track.path) in selected:
                touched = True
        if len(keys) > 1 and touched:
            number += 1
            counts = {}
            spellings = []
            for track in album_tracks:
                value = track.tags.album or ""
                if value not in counts:
                    spellings.append(value)
                    counts[value] = 0
                counts[value] += 1
            chosen = choose_spelling(spellings, counts, POLICY_MOST, capitals=False).spelling
            wanted = {}
            for track in album_tracks:
                _set(wanted, track, "album", chosen)
            names = []
            for key in keys:
                names.append(_album_label(key))
            issues.append(Issue(
                KIND_SPLIT, SEVERITY_HIGH, f"\"{chosen}\": {len(keys)} album che sull'iPhone diventano uno",
                f"Sul PC sono album diversi ({'; '.join(names)}), ma l'iPhone non conta gli zeri davanti ai numeri "
                "(\"01\" = \"1\") e li mette in un album solo, con il nome arrivato per primo. Se sono lo stesso album, "
                f"la correzione scrive \"{chosen}\" su tutti.", [track.path for track in album_tracks],
                Fix(FIX_TAGS, f"Album \"{chosen}\" su tutti i brani", changes=_changes_list(wanted)),
                rule_id=f"R28.{number}"))
    return issues


def _by_format(album_tracks: list) -> dict:
    result = {}
    for track in album_tracks:
        result.setdefault(track.path.suffix.casefold(), []).append(track)
    return result


def _most_common_number(values: list) -> int:
    """Il valore più frequente tra quelli non vuoti; a parità il più alto; 0 se non ce ne sono."""
    counts = {}
    for value in values:
        if value:
            counts[value] = counts.get(value, 0) + 1
    result = 0
    best = None
    for value, count in counts.items():
        rank = (count, value)
        if best is None or rank > best:
            best = rank
            result = value
    return result


def detect_track_numbers(view: RuleView) -> list:
    """R30 (a mano): in un album di più dischi brani senza numero del disco (sull'iPhone si mescolano). R34
    (informazione): numero di traccia più alto del totale, numero del disco più alto del numero di dischi. R31
    (informazione, con la correzione): il totale delle tracce diverso tra i brani dello stesso disco, il numero di
    dischi diverso tra i brani dell'album."""
    issues = []
    number = 0
    albums = view.selected_albums()
    for key in sorted(albums, key=lambda k: (k[0].casefold(), k[1].casefold())):
        if key[1] != UNKNOWN_ALBUM and not cue.all_images(albums[key]):
            for suffix, copy in sorted(_by_format(albums[key]).items()):
                manual, over, changes = _numbers_of_copy(copy)
                files = [track.path for track in copy]
                label = _album_label(key) + (f" ({suffix.lstrip('.')})" if len(_by_format(albums[key])) > 1 else "")
                if manual:
                    number += 1
                    issues.append(Issue(
                        KIND_FEW_TRACKS, SEVERITY_MEDIUM, f"{label}: brani senza numero del disco",
                        " ".join(manual), files, rule_id=f"R30.{number}"))
                if over:
                    number += 1
                    issues.append(Issue(
                        KIND_FEW_TRACKS, SEVERITY_LOW, f"{label}: numero più alto del totale",
                        over, files, rule_id=f"R34.{number}"))
                if changes:
                    number += 1
                    issues.append(Issue(
                        KIND_FEW_TRACKS, SEVERITY_LOW, f"{label}: totale delle tracce o dei dischi diverso tra i brani",
                        "Il totale delle tracce (o il numero di dischi) cambia da un brano all'altro dello stesso disco: "
                        "la correzione scrive su tutti il valore più frequente.", files,
                        Fix(FIX_TAGS, "Lo stesso totale su tutti i brani", changes=changes), rule_id=f"R31.{number}"))
    return issues


def _numbers_of_copy(copy: list) -> tuple:
    """(frasi dei problemi da correggere a mano, frase dei numeri oltre il totale, correzioni dei totali) di una
    copia dell'album (un formato)."""
    manual = []
    discs = set()
    no_disc = 0
    for track in copy:
        if track.tags.disc_number:
            discs.add(track.tags.disc_number)
        else:
            no_disc += 1
    if no_disc and any(disc > 1 for disc in discs):
        manual.append(f"L'album ha più dischi, ma {_tracks_text(no_disc)} non ha il numero del disco: sull'iPhone "
                      "finiscono nel disco 1, mescolati.")
    over = []
    for track in copy:
        tags = track.tags
        if tags.track_number and tags.track_total and tags.track_number > tags.track_total:
            over.append(f"{tags.title or track.path.name} (traccia {tags.track_number} di {tags.track_total})")
        elif tags.disc_number and tags.disc_total and tags.disc_number > tags.disc_total:
            over.append(f"{tags.title or track.path.name} (disco {tags.disc_number} di {tags.disc_total})")
    over_text = ""
    if over:
        shown = "; ".join(over[:MANY]) + ("…" if len(over) > MANY else "")
        over_text = f"Numero più alto del totale: {shown}. Sull'iPhone si vede solo \"traccia 9 di 8\"."
    wanted = {}
    by_disc = {}
    for track in copy:
        by_disc.setdefault(track.tags.disc_number or 1, []).append(track)
    for disc_tracks in by_disc.values():
        totals = []
        for track in disc_tracks:
            totals.append(track.tags.track_total)
        total = _most_common_number(totals)
        if total and len(set(totals)) > 1:
            for track in disc_tracks:
                _set(wanted, track, "track_total", total)
    disc_totals = []
    for track in copy:
        disc_totals.append(track.tags.disc_total)
    disc_total = _most_common_number(disc_totals)
    if disc_total and len(set(disc_totals)) > 1:
        for track in copy:
            _set(wanted, track, "disc_total", disc_total)
    result = (manual, over_text, _changes_list(wanted))
    return result


def numbers_from_file_names(copy: list) -> dict:
    """{brano: (disco o None, numero)} dai nomi dei file ("05 - Titolo.mp3"), se ogni file ha il suo numero e non ce
    ne sono due uguali (per disco); {} altrimenti."""
    found = {}
    places = set()
    usable = True
    for track in copy:
        match = FILE_NUMBER.match(track.path.stem)
        if match is None:
            usable = False
        else:
            disc = int(match.group(1)) if match.group(1) else None
            place = (disc or track.tags.disc_number or 1, int(match.group(2)))
            if place in places or place[1] == 0:
                usable = False
            places.add(place)
            found[id(track)] = (disc, int(match.group(2)))
    result = found if usable else {}
    return result


def _numbers_fix(copy: list, numbers: dict) -> list:
    """Le correzioni che scrivono i numeri presi dai nomi dei file (e il totale, se è più basso del numero più alto)."""
    highest = 0
    for _disc, value in numbers.values():
        highest = max(highest, value)
    wanted = {}
    for track in copy:
        disc, value = numbers[id(track)]
        _set(wanted, track, "track_number", value)
        if disc is not None:
            _set(wanted, track, "disc_number", disc)
        if track.tags.track_total and track.tags.track_total < highest:
            _set(wanted, track, "track_total", highest)
    result = _changes_list(wanted)
    return result


def detect_number_clashes(view: RuleView) -> list:
    """R29: nello stesso album e formato, lo stesso disco e numero di traccia con titoli diversi: numeri sbagliati
    (per esempio quelli degli album originali in una raccolta) o due album veri sotto lo stesso nome (due "Greatest
    Hits", due edizioni). Se i nomi dei file hanno un numero diverso per ogni brano, la correzione prende quello. Gira
    prima del conto dei brani mancanti (R9), che così conta sui numeri giusti. Con lo stesso titolo è R8."""
    issues = []
    number = 0
    albums = view.selected_albums()
    for key in sorted(albums, key=lambda k: (k[0].casefold(), k[1].casefold())):
        if key[1] != UNKNOWN_ALBUM:
            clashes = []
            files = []
            folders = set()
            changes = []
            for _suffix, copy in sorted(_by_format(albums[key]).items()):
                copy_clashes = 0
                by_number = {}
                for track in copy:
                    if not track.error and track.tags.track_number:
                        place = (track.tags.disc_number or 1, track.tags.track_number)
                        by_number.setdefault(place, []).append(track)
                for place in sorted(by_number):
                    same_place = by_number[place]
                    titles = set()
                    for track in same_place:
                        titles.add(fold(track.tags.title, LEVEL_PUNCT))
                    if len(titles) > 1:
                        names = []
                        for track in same_place:
                            names.append(f"«{track.tags.title}»")
                            files.append(track.path)
                            folders.add(track.path.parent)
                        prefix = f"{place[0]}-{place[1]}" if place[0] > 1 else str(place[1])
                        clashes.append(f"{prefix}: {', '.join(names)}")
                        copy_clashes += 1
                if copy_clashes:
                    from_names = numbers_from_file_names(copy)
                    if from_names:
                        changes += _numbers_fix(copy, from_names)
            if clashes:
                number += 1
                shown = "; ".join(clashes[:MANY]) + ("…" if len(clashes) > MANY else "")
                hint = (f" I brani sono in {len(folders)} cartelle: è probabile che siano due album con lo stesso nome."
                        if len(folders) > 1 else "")
                detail = (f"Nello stesso album lo stesso numero di traccia (e disco) ha titoli diversi: {shown}.{hint} "
                          "Sull'iPhone l'album ha i brani mescolati, e i brani che mancano non si possono contare.")
                fix = None
                if changes:
                    detail += (" I nomi dei file hanno invece un numero diverso per ogni brano (\"05 - …\"): la "
                               "correzione scrive quello come numero di traccia.")
                    fix = Fix(FIX_TAGS, "Numero di traccia dal nome del file", changes=changes)
                issues.append(Issue(
                    KIND_FEW_TRACKS, SEVERITY_MEDIUM,
                    f"{_album_label(key)}: {len(clashes)} numeri di traccia usati da brani diversi", detail, files, fix,
                    rule_id=f"R29.{number}"))
    return issues


# --------------------------------------------------------------------------- livello 6: copie dello stesso album

@lru_cache(maxsize=4096)
def _mp3_bitrate(path: str) -> int:
    """Il bitrate di un MP3 in kbps (la media, per i VBR); 0 se non si legge."""
    from mutagen import MutagenError
    from mutagen.mp3 import MP3
    try:
        result = int(MP3(path).info.bitrate // 1000)
    except (MutagenError, OSError, ValueError):
        result = 0
    return result


def mp3_bitrate(track) -> int:
    result = _mp3_bitrate(str(track.path))
    return result


def album_copies(album_tracks: list) -> list:
    """Le copie di un album: i suoi brani divisi per cartella dell'album (library.album_folder: CD1 e CD2 sono la
    stessa) e per formato. [(cartella, estensione, [brani])], in ordine."""
    by_copy = {}
    for track in album_tracks:
        key = (album_folder(track.path), track.path.suffix.casefold())
        by_copy.setdefault(key, []).append(track)
    result = []
    for (folder, suffix), tracks in sorted(by_copy.items()):
        result.append((folder, suffix, tracks))
    return result


def copy_quality(suffix: str, tracks: list) -> tuple:
    """(rango, kbps, nome) della qualità di una copia: FLAC (rango 2) meglio degli MP3 (rango 1, poi il bitrate, la
    mediana dei brani); gli altri formati (None) non si confrontano."""
    if suffix == ".flac":
        result = (2, 0, "FLAC")
    elif suffix == ".mp3":
        rates = []
        for track in tracks:
            rate = mp3_bitrate(track)
            if rate:
                rates.append(rate)
        rates.sort()
        rate = rates[len(rates) // 2] if rates else 0
        result = (1, rate, f"MP3 {rate} kbps") if rate else None
    else:
        result = None
    return result


def _better(first: tuple, second: tuple) -> bool:
    """La qualità first è migliore di second (FLAC di un MP3; un MP3 di un altro con almeno BITRATE_MARGIN in più)."""
    if first[0] != second[0]:
        result = first[0] > second[0]
    else:
        result = first[1] >= second[1] + BITRATE_MARGIN
    return result


def _song_keys(tracks: list) -> set:
    """Le canzoni di una copia: il titolo senza aggiunte (scan.title_core)."""
    from .scan import title_core
    result = set()
    for track in tracks:
        key = title_core(track.tags.title)
        if key:
            result.add(key)
    return result


def _song_lengths(tracks: list) -> dict:
    """{canzone (scan.title_core): [durate in secondi]} di una copia."""
    from .scan import title_core
    result = {}
    for track in tracks:
        key = title_core(track.tags.title)
        if key:
            result.setdefault(key, []).append(track.length or 0.0)
    return result


def _close_length(lengths: list, others: list) -> bool:
    """Una delle durate è vicina a una delle altre (SAME_LENGTH); una durata sconosciuta (0) va bene con tutte."""
    result = False
    for length in lengths:
        for other in others:
            if not length or not other or abs(length - other) <= SAME_LENGTH:
                result = True
    return result


def same_recordings(first: list, second: list) -> list:
    """Le canzoni che due copie hanno in comune come stessa registrazione: stesso titolo (senza le aggiunte) e durata
    entro SAME_LENGTH secondi. Due concerti con la stessa scaletta hanno i titoli uguali ma le durate diverse."""
    one = _song_lengths(first)
    two = _song_lengths(second)
    result = []
    for key in sorted(one):
        if key in two and _close_length(one[key], two[key]):
            result.append(key)
    return result


def _same_songs(first: list, second: list) -> list:
    """Le registrazioni in comune (same_recordings) se sono almeno metà delle canzoni della copia più piccola: le due
    copie sono lo stesso album. Altrimenti [] (dischi diversi di un cofanetto, concerti diversi, raccolte diverse)."""
    common = same_recordings(first, second)
    smaller = min(len(_song_keys(first)), len(_song_keys(second)))
    result = common if smaller > 0 and len(common) * 2 >= smaller else []
    return result


def album_parts(tracks: list) -> dict:
    """{percorso del file (str): la cartella della sua copia dell'album}. Come library.album_folder, ma le cartelle
    dello stesso album e formato che sono dischi diversi diventano una copia sola, con il nome della prima: tag Disco
    diversi e senza dischi in comune ("Concerto 1" disco 1, "Concerto 2" disco 2) o, se una non ha il tag Disco,
    canzoni diverse (_same_songs). Le stesse canzoni (o lo stesso disco) in due cartelle restano due copie; FLAC e MP3
    sempre. Unisce soltanto: niente che library.album_folder mette insieme si divide."""
    albums = {}
    for track in tracks:
        albums.setdefault((track.album_key, track.path.suffix.lower()), []).append(track)
    result = {}
    for album_tracks in albums.values():
        result.update(_disc_parts(album_tracks))
    return result


def _disc_parts(album_tracks: list) -> dict:
    folders = {}
    for track in album_tracks:
        folders.setdefault(album_folder(track.path), []).append(track)
    groups = []                     # [(cartella che dà il nome, [brani di ogni sua cartella])]
    for folder in sorted(folders):
        members = folders[folder]
        chosen = None
        for group in groups:
            if chosen is None and _other_disc_of_all(group[1], members):
                chosen = group
        if chosen is None:
            groups.append((folder, [members]))
        else:
            chosen[1].append(members)
    result = {}
    for folder, parts in groups:
        for members in parts:
            for track in members:
                result[str(track.path)] = folder
    return result


def _other_disc_of_all(parts: list, members: list) -> bool:
    """members (i brani di una cartella) è un altro disco rispetto a ognuna delle cartelle parts: una copia di una di
    loro non entra nel gruppo, anche se è un disco diverso da un'altra."""
    result = True
    for part in parts:
        if not _other_disc(part, members):
            result = False
    return result


def _other_disc(first: list, second: list) -> bool:
    one = _disc_set(first)
    two = _disc_set(second)
    if one and two:
        result = not (one & two)
    else:
        result = not _same_songs(first, second)
    return result


def _disc_set(tracks: list) -> set:
    result = set()
    for track in tracks:
        if track.tags.disc_number:
            result.add(track.tags.disc_number)
    return result


def _inside(folder: str, outer: str) -> bool:
    """La cartella folder è outer o sta dentro outer (a qualsiasi livello), senza badare a maiuscole e barre."""
    from pathlib import PureWindowsPath
    path = PureWindowsPath(folder)
    target = str(PureWindowsPath(outer)).casefold()
    result = str(path).casefold() == target
    for parent in path.parents:
        if str(parent).casefold() == target:
            result = True
    return result


def _same_release(folder: str, other_folder: str, folders: list) -> bool:
    """Due copie stanno dentro la cartella dello stesso album: una dentro l'altra, o tutte e due dentro la cartella di
    una terza copia (i dischi di un cofanetto con nomi che library.album_folder non riconosce: "Disc BR 3 - Pulse",
    "Disc BR 4\\01 - Venice Concert 1989"). Due copie in posti separati no."""
    result = False
    for outer in folders:
        if _inside(folder, outer) and _inside(other_folder, outer):
            result = True
    return result


def _short_folder(folder: str) -> str:
    from .library import short_folder
    result = short_folder(folder)
    return result


def detect_album_copies(view: RuleView) -> list:
    """R32: una copia dell'album in qualità peggiore di un'altra (un MP3 sotto 320 kbps quando c'è il FLAC, l'MP3 a
    320 o un MP3 a bitrate più alto): un doppione da togliere a mano, o con Sposta nel cestino questa copia (tasto
    destro). R33: la stessa copia due volte, in cartelle diverse, con la stessa qualità. Due copie dello stesso album
    sono versioni (FLAC e MP3 a 320 vanno bene insieme, non si segnalano). Due cartelle sono copie dello stesso album
    solo se hanno quasi le stesse registrazioni (_same_songs: titolo e durata, almeno metà delle canzoni della più
    piccola): i dischi di un cofanetto e i concerti con la stessa scaletta non sono copie; con artista dell'album
    "artisti vari", due raccolte con lo stesso nome (R29). R35 (informazione): la stessa copia due volte dentro la
    cartella dello stesso album (_same_release: un cofanetto con gli stessi brani su CD e su Blu-ray); lo si dice, ma
    non si propone di togliere niente."""
    issues = []
    number = 0
    albums = view.selected_albums()
    for key in sorted(albums, key=lambda k: (k[0].casefold(), k[1].casefold())):
        copies = album_copies(albums[key]) if key[1] != UNKNOWN_ALBUM else []
        folders = []
        rated = []
        for folder, suffix, tracks in copies:
            folders.append(folder)
            quality = copy_quality(suffix, tracks)
            if quality is not None:
                rated.append((folder, suffix, tracks, quality))
        twice = []
        for index, (folder, suffix, tracks, quality) in enumerate(rated):
            best = None
            for other_index, (other_folder, other_suffix, other_tracks, other_quality) in enumerate(rated):
                common = _same_songs(tracks, other_tracks) if other_index != index else []
                if common and quality[0] == 1 and quality[1] < MP3_TOP and _better(other_quality, quality):
                    if best is None or _better(other_quality, best[2]):
                        best = (other_folder, other_tracks, other_quality)
                same_quality = (common and other_index > index and not _better(quality, other_quality)
                                and not _better(other_quality, quality) and suffix == other_suffix)
                if same_quality:
                    twice.append((folder, tracks, other_folder, other_tracks, quality, common))
            if best is not None:
                number += 1
                only_here = sorted(_song_keys(tracks) - _song_keys(best[1]))
                detail = (f"Dell'album ci sono due copie: questa ({quality[2]}, in {_short_folder(folder)}) e una "
                          f"migliore ({best[2][2]}, in {_short_folder(best[0])}). Questa è un doppione: sull'iPhone "
                          "basta la migliore.")
                if only_here:
                    names = []
                    for title in only_here[:MANY]:
                        names.append(title)
                    detail += (f" Attenzione: {_tracks_text(len(only_here))} ci sono solo in questa copia ("
                               f"{', '.join(names)}{'…' if len(only_here) > MANY else ''}): togliendola li perdi.")
                issues.append(Issue(
                    KIND_DUPLICATE, SEVERITY_LOW, f"{_album_label(key)}: copia in {quality[2]}, c'è anche in "
                    f"{best[2][2]}", detail, [track.path for track in tracks], rule_id=f"R32.{number}",
                    unique_files=_unique_files(tracks, best[1])))
        for folder, tracks, other_folder, other_tracks, quality, common in twice:
            number += 1
            if _same_release(folder, other_folder, folders):
                issues.append(_twice_in_release(key, folder, tracks, other_folder, other_tracks, common, number))
            else:
                issues.append(Issue(
                    KIND_DUPLICATE, SEVERITY_LOW, f"{_album_label(key)}: l'album c'è due volte ({quality[2]})",
                    f"Due copie con la stessa qualità: in {_short_folder(folder)} e in {_short_folder(other_folder)}. "
                    "Ne basta una.", [track.path for track in tracks + other_tracks], rule_id=f"R33.{number}",
                    unique_files=_unique_files(tracks, other_tracks) + _unique_files(other_tracks, tracks)))
    return issues


def _unique_files(tracks: list, other_tracks: list) -> list:
    matches = _matching_tracks(tracks, other_tracks, _song_keys(other_tracks))
    shared = {track.path for track in matches}
    result = [track.path for track in tracks if track.path not in shared]
    return result


def _twice_in_release(key: tuple, folder: str, tracks: list, other_folder: str, other_tracks: list, common: list,
                      number: int) -> Issue:
    """R35 (informazione): le stesse registrazioni in due cartelle dentro quella dello stesso album; i file sono
    quelli dei brani in comune, delle due cartelle. Il dettaglio dice le cartelle dei brani (anche "Album\\CD4", non
    solo la cartella dell'album) e i loro titoli come sono scritti nella seconda copia."""
    here = _matching_tracks(tracks, other_tracks, common)
    there = _matching_tracks(other_tracks, tracks, common)
    files = []
    names = []
    for track in here + there:
        files.append(track.path)
    for track in there:
        if len(names) < MANY:
            names.append(track.tags.title)
    result = Issue(
        KIND_DUPLICATE, SEVERITY_LOW, f"{_album_label(key)}: {_tracks_text(len(common))} due volte nell'album",
        f"Le stesse registrazioni (stesso titolo e durata) ci sono in due parti dello stesso album: in "
        f"{_track_folders(here)} e in {_track_folders(there)} ({', '.join(names)}"
        f"{'…' if len(common) > MANY else ''}). Succede nei cofanetti che hanno gli stessi brani su CD e su "
        "Blu-ray. I file restano come sono.", files, rule_id=f"R35.{number}")
    return result


def _matching_tracks(tracks: list, other_tracks: list, common: list | set) -> list:
    """I brani di tracks tra le canzoni common che hanno in other_tracks la stessa registrazione (stessa durata)."""
    from .scan import title_core
    others = _song_lengths(other_tracks)
    result = []
    for track in tracks:
        song = title_core(track.tags.title)
        if song in common and _close_length([track.length or 0.0], others.get(song, [])):
            result.append(track)
    return result


def _track_folders(tracks: list) -> str:
    """Le cartelle dei brani (library.short_folder), una volta sola ciascuna."""
    folders = []
    for track in tracks:
        name = _short_folder(str(track.path.parent))
        if name not in folders:
            folders.append(name)
    result = ", ".join(folders)
    return result
