# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Applica: la finestra delle azioni sull'iPhone in attesa, raggruppate per specie (Copia, Ricopia, Usa i tag, Cambia i
tag, Elimina, le suonerie e le playlist vuote). La ✕ di una riga, o "Togli il gruppo", toglie le azioni dalla coda subito: non partono, il brano resta
com'è e si possono rimettere dalle schede. "Applica N azioni" fa partire quelle rimaste (jobs)."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout,
)

from .. import estimate
from ..i18n import tr
from ..pending import (
    ALBUM, DELETE, EDIT, PLAYLIST_DELETE, REPLACE, RING_ACTIONS, RING_DELETE, RING_SEND, SEND, UPDATE,
)

# (azione, nome del gruppo, cosa fa, la frase della barra "in attesa")
GROUPS = (
    (SEND, "Copia da PC a iPhone", "brani che sull'iPhone non ci sono", "da copiare da PC a iPhone"),
    (ALBUM, "Ricopia l'album intero da PC a iPhone",
     "si tolgono dall'iPhone tutti i brani dell'album, poi si inviano tutti quelli del PC",
     "da ricopiare interi da PC a iPhone"),
    (REPLACE, "Ricopia da PC a iPhone",
     "il file sull'iPhone è sostituito da quello del PC: perde ascolti e playlist", "da ricopiare da PC a iPhone"),
    (UPDATE, "Usa i tag da PC a iPhone", "controlla sotto quali brani richiedono Ricopia",
     "con i tag da portare da PC a iPhone"),
    (EDIT, "Cambia i tag sull'iPhone", "i tag scritti con Cambia i tag nella scheda iPhone",
     "con i tag da cambiare sull'iPhone"),
    (DELETE, "Elimina dall'iPhone", "i file del PC non cambiano", "da eliminare dall'iPhone"),
    (RING_SEND, "Invia come suoneria (PC → iPhone)", "i .m4r della cartella delle suonerie",
     "da inviare da PC a iPhone"),
    (RING_DELETE, "Elimina le suonerie dall'iPhone", "solo quelle messe da un computer; i file del PC non cambiano",
     "da eliminare dall'iPhone"),
    (PLAYLIST_DELETE, "Elimina le playlist vuote dall'iPhone",
     "solo quelle messe da un computer e ancora vuote; i brani non cambiano", "da eliminare dall'iPhone"),
)
REMOVE_COLOR = QColor(192, 57, 43)     # la ✕ e "Togli il gruppo"
MAX_EXPANDED = 300                     # un gruppo più grande si apre chiuso (si apre con la freccia)
EXIT_WITHOUT_APPLY = 2
EDIT_LABELS = {"title": "Titolo", "album": "Album", "genre": "Genere", "year": "Anno", "track_number": "N. traccia",
               "disc_number": "N. disco", "compilation": "Compilation"}


def songs(count: int) -> str:
    # "1 brano" fisso: un modello "{0} brano" tradurrebbe anche "stesso brano"
    result = "1 brano" if count == 1 else f"{count} brani"
    return result


def ringtones_text(count: int) -> str:
    result = "1 suoneria" if count == 1 else f"{count} suonerie"
    return result


def counted(action: str, count: int) -> str:
    """"3 brani" o, per le azioni sulle suonerie, "3 suonerie"; per le playlist "3 playlist vuote"."""
    if action in RING_ACTIONS:
        result = ringtones_text(count)
    elif action == PLAYLIST_DELETE:
        result = "1 playlist vuota" if count == 1 else f"{count} playlist vuote"
    elif action == ALBUM:
        result = f"{count} album"
    else:
        result = songs(count)
    return result


def summary(jobs: list) -> str:
    """"4 brani da copiare da PC a iPhone · 1 brano da eliminare dall'iPhone" (vuota senza azioni)."""
    parts = []
    for action, _label, _sub, phrase in GROUPS:
        count = 0
        for job in jobs:
            if job.action == action:
                count += 1
        if count:
            parts.append(f"{counted(action, count)} {tr(phrase)}")
    result = " · ".join(parts)
    return result


def job_estimate(jobs: list, seconds: float) -> str:
    albums = tracks = playlists = rings = 0
    for job in jobs:
        if job.action == ALBUM:
            albums += 1
            tracks += len(job.track)
        elif job.action in RING_ACTIONS:
            rings += 1
        elif job.action == PLAYLIST_DELETE:
            playlists += 1
        else:
            tracks += 1
    result = tr(f"Azioni: {len(jobs)} · Album: {albums} · Brani: {tracks} · Playlist: {playlists} · Suonerie: {rings}."
                f" Tempo stimato: {tr(estimate.describe(seconds))}.")
    return result


