# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Scrivere i tag nei file ORIGINALI del PC: solo dopo che l'utente ha visto e approvato l'elenco dei file e dei campi
che cambiano (PcWriteDialog: ora → diventa, non si può annullare), con tags.write_tags_approved. Lo usano Usa i tag da
iPhone a PC e la scelta "Anche nei file del PC" delle correzioni (Correggi tag di Verifica album online, Applica la
correzione di Controlla la musica). Ogni altra modifica dei tag resta in sospeso e va solo sulle copie."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from ..i18n import tr
from ..tags import (
    OLD_APE, OLD_ID3V1, OLD_TAG_FIELDS, OLD_TAG_NAMES, OLD_TAG_PRESENT, OLD_TAG_REMOVED, READ_ONLY_EXTENSIONS, TAG_FIELDS,
)
from .widgets import FlowLayout

ALIGN_TITLE = "Usa i tag da iPhone a PC: modifica dei file del PC"
ALIGN_WHAT = "si scrivono nel file i tag dell'iPhone dei campi scelti"
PHONE_ONLY = "solo_iphone"
ALSO_PC = "anche_pc"
OLD_KINDS = {OLD_ID3V1: "ID3v1", OLD_APE: "APEv2"}
FIELD_LABELS = dict(TAG_FIELDS + OLD_TAG_FIELDS)


def shown_value(name: str, value) -> str:
    """Un valore come si mostra: "" per un tag vuoto, sì/no per la compilation."""
    if name == "compilation":
        result = "sì" if value else "no"
    elif name in OLD_TAG_NAMES or name in ("playlist", "copia_su_iphone"):
        # un vecchio tag: c'è / tolto; una playlist vuota: vuota / eliminata; un brano da copiare: non c'è / da copiare
        result = tr(str(value))
    elif value is None:
        result = ""
    else:
        result = str(value)
    return result


class PcWriteDialog(QDialog):
    """L'elenco dei file del PC che verranno modificati, con ogni campo (ora → diventa). Una casella per campo, con
    quanti file cambia: si scrivono solo i campi scelti (chosen_plan). Si scrive solo con Modifica i file.
    plan: [(brano, tag nuovi, campi)]. "Ora" e la base sono sempre i tag del file. Solo per le correzioni (pending)
    si propongono già spuntati anche i valori in sospeso che coincidono con quelli da scrivere."""

    def __init__(self, parent, plan: list, title: str = ALIGN_TITLE, what: str = ALIGN_WHAT,
                 pending: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        screen = self.screen().availableGeometry()
        self.resize(min(1000, screen.width() - 40), min(520, screen.height() - 40))
        self._plan = plan
        self._what = what
        counts = {}
        already_pending = set()
        for track, new_tags, fields in plan:
            for name in fields:
                counts[name] = counts.get(name, 0) + 1
                if not pending and name not in OLD_TAG_NAMES and track.original_tags is not None:
                    value = getattr(track.tags, name)
                    if value != getattr(track.original_tags, name) and value == getattr(new_tags, name):
                        already_pending.add(name)
        self._header = QLabel()
        self._header.setWordWrap(True)
        self._boxes = {}
        choices = FlowLayout()
        choices.addWidget(QLabel("Campi da scrivere:"))
        for name, label in FIELD_LABELS.items():
            if name in counts:
                box = QCheckBox(f"{tr(label)} ({counts[name]} file)")
                box.setChecked(name not in already_pending)
                box.toggled.connect(lambda _checked: self._refresh())
                self._boxes[name] = box
                choices.addWidget(box)
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["File", "Campo", "Ora sul PC", "Diventa"])
        self._tree.setRootIsDecorated(False)
        self._tree.setAlternatingRowColors(True)
        for column, width in enumerate((420, 110, 200)):
            self._tree.setColumnWidth(column, width)
        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._buttons.button(QDialogButtonBox.Ok).setProperty("role", "danger")
        self._buttons.button(QDialogButtonBox.Cancel).setText("Annulla")
        self._buttons.button(QDialogButtonBox.Cancel).setDefault(True)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self._header)
        layout.addLayout(choices)
        layout.addWidget(self._tree, 1)
        layout.addWidget(self._buttons)
        self._refresh()

    def chosen_plan(self) -> list:
        """Il piano con i soli campi scelti: (brano, tag da scrivere, campi); i file senza campi scelti non ci sono."""
        result = []
        for track, new_tags, fields in self._plan:
            kept = []
            for name in fields:
                if self._boxes[name].isChecked():
                    kept.append(name)
            if kept:
                tags = (track.original_tags or track.tags).copy()
                for name in kept:
                    if name not in OLD_TAG_NAMES:
                        setattr(tags, name, getattr(new_tags, name))
                result.append((track, tags, kept))
        return result

    def _refresh(self) -> None:
        plan = self.chosen_plan()
        self._header.setText(f"<b>Questi {len(plan)} file del PC verranno modificati</b>: {tr(self._what)}. Non si "
                             "può annullare.")
        self._tree.clear()
        rows = []
        for track, new_tags, fields in plan:
            first = True
            base = track.original_tags or track.tags
            for name in fields:
                if name in OLD_TAG_NAMES:
                    now, becomes = tr(OLD_TAG_PRESENT), tr(OLD_TAG_REMOVED)
                else:
                    now, becomes = shown_value(name, getattr(base, name)), shown_value(name, getattr(new_tags, name))
                row = QTreeWidgetItem([str(track.path) if first else "", tr(FIELD_LABELS[name]), now, becomes])
                row.setToolTip(0, str(track.path))
                rows.append(row)
                first = False
        self._tree.addTopLevelItems(rows)
        accept = self._buttons.button(QDialogButtonBox.Ok)
        accept.setText(f"Modifica {len(plan)} file")
        accept.setEnabled(bool(plan))


