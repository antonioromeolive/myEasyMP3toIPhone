# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""I comandi del tasto destro sui file, uguali nelle schede PC e iPhone: copiare negli appunti il nome dei file, il
percorso completo o la cartella (una riga per brano; le cartelle una volta sola), aprire la cartella in Esplora
risorse o in TagScanner (un programma per i tag che l'utente installa da sé). Queste voci non scrivono niente;
TagScanner cambia i file direttamente, fuori da questo programma, e Rileggi (F5) mostra poi i tag nuovi."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import QApplication, QMenu

from ..library import album_folder

MAX_OPENED = 5      # cartelle aperte in Esplora risorse con un comando solo
ALBUM_MIN_TRACKS = 3        # meno brani della scelta in una cartella (un singolo, un brano in una raccolta): non è un album
MAX_TAGSCAN_CHOICES = 20    # cartelle d'album nel sottomenu di Apri in TagScanner
TAGSCAN_EXE = "Tagscan.exe"
TAGSCAN_FOLDER = "TagScanner"
PROGRAMS_ENV_VAR = ("ProgramFiles", "ProgramFiles(x86)")     # Programmi, Programmi (x86)
USER_PROGRAMS_ENV_VAR = "LOCALAPPDATA"                       # i programmi dell'utente: …\AppData\Local\Programs
USER_PROGRAMS_FOLDER = "Programs"
TAGSCAN_MISSING = ("TagScanner non trovato. Se l'hai installato in un posto diverso dal solito, scegli il file "
                   "Tagscan.exe in Impostazioni → Generale → TagScanner.")


def tagscan_places() -> list:
    """I posti soliti di Tagscan.exe: Programmi, Programmi (x86), i programmi dell'utente."""
    result = []
    for variable in PROGRAMS_ENV_VAR:
        base = os.environ.get(variable, "")
        if base:
            result.append(Path(base) / TAGSCAN_FOLDER / TAGSCAN_EXE)
    base = os.environ.get(USER_PROGRAMS_ENV_VAR, "")
    if base:
        result.append(Path(base) / USER_PROGRAMS_FOLDER / TAGSCAN_FOLDER / TAGSCAN_EXE)
    return result


def find_tagscan(setting: str = "") -> Optional[Path]:
    """TagScanner: il file scelto in Impostazioni (o la cartella che lo contiene), altrimenti il primo dei posti
    soliti; None se non c'è."""
    result = None
    text = os.path.expandvars((setting or "").strip().strip('"'))
    if text:
        candidate = Path(text).expanduser()
        if candidate.is_dir():
            candidate = candidate / TAGSCAN_EXE
        if candidate.is_file():
            result = candidate
    else:
        for candidate in tagscan_places():
            if result is None and candidate.is_file():
                result = candidate
    return result


def _common_path(paths: list) -> str:
    """La cartella che contiene tutti i percorsi dati; "" su dischi diversi o se è solo la radice di un disco."""
    try:
        result = os.path.commonpath(paths)
    except ValueError:
        result = ""
    if len(result) <= 3:                              # solo "C:\": troppo in alto
        result = ""
    return result


def _too_high(folder: str, roots) -> bool:
    """Una cartella troppo in alto per TagScanner, che la leggerebbe tutta: una delle cartelle aperte (roots, come
    Music o la Libreria) o una che ne contiene una."""
    result = False
    for root in roots:
        try:
            common = os.path.commonpath([folder, str(root)])
        except ValueError:
            common = ""
        if common and os.path.normcase(common) == os.path.normcase(folder):
            result = True
    return result


def album_folders(paths: list) -> list:
    """Le cartelle degli album dei file, [(cartella, brani)], la più piena prima (a pari brani nell'ordine dei file).
    I dischi di un album (library.album_folder: "Album\\CD1" e "Album\\CD2") stanno insieme, nella cartella che li
    contiene. Le cartelle con meno di ALBUM_MIN_TRACKS brani (un singolo, un brano in una raccolta) non contano
    quando c'è almeno un album più grande."""
    counts = {}
    real = {}
    order = []
    for path in paths:
        key = album_folder(path).casefold()
        folder = str(Path(path).parent)
        if key not in counts:
            counts[key] = 0
            real[key] = []
            order.append(key)
        counts[key] += 1
        known = False
        for existing in real[key]:
            if existing.casefold() == folder.casefold():
                known = True
        if not known:
            real[key].append(folder)
    has_album = False
    for key in order:
        if counts[key] >= ALBUM_MIN_TRACKS:
            has_album = True
    found = []
    for key in order:
        if counts[key] >= ALBUM_MIN_TRACKS or not has_album:
            folder = real[key][0]
            if len(real[key]) > 1:
                folder = _common_path(real[key]) or folder
            found.append((folder, counts[key]))
    found.sort(key=lambda entry: -entry[1])           # stabile: a pari brani resta l'ordine dei file
    result = found
    return result


def start_folder(paths: list, roots=()) -> str:
    """La cartella da cui far partire TagScanner: quella dell'album dei file (album_folders: i dischi insieme, senza
    i singoli e i brani delle raccolte); con più album, la cartella che li contiene tutti, se non è troppo in alto
    (la radice di un disco, una delle cartelle aperte roots o una sopra). "" se non c'è: gli album sono sparsi e si
    sceglie dal sottomenu di tagscan_entry."""
    albums = album_folders(paths)
    result = ""
    if len(albums) == 1:
        result = albums[0][0]
    elif albums:
        joined = []
        for folder, _count in albums:
            joined.append(folder)
        common = _common_path(joined)
        if common and not _too_high(common, roots):
            result = common
    return result


def open_in_tagscan(executable: Path, folder: str) -> str:
    """Apre TagScanner sulla cartella data: la cartella aperta, "" se non c'è."""
    result = ""
    if folder and Path(folder).is_dir():
        subprocess.Popen([str(executable), folder])   # noqa: S603 - il programma scelto dall'utente
        result = folder
    return result


def tagscan_entry(paths: list, setting: str, roots=(), status=None) -> tuple:
    """La voce Apri in TagScanner come (testo, attiva, azione), per i menu fatti di voci (show_entries_menu): sulla
    cartella di start_folder. Con gli album sparsi l'azione è un sottomenu [(testo, attiva, azione)]: una voce per
    album (album_folders, con i brani) e in fondo, lenta, la cartella che li contiene tutti. Senza TagScanner la voce
    è spenta. status(testo): dove dire cosa è successo (la barra di stato)."""
    executable = find_tagscan(setting)
    folder = start_folder(paths, roots)
    albums = album_folders(paths)

    def opener(target: str):
        def start() -> None:
            opened = open_in_tagscan(executable, target)
            if status is not None and opened:
                status(f"TagScanner aperto su {opened}: quando hai finito di cambiare i tag, premi Rileggi (F5)")
            elif status is not None:
                status("La cartella non c'è su questo PC (disco scollegato o file spostati)")
        return start

    if executable is None:
        result = ("Apri in TagScanner (non trovato: Impostazioni → Generale)", False, None)
    elif folder or not albums:
        result = ("Apri in TagScanner", bool(folder), opener(folder))
    else:
        joined = []
        for target, _count in albums:
            joined.append(target)
        common = _common_path(joined)
        choices = []
        for target, count in albums[:MAX_TAGSCAN_CHOICES]:
            shown = os.path.relpath(target, common) if common else target
            choices.append((f"{shown} ({count})", True, opener(target)))
        if len(albums) > MAX_TAGSCAN_CHOICES:
            choices.append((f"… e altre {len(albums) - MAX_TAGSCAN_CHOICES} cartelle", False, None))
        if common:
            choices.append((f"Tutte insieme: {common} (lento: TagScanner legge tutta la cartella)", True,
                            opener(common)))
        result = ("Apri in TagScanner: scegli l'album", True, choices)
    return result


def add_entries(menu: QMenu, entries: list) -> None:
    """Le voci [(testo, attiva, azione)] in un menu: azione None è una nota grigia, una lista un sottomenu."""
    for text, enabled, slot in entries:
        if isinstance(slot, list):
            submenu = QMenu(text, menu)
            add_entries(submenu, slot)
            menu.addMenu(submenu).setEnabled(enabled)
        else:
            action = menu.addAction(text)
            action.setEnabled(enabled)
            if slot is not None:
                action.triggered.connect(slot)


def names_text(paths: list) -> str:
    lines = []
    for path in paths:
        lines.append(Path(path).name)
    result = "\n".join(lines)
    return result


def paths_text(paths: list) -> str:
    lines = []
    for path in paths:
        lines.append(str(path))
    result = "\n".join(lines)
    return result


def folders(paths: list) -> list:
    """Le cartelle dei file, una volta sola, nell'ordine dei file."""
    result = []
    seen = set()
    for path in paths:
        folder = str(Path(path).parent)
        if folder.casefold() not in seen:
            seen.add(folder.casefold())
            result.append(folder)
    return result


def copy_text(text: str) -> None:
    QApplication.clipboard().setText(text)


def open_in_explorer(paths: list) -> int:
    """Apre in Esplora risorse le cartelle dei file che ci sono (un file solo: selezionato). Restituisce quante."""
    existing = []
    for path in paths:
        if Path(path).exists():
            existing.append(Path(path))
    opened = 0
    if len(existing) == 1 and sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(existing[0])])   # noqa: S603, S607 - Esplora risorse
        opened = 1
    else:
        for folder in folders(existing)[:MAX_OPENED]:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", folder])   # noqa: S603, S607
            opened += 1
    return opened