def describe(job) -> tuple:
    """(brano, dettaglio) di un'azione: "Artista — Titolo", e l'album o i campi che cambiano."""
    from ..phone_library import COMPARED_FIELDS, changed_fields
    from ..ringtones import format_ms
    if job.action == RING_SEND:
        result = (f"♪ {job.track.name}", f"{format_ms(job.track.duration_ms)} · {job.track.path.name}")
    elif job.action == RING_DELETE:
        result = (f"♪ {job.phone.name}", job.phone.file_name)
    elif job.action == PLAYLIST_DELETE:
        result = (job.phone.name, tr("playlist vuota, messa da un computer"))
    elif job.action == ALBUM:
        result = (job.values.get("name", ""),
                  tr(f"via dall'iPhone: {songs(len(job.phone))}; da PC a iPhone: {songs(len(job.track))}"))
    else:
        result = _describe_track(job, COMPARED_FIELDS, changed_fields)
    return result


def becomes_replace(job) -> bool:
    """Un Usa i tag da PC a iPhone che ad Applica diventa Ricopia: artista o artista dell'album diversi, o un titolo,
    album o genere da svuotare (la stessa regola di phone_actions.plan_updates, che decide davvero)."""
    from ..phone_actions import plan_updates
    _edits, replacements = plan_updates([(job.phone, job.track)])
    result = bool(replacements)
    return result


def _describe_track(job, compared_fields, changed_fields) -> tuple:
    if job.phone is not None:
        tags = job.phone.tags
        artist = job.phone.display_artist
    else:
        tags = job.track.tags
        artist = tags.artist or tags.album_artist
    name = f"{artist} — {tags.title}"
    if job.action == SEND:
        detail = f"{tags.album} · {job.track.path.suffix[1:].upper()}"
    elif job.action in (UPDATE, REPLACE) and job.track is not None:
        labels = dict(compared_fields)
        fields = []
        for field_name in changed_fields(job.track.tags, tags):
            fields.append(tr(labels.get(field_name, field_name)))
        detail = tr(f"tag diversi: {', '.join(fields)}") if fields else tags.album
        if job.action == UPDATE and job.phone is not None and becomes_replace(job):
            detail += " · " + tr("diventa Ricopia: perde ascolti e playlist")
    elif job.action == EDIT:
        changes = []
        for field_name, value in job.values.items():
            changes.append(f"{tr(EDIT_LABELS.get(field_name, field_name))} → {value}")
        detail = ", ".join(changes)
    else:
        detail = tags.album
    result = (name, detail)
    return result