def ask_where(parent, title: str, text: str) -> str:
    """Dove va una correzione: PHONE_ONLY (solo le copie per l'iPhone, in sospeso), ALSO_PC (anche i file del PC,
    dopo l'elenco da approvare) o "" (annullata)."""
    box = QMessageBox(QMessageBox.Question, title, text, parent=parent)
    box.setInformativeText("Solo per l'iPhone: i file del PC non cambiano e la differenza resta da allineare. Anche "
                           "nei file del PC: prima vedi l'elenco di ogni file e campo che cambia, e decidi.")
    phone = box.addButton("Solo per l'iPhone", QMessageBox.AcceptRole)
    both = box.addButton("Anche nei file del PC…", QMessageBox.AcceptRole)
    box.addButton("Annulla", QMessageBox.RejectRole)
    box.setDefaultButton(phone)
    box.exec()
    clicked = box.clickedButton()
    if clicked is phone:
        result = PHONE_ONLY
    elif clicked is both:
        result = ALSO_PC
    else:
        result = ""
    return result


def pending_plan(tracks: list, old_tags: Optional[dict] = None) -> list:
    """Le modifiche in sospeso dei brani come piano da scrivere nei file del PC: (brano, tag in sospeso, campi diversi
    dal file). Senza i file che non si possono scrivere (WMA, WAV, AIFF): restano in sospeso. old_tags: {id(brano):
    [tags.OLD_ID3V1, OLD_APE]}, i vecchi tag da togliere (anche dai brani senza modifiche in sospeso)."""
    result = []
    seen = set()
    for track in tracks:
        original = track.original_tags
        fresh = id(track) not in seen
        seen.add(id(track))
        fields = []
        if original is not None:
            for name, _label in TAG_FIELDS:
                if getattr(track.tags, name) != getattr(original, name):
                    fields.append(name)
        if old_tags is not None:
            fields += old_tags.get(id(track), [])
        if fresh and fields and track.path.suffix.lower() not in READ_ONLY_EXTENSIONS:
            result.append((track, track.tags.copy(), fields))
    return result