def track_texts(tracks: list) -> list:
    """I testi di Copia negli appunti per dei brani (del PC o dell'iPhone), uguali in tutte le schede: [(voce,
    [righe])] per Titolo, Artista — Titolo (una riga per brano) e Artista — Album (un album una volta sola)."""
    titles = []
    artist_titles = []
    albums = []
    for track in tracks:
        tags = track.tags
        title = tags.title or Path(str(getattr(track, "path", ""))).stem
        titles.append(title)
        artist_titles.append(f"{tags.artist or track.display_artist} — {title}")
        album = f"{tags.album_artist or track.display_artist} — {tags.album}"
        if album not in albums:
            albums.append(album)
    result = [("Titolo", titles), ("Artista — Titolo", artist_titles), ("Artista — Album", albums)]
    return result


def add_section(menu: QMenu, title: str) -> None:
    """Il titolo di un gruppo di voci del menu: una voce grigia in grassetto, non cliccabile (il titolo di
    QMenu.addSection lo stile Fusion non lo mostra), dopo un separatore se il menu ha già delle voci."""
    if menu.actions():
        menu.addSeparator()
    action = menu.addAction(title)
    font = action.font()
    font.setBold(True)
    action.setFont(font)
    action.setEnabled(False)


def add_file_entries(menu: QMenu, paths: list, status=None, tagscan: Optional[str] = None, texts=None,
                     explorer_text: str = "Apri la cartella in Esplora risorse", roots=()) -> None:
    """Le voci Copia negli appunti (sottomenu: prima i testi dati, texts: [(voce, [righe])], come titoli e artisti;
    poi Nome del file / Percorso completo / Nome e Percorso della cartella), Apri la cartella (explorer_text) e, con
    tagscan (l'impostazione tagscan_path, anche ""), Apri in TagScanner, per i file dati (roots: le cartelle aperte,
    dove TagScanner non parte perché leggerebbe tutto).
    status(testo): dove dire cosa è successo (la barra di stato)."""
    count = len(paths)
    distinct = folders(paths)

    def say(text: str) -> None:
        if status is not None:
            status(text)

    def copy_names() -> None:
        copy_text(names_text(paths))
        say(f"Copiati negli appunti i nomi di {count} file")

    def copy_paths() -> None:
        copy_text(paths_text(paths))
        say(f"Copiati negli appunti i percorsi di {count} file")

    def copy_folder_names() -> None:
        copy_text(names_text(distinct))
        say(f"Copiati negli appunti i nomi di {len(distinct)} cartelle")

    def copy_folders() -> None:
        copy_text("\n".join(distinct))
        say(f"Copiati negli appunti i percorsi di {len(distinct)} cartelle")

    def open_folders() -> None:
        opened = open_in_explorer(paths)
        if opened == 0:
            say("Le cartelle non ci sono su questo PC (disco scollegato o file spostati)")
        elif len(distinct) > opened:
            say(f"Aperte le prime {opened} cartelle di {len(distinct)}")

    def copy_lines(label: str, lines: list) -> None:
        copy_text("\n".join(lines))
        say(f"Copiati negli appunti: {label} ({len(lines)})")

    # le copie negli appunti stanno in un sottomenu: non si confondono con "Copia da PC a iPhone"
    clipboard = QMenu("Copia negli appunti", menu)
    for label, lines in texts or []:
        action = clipboard.addAction(f"{label} ({len(lines)})")
        action.triggered.connect(lambda _checked=False, label=label, lines=lines: copy_lines(label, lines))
    if count:
        if texts:
            clipboard.addSeparator()
        entries = [
            (f"Nome del file ({count})", copy_names),
            (f"Percorso completo ({count})", copy_paths),
            (f"Nome della cartella ({len(distinct)})", copy_folder_names),
            (f"Percorso della cartella ({len(distinct)})", copy_folders),
        ]
        for text, slot in entries:
            action = clipboard.addAction(text)
            action.triggered.connect(slot)
    menu.addMenu(clipboard).setEnabled(count > 0 or bool(texts))
    explorer = menu.addAction(f"{explorer_text} ({min(len(distinct), MAX_OPENED)})")
    explorer.setEnabled(count > 0)
    explorer.triggered.connect(open_folders)
    if tagscan is not None:
        add_tagscan_entry(menu, paths, tagscan, status, roots)