class ApplyDialog(QDialog):
    """jobs: le azioni (pending.Job); remove(chiavi) -> azioni rimaste, dopo averle tolte dalla coda; seconds(jobs) ->
    il tempo stimato; notes(jobs) -> righe in più (grafia, playlist); ready: l'iPhone è connesso e libero.
    status() -> (pronto, motivo): se c'è, decide al posto di ready e si richiede a ogni changed (un segnale, per
    esempio la fine di un'operazione): il pulsante si accende da solo, e quando è spento il motivo si legge accanto."""

    def __init__(self, parent, jobs: list, remove, seconds, notes, ready: bool, device: str, status=None,
                 changed=None, *, blocked=None, closing=False) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Applica le azioni in attesa sull'iPhone"))
        self.resize(900, 600)
        self.jobs = list(jobs)
        self._remove = remove
        self._blocked = blocked
        self._closing = closing
        self._seconds = seconds
        self._notes = notes
        self._ready = ready
        self._reason = ""
        self._status = status
        self._device = device
        self._header = QLabel()
        self._header.setWordWrap(True)
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels([tr("Brano"), tr("Dettaglio"), ""])
        self._tree.setRootIsDecorated(True)
        self._tree.setUniformRowHeights(True)
        self._tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._tree.setColumnWidth(0, 420)
        self._tree.setColumnWidth(1, 330)
        self._tree.itemClicked.connect(self._clicked)
        self._tree.itemSelectionChanged.connect(
            lambda: self._remove_selected.setEnabled(bool(self._selected_keys())))
        self._footer = QPlainTextEdit()
        self._footer.setReadOnly(True)
        self._footer.setAccessibleName(tr("Conseguenze delle azioni"))
        self._why = QLabel()
        self._why.setWordWrap(True)
        self._why.setStyleSheet("color: rgb(210, 130, 0); font-weight: bold")
        self._buttons = QDialogButtonBox()
        self._apply = self._buttons.addButton(tr("Applica"), QDialogButtonBox.AcceptRole)
        self._apply.setProperty("role", "go")
        self._apply.setAutoDefault(False)
        if closing:
            leave = self._buttons.addButton(tr("Esci senza applicare"), QDialogButtonBox.ActionRole)
            leave.setAutoDefault(False)
            leave.clicked.connect(lambda: self.done(EXIT_WITHOUT_APPLY))
        cancel = self._buttons.addButton(tr("Annulla"), QDialogButtonBox.RejectRole)
        cancel.setDefault(True)
        self._remove_selected = QPushButton("Togli le selezionate")
        self._remove_selected.setToolTip("Toglie dalla coda le azioni delle righe selezionate (anche il tasto Canc)")
        self._remove_selected.clicked.connect(self._drop_selected)
        self._buttons.addButton(self._remove_selected, QDialogButtonBox.ResetRole)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self._header)
        layout.addWidget(self._tree, 3)
        layout.addWidget(self._footer, 2)
        layout.addWidget(self._why)
        layout.addWidget(self._buttons)
        if changed is not None:
            # dopo il segnale: chi lo manda finisce prima il suo lavoro (la connessione segna l'iPhone connesso)
            slot = lambda *_args: QTimer.singleShot(0, self._update_ready)    # noqa: E731
            changed.connect(slot)
            self.finished.connect(lambda _result: changed.disconnect(slot))
        self._fill()

    def _fill(self) -> None:
        """Le azioni per gruppo. La terza colonna ha la ✕ (una riga) o "Togli il gruppo": un clic le toglie. Niente
        widget per riga: con migliaia di azioni (una Copia di tutta la libreria) la finestra si apre subito."""
        from .iphone_panel import SYNC_WARNING
        self._tree.setUpdatesEnabled(False)
        self._tree.clear()
        bold = None
        blocked = self._blocked(self.jobs) if self._blocked else []
        groups = list(GROUPS)
        if blocked:
            groups.append((None, "Azioni bloccate", "Restano in attesa: vedi il rimedio per ogni voce", ""))
        for action, label, sub, _phrase in groups:
            members = [(job.key, *describe(job)) for job in self.jobs if job.action == action] if action else blocked
            if members:
                keys = [row[0] for row in members]
                group = QTreeWidgetItem([f"{tr(label)} ({len(members)})", tr(sub), tr("Togli il gruppo")])
                if bold is None:
                    bold = group.font(0)
                    bold.setBold(True)
                group.setFont(0, bold)
                group.setData(2, Qt.UserRole, keys)
                group.setToolTip(2, tr("Togli tutte le azioni di questo gruppo"))
                group.setForeground(2, QBrush(REMOVE_COLOR))
                rows = []
                for key, name, detail in members:
                    row = QTreeWidgetItem([name, detail, "✕"])
                    row.setToolTip(0, name)
                    row.setToolTip(1, detail)
                    row.setToolTip(2, tr("Togli questa azione: non parte"))
                    row.setData(2, Qt.AccessibleTextRole, tr("Togli questa azione"))   # non "✕" allo screen reader
                    row.setData(2, Qt.UserRole, [key])
                    row.setForeground(2, QBrush(REMOVE_COLOR))
                    row.setTextAlignment(2, Qt.AlignCenter)
                    rows.append(row)
                group.addChildren(rows)
                self._tree.addTopLevelItem(group)
                group.setExpanded(len(members) <= MAX_EXPANDED)
        self._tree.setUpdatesEnabled(True)
        count = len(self.jobs)
        total = count + len(blocked)
        if total:
            self._header.setText(f"<b>Azioni in attesa per {self._device}: {total}</b>. La ✕ (o Canc sulle righe "
                                 "selezionate) toglie un'azione: non parte, il brano resta com'è e la rimetti dalle "
                                 "schede.")
        else:
            self._header.setText("<b>Nessuna azione</b>: le hai tolte tutte.")
        footer = job_estimate(self.jobs, self._seconds(self.jobs)) if count else ""
        notes = self._notes(self.jobs) if count else ""
        self._footer.setPlainText(tr((footer + notes + "\n\n" + SYNC_WARNING).strip()))
        self._footer.setVisible(bool(count))
        label = f"Applica {count} azioni" if count != 1 else "Applica 1 azione"
        self._apply.setText("Applica ed esci" if self._closing else label)
        self._apply.setVisible(bool(count))
        self._remove_selected.setEnabled(False)
        self._update_ready()

    def _update_ready(self) -> None:
        """Il pulsante Applica e, quando è spento, il perché (con cosa fare)."""
        if self._status is not None:
            self._ready, self._reason = self._status()
        elif not self._ready:
            self._reason = "Per applicarle connetti l'iPhone (e aspetta la fine dell'operazione in corso)."
        count = len(self.jobs)
        self._apply.setEnabled(bool(count) and self._ready)
        if not count and self._tree.topLevelItemCount():
            why = "Nessuna azione pronta. Puoi togliere singole voci con Canc."
        elif not count:
            why = "Non c'è niente da applicare: le azioni sono state tolte tutte."
        elif not self._ready:
            why = f"Applica è spento. {self._reason}"
        else:
            why = ""
        self._why.setText(why)
        self._why.setVisible(bool(why))

    def _clicked(self, item, column: int) -> None:
        keys = item.data(2, Qt.UserRole)
        if column == 2 and keys:
            self._drop(list(keys))

    def _selected_keys(self) -> list:
        result = []
        for item in self._tree.selectedItems():
            for key in item.data(2, Qt.UserRole) or []:
                if key not in result:
                    result.append(key)
        return result

    def _drop_selected(self) -> None:
        keys = self._selected_keys()
        if keys:
            self._drop(keys)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Delete and self._selected_keys():
            self._drop_selected()
        else:
            super().keyPressEvent(event)

    def _drop(self, keys: list) -> None:
        self.jobs = self._remove(keys)
        self._fill()