def offer_pc_write(window, parent, tracks: list, title: str, what: str, old_tags: Optional[dict] = None,
                   on_removed: Optional[Callable] = None) -> None:
    """Dopo una correzione salvata in sospeso: l'elenco delle modifiche da scrivere anche nei file del PC; con Modifica
    i file si scrivono, con Annulla restano solo per l'iPhone. old_tags: i vecchi tag da togliere (pending_plan).
    on_removed riceve solo le rimozioni confermate dalla rilettura, {(id(brano), nome)}."""
    plan = pending_plan(tracks, old_tags)
    if not plan:
        QMessageBox.information(parent, title, "Nei file del PC non c'è niente da cambiare.")
    else:
        dialog = PcWriteDialog(parent, plan, title=f"{title}: modifica dei file del PC", what=what, pending=True)
        if dialog.exec():
            write_pc_tags(window, parent, dialog.chosen_plan(), title, on_removed)
        else:
            window.statusBar().showMessage("File del PC non modificati: le correzioni valgono solo per l'iPhone", 8000)


def _write_one(track, new_tags, fields: list) -> tuple:
    """Parte dal file anche se è cambiato dopo l'elenco. Se non corrisponde un valore «ora», serve un nuovo consenso."""
    from ..tags import TagError, read_all_tags, remove_old_tags_approved, write_tags_approved

    current, _length, _kinds = read_all_tags(track.path)
    base = track.original_tags or track.tags
    old = []
    for name in fields:
        if name in OLD_TAG_NAMES:
            old.append(name)
        else:
            if getattr(current, name) != getattr(base, name):
                raise TagError("I tag sono cambiati: rileggi il file e riprova.")
            setattr(current, name, getattr(new_tags, name))
    if old:
        remove_old_tags_approved(track.path, current, old)
    else:
        write_tags_approved(track.path, current)
    fresh, length, kinds = read_all_tags(track.path)
    confirmed = set()
    for name in fields:
        if name in OLD_TAG_NAMES:
            if OLD_KINDS[name] not in kinds:
                confirmed.add(name)
        elif getattr(fresh, name) == getattr(new_tags, name):
            confirmed.add(name)
    result = (fresh, length, confirmed)
    return result


def write_pc_tags(window, parent, plan: list, title: str, on_removed: Optional[Callable] = None) -> None:
    """Scrive e verifica un file alla volta. Annulla si ferma prima del file successivo; i campi non scritti restano
    in sospeso (solo per le copie)."""
    from ..tags import TagError

    def work(progress, cancel):
        done = []
        errors = []
        index = 0
        while index < len(plan) and not cancel.is_set():
            track, new_tags, fields = plan[index]
            progress(index, len(plan), track.path.name)
            try:
                fresh, length, confirmed = _write_one(track, new_tags, fields)
                done.append((track, fresh, length, confirmed))
                missing = [tr(FIELD_LABELS[name]) for name in fields if name not in confirmed]
                if missing:
                    errors.append(f"{track.path.name}: {', '.join(missing)}")
            except (TagError, OSError) as exc:
                errors.append(f"{track.path.name}: {exc}")
            index += 1
        value = (done, errors, len(plan) - index)
        return value

    def finished(value):
        done, errors, skipped = value
        removed = set()
        for track, fresh, length, confirmed in done:
            wanted = window.overlay.effective(track.path, fresh)
            for name in confirmed:
                if name in OLD_TAG_NAMES:
                    removed.add((id(track), name))
                else:
                    setattr(wanted, name, getattr(fresh, name))
            track.original_tags = fresh
            track.length = length or track.length
            window.overlay.set_tags(track, wanted)
            window.tag_cache.store(track)
        if done:
            try:
                window.overlay.save()
            except OSError as exc:
                QMessageBox.warning(parent, title, f"Modifiche NON salvate nella cartella dati: {exc}")
            window.tag_cache.save()
            window.refresh_after_tag_change()
        if removed and on_removed is not None:
            on_removed(removed)
        if errors or skipped:
            written = len(plan) - skipped - len(errors)
            message = f"File del PC modificati: {written}. Non riusciti: {len(errors)}. Non iniziati: {skipped}."
            QMessageBox.warning(parent, title, "\n".join([message] + errors[:10]))
        else:
            window.statusBar().showMessage(f"Tag scritti in {len(done)} file del PC", 8000)

    window.runner.run(title, work, finished)