def add_tagscan_entry(menu: QMenu, paths: list, setting: str, status=None, roots=()) -> None:
    """La voce Apri in TagScanner (tagscan_entry): la cartella dell'album dei file, o di più album insieme se non è
    troppo in alto (roots: le cartelle aperte); con gli album sparsi un sottomenu, uno per album. Senza TagScanner
    la voce è spenta e dice dove sceglierlo."""
    text, enabled, slot = tagscan_entry(paths, setting, roots, status)
    if isinstance(slot, list):
        submenu = QMenu(text, menu)
        add_entries(submenu, slot)
        action = menu.addMenu(submenu)
        action.setToolTip("Gli album sono in cartelle lontane: scegli quale aprire. TagScanner cambia i file "
                          "direttamente, fuori da questo programma: quando hai finito, Rileggi (F5) mostra i tag nuovi.")
    else:
        action = menu.addAction(text)
        if slot is None:
            action.setToolTip(TAGSCAN_MISSING)
        else:
            action.setToolTip(f"Apre TagScanner sulla cartella {start_folder(paths, roots)}. TagScanner cambia i file "
                              "direttamente, fuori da questo programma: quando hai finito, Rileggi (F5) mostra i tag "
                              "nuovi.")
            action.triggered.connect(slot)
    action.setEnabled(enabled)
