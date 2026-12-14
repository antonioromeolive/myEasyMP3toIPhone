# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le Impostazioni: le cartelle della musica di questo PC (una è la Libreria), l'AI della scansione, i profili AI (come in myCalibreTools: ogni
chiave o indirizzo accetta $NOME; scritti in chiaro vanno nella Gestione credenziali di Windows) e le suonerie (la
cartella e ffmpeg)."""

from __future__ import annotations

import copy
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QTabWidget,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .. import environment, ringtones
from ..i18n import DEFAULT_LANGUAGE, LANGUAGES, tr
from ..ai import AIError, connection_test, make_provider
from ..config import (
    ANTHROPIC, ANTHROPIC_SERVER, AZURE, DEFAULT_MODELS, KINDS, OLLAMA, OLLAMA_LOCAL_SERVER, OPENAI, OPENAI_SERVER,
    PROFILE_VARIABLES, AppSettings, as_written, calibre_tools_folder, calibre_tools_profiles, computer_name,
    config_dir, default_variables,
    get_secret, import_calibre_tools_key, literal_text, load_profiles, new_profile, save_profiles, set_secret,
    variable_in,
)
from ..overlay import path_key
from .theme import error_color, mark_danger, note_color, ok_color

NO_AI = "(nessuna: solo le regole)"
VARIABLE_TIP = ("$NOME legge il valore dalla variabile d'ambiente NOME: si salva solo il nome. La variabile si imposta "
                "nel file\n%USERPROFILE%\\.myEasyMP3toIPhone\\myEasyMP3toIPhone.env (vince sul sistema) o nelle variabili di "
                "Windows.\nRiavvia il programma dopo averla cambiata.")


class SettingsDialog(QDialog):
    def __init__(self, settings: AppSettings, parent=None, tag_cache=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Impostazioni")
        self.resize(900, 600)
        self.settings = settings
        self.tag_cache = tag_cache       # per Ripulisci la cache ora (None: il pulsante è spento)
        self.profiles = load_profiles()
        self.keys = {}
        for profile in self.profiles:
            self.keys[profile.name] = get_secret(profile.name)
        self.removed = []
        self._current = None
        self._loading = False

        tabs = QTabWidget()
        tabs.addTab(self._build_general_tab(), "Generale")
        tabs.addTab(self._build_folders_tab(), "Cartelle della musica")
        tabs.addTab(self._build_profiles_tab(), "Profili AI")
        tabs.addTab(self._build_ringtones_tab(), "Suonerie")
        tabs.addTab(self._build_checks_tab(), "Controlli")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)
        self._refresh_list()
        if self.profiles:
            self.list.setCurrentRow(0)
        self._fill_scan_profiles()

    # ------------------------------------------------------------------ controlli

    def _build_checks_tab(self) -> QWidget:
        """Gli album che vanno bene così (accepted.py): l'elenco, e Togli per quelli scelti (vale con OK)."""
        from ..accepted import Accepted, type_label
        self._accepted = Accepted(config_dir())
        self._accepted_removed = []
        intro = QLabel("Gli album segnati \"va bene così\" nei risultati dei Controlli (tasto destro): quel tipo di "
                       "problema, o tutto l'album, non si mostra più, qualunque cosa propongano i controlli. Togli "
                       "quelli che vuoi rivedere: vale con OK.")
        intro.setWordWrap(True)
        self.c_accepted = QTreeWidget()
        self.c_accepted.setHeaderLabels(["Album", "Artista dell'album", "Che cosa va bene così", "Da quando"])
        self.c_accepted.setRootIsDecorated(False)
        self.c_accepted.setSelectionMode(QTreeWidget.ExtendedSelection)
        for column, width in ((0, 260), (1, 180), (2, 240)):
            self.c_accepted.setColumnWidth(column, width)
        for key, kind, when in self._accepted.rows():
            item = QTreeWidgetItem([key[1], key[0], tr(type_label(kind)), when])
            item.setData(0, Qt.UserRole, (key, kind))
            self.c_accepted.addTopLevelItem(item)
        remove = QPushButton("Togli quelli selezionati")
        remove.clicked.connect(self._remove_accepted)
        self.c_empty = QLabel("Nessun album segnato.")
        self.c_empty.setStyleSheet(f"color: {note_color()}")
        self.c_empty.setVisible(self.c_accepted.topLevelItemCount() == 0)
        row = QHBoxLayout()
        row.addWidget(remove)
        row.addWidget(self.c_empty)
        row.addStretch(1)
        layout = QVBoxLayout()
        layout.addWidget(intro)
        layout.addWidget(self.c_accepted, 1)
        layout.addLayout(row)
        widget = QWidget()
        widget.setLayout(layout)
        return widget

    def _remove_accepted(self) -> None:
        for item in self.c_accepted.selectedItems():
            self._accepted_removed.append(item.data(0, Qt.UserRole))
            self.c_accepted.takeTopLevelItem(self.c_accepted.indexOfTopLevelItem(item))
        self.c_empty.setVisible(self.c_accepted.topLevelItemCount() == 0)

    def _save_accepted(self) -> None:
        if self._accepted_removed:
            for key, kind in self._accepted_removed:
                self._accepted.remove(key, kind)
            try:
                self._accepted.save()
            except OSError as exc:
                QMessageBox.warning(self, "Impostazioni", f"Controlli: non salvato nella cartella dati: {exc}")

    # ------------------------------------------------------------------ generale

    def _build_folders_tab(self) -> QWidget:
        """Le cartelle della musica di questo computer, in ordine (la prima vince tra copie uguali), con la Libreria
        segnata; quelle degli altri computer si vedono soltanto."""
        self.f_list = QListWidget()
        self.f_list.setToolTip("La scheda PC le mostra insieme (La mia musica). Togliere una cartella dall'elenco non "
                               "cancella niente.")
        self._library = str(self.settings.library_path())
        for folder in self.settings.music_dirs():
            self._add_folder_item(str(folder))
        self.f_list.currentRowChanged.connect(lambda _row: self._update_folder_buttons())
        self.f_add = QPushButton("Aggiungi una cartella…")
        self.f_add.clicked.connect(self._add_folder)
        self.f_remove = QPushButton("Togli")
        self.f_remove.setToolTip("Toglie la cartella dall'elenco (non cancella niente). Togliendo la Libreria, "
                                 "diventa Libreria la prima cartella che resta; l'ultima cartella non si toglie.")
        self.f_remove.clicked.connect(self._remove_folder)
        self.f_add_open = QPushButton("Aggiungi la cartella aperta")
        self.f_add_open.clicked.connect(self._add_open_folder)
        self.f_up = QPushButton("Su")
        self.f_up.clicked.connect(lambda: self._move_folder(-1))
        self.f_down = QPushButton("Giù")
        self.f_down.clicked.connect(lambda: self._move_folder(1))
        self.f_library = QPushButton("Segna come Libreria")
        self.f_library.setToolTip("La Libreria è dove vanno Importa cartella e Copia da iPhone a PC")
        self.f_library.clicked.connect(self._mark_library)
        buttons = QVBoxLayout()
        for button in (self.f_add, self.f_add_open, self.f_remove, self.f_up, self.f_down, self.f_library):
            buttons.addWidget(button)
        buttons.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.f_list, 1)
        row.addLayout(buttons)
        self.f_open_note = QLabel()
        self.f_open_note.setWordWrap(True)
        self.f_open_note.setStyleSheet(f"color: {note_color()}")
        title = QLabel(f"<b>Cartelle della musica su {computer_name()}</b>")
        intro = QLabel("La scheda PC le mostra insieme (<i>La mia musica</i>, Ctrl+L) e <i>Associa sorgenti</i> cerca in "
                       "tutte. L'ordine conta: tra due copie dello stesso brano vince quella più in alto (le "
                       "<i>Cartelle preferite</i> di Generale, se ci sono, contano prima). Valgono solo su questo "
                       "computer: con la cartella dati condivisa, ogni PC ha le sue.")
        intro.setWordWrap(True)
        others = []
        for name, folders in self.settings.other_computers().items():
            others.append(f"{name}: {', '.join(folders)}")
        other_label = QLabel(("Altri computer (si vedono, non si usano qui):\n" + "\n".join(others)) if others else
                             "Altri computer: nessuno.")
        other_label.setWordWrap(True)
        other_label.setStyleSheet(f"color: {note_color()}")
        layout = QVBoxLayout()
        layout.addWidget(title)
        layout.addWidget(intro)
        layout.addLayout(row, 1)
        layout.addWidget(self.f_open_note)
        layout.addWidget(other_label)
        layout.addLayout(self._build_excluded_box(), 1)
        widget = QWidget()
        widget.setLayout(layout)
        self._update_folder_buttons()
        return widget

    def _build_excluded_box(self) -> QVBoxLayout:
        """Le cartelle escluse: le stesse di Nascondi la cartella (hidden_folders), con le sottocartelle."""
        self.x_list = QListWidget()
        self.x_list.setToolTip("I brani di queste cartelle e delle loro sottocartelle non si vedono nella scheda PC e "
                               "non si usano per Associa sorgenti e i controlli. I file non cambiano.")
        for folder in self.settings.hidden_folders:
            self.x_list.addItem(str(folder))
        self.x_list.currentRowChanged.connect(lambda _row: self._update_excluded_buttons())
        self.x_add = QPushButton("Escludi una cartella…")
        self.x_add.clicked.connect(self._add_excluded)
        self.x_remove = QPushButton("Togli")
        self.x_remove.setToolTip("La cartella torna a vedersi (i file non sono mai cambiati)")
        self.x_remove.clicked.connect(self._remove_excluded)
        buttons = QVBoxLayout()
        buttons.addWidget(self.x_add)
        buttons.addWidget(self.x_remove)
        buttons.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.x_list, 1)
        row.addLayout(buttons)
        title = QLabel("<b>Cartelle escluse</b>")
        intro = QLabel("Sottocartelle da non usare, con le loro sottocartelle (per esempio le suonerie dentro la "
                       "cartella della musica). Sono le stesse di <i>Nascondi la cartella</i> (tasto destro nella "
                       "scheda PC) e di <i>Cartelle nascoste…</i>.")
        intro.setWordWrap(True)
        result = QVBoxLayout()
        result.addWidget(title)
        result.addWidget(intro)
        result.addLayout(row, 1)
        self._update_excluded_buttons()
        return result

    def excluded_folders(self) -> list:
        result = []
        for index in range(self.x_list.count()):
            result.append(self.x_list.item(index).text())
        return result

    def _update_excluded_buttons(self) -> None:
        self.x_remove.setEnabled(self.x_list.currentRow() >= 0)

    def _add_excluded(self) -> None:
        start = self.music_folders()[0] if self.f_list.count() else self._library
        folder = QFileDialog.getExistingDirectory(self, "Una cartella da escludere", start)
        if folder:
            self.add_excluded_folder(folder)

    def add_excluded_folder(self, folder: str) -> bool:
        """Aggiunge una cartella alle escluse (scritta alla Windows); False se c'è già, comunque scritta."""
        folder = os.path.normpath(folder)
        known = set()
        for existing in self.excluded_folders():
            known.add(path_key(existing))
        result = path_key(folder) not in known
        if result:
            self.x_list.addItem(folder)
            self.x_list.setCurrentRow(self.x_list.count() - 1)
        return result

    def _remove_excluded(self) -> None:
        row = self.x_list.currentRow()
        if row >= 0:
            self.x_list.takeItem(row)
            self._update_excluded_buttons()

    def open_folder(self) -> str:
        """La cartella aperta con Apri cartella (riaperta all'avvio), se c'è e non è tra le cartelle della musica;
        altrimenti ""."""
        last = self.settings.last_opened
        result = ""
        if last and last != "*" and os.path.isdir(last):      # "*": erano aperte le cartelle della musica
            known = set()
            for existing in self.music_folders():
                known.add(path_key(existing))
            if path_key(os.path.normpath(last)) not in known:
                result = os.path.normpath(last)
        return result

    def _add_open_folder(self) -> None:
        folder = self.open_folder()
        if folder:
            self.add_music_folder(folder)
            self._update_folder_buttons()

    def _add_folder_item(self, folder: str) -> None:
        item = QListWidgetItem(folder)
        item.setData(Qt.UserRole, folder)
        self.f_list.addItem(item)
        self._mark_items()

    def _mark_items(self) -> None:
        """La Libreria si riconosce dal testo, "(Libreria)" in fondo."""
        for index in range(self.f_list.count()):
            item = self.f_list.item(index)
            folder = item.data(Qt.UserRole)
            item.setText(folder + tr("  (Libreria)") if folder == self._library else folder)

    def music_folders(self) -> list:
        result = []
        for index in range(self.f_list.count()):
            result.append(self.f_list.item(index).data(Qt.UserRole))
        return result

    def _update_folder_buttons(self) -> None:
        row = self.f_list.currentRow()
        chosen = row >= 0
        folder = self.f_list.item(row).data(Qt.UserRole) if chosen else ""
        self.f_remove.setEnabled(chosen and self.f_list.count() > 1)
        self.f_up.setEnabled(chosen and row > 0)
        self.f_down.setEnabled(chosen and row < self.f_list.count() - 1)
        self.f_library.setEnabled(chosen and folder != self._library)
        opened = self.open_folder()
        self.f_add_open.setVisible(bool(opened))
        self.f_add_open.setToolTip(opened)
        self.f_open_note.setVisible(bool(opened))
        self.f_open_note.setText(f"All'avvio si apre {opened}: è stata aperta con Apri cartella e non è tra le "
                                 "cartelle della musica. Per averla qui: \"Aggiungi la cartella aperta\".")

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Una cartella della musica", self._library)
        if folder:
            self.add_music_folder(folder)

    def add_music_folder(self, folder: str) -> bool:
        """Aggiunge una cartella all'elenco (scritta alla Windows: la finestra di scelta la dà con "/"); False se c'è
        già, comunque scritta."""
        folder = os.path.normpath(folder)
        known = set()
        for existing in self.music_folders():
            known.add(path_key(existing))
        result = path_key(folder) not in known
        if result:
            self._add_folder_item(folder)
            self.f_list.setCurrentRow(self.f_list.count() - 1)
        return result

    def _remove_folder(self) -> None:
        """Toglie la cartella scelta (non l'ultima); se era la Libreria, la Libreria diventa la prima che resta."""
        row = self.f_list.currentRow()
        if row >= 0 and self.f_list.count() > 1:
            removed = self.f_list.takeItem(row).data(Qt.UserRole)
            if removed == self._library:
                self._library = self.f_list.item(0).data(Qt.UserRole)
                self._mark_items()
            self._update_folder_buttons()

    def _move_folder(self, step: int) -> None:
        row = self.f_list.currentRow()
        target = row + step
        if row >= 0 and 0 <= target < self.f_list.count():
            item = self.f_list.takeItem(row)
            self.f_list.insertItem(target, item)
            self.f_list.setCurrentRow(target)

    def _mark_library(self) -> None:
        row = self.f_list.currentRow()
        if row >= 0:
            self._library = self.f_list.item(row).data(Qt.UserRole)
            self._mark_items()
            self._update_folder_buttons()

    def _build_general_tab(self) -> QWidget:
        self.g_scan_profile = QComboBox()
        self.g_language = QComboBox()
        for code, label in LANGUAGES.items():
            self.g_language.addItem(label, code)
        self.g_language.setCurrentIndex(max(0, self.g_language.findData(self.settings.language)))
        self.g_language.setToolTip("Vale dal prossimo avvio del programma. Il README resta in italiano.")
        self.g_full_path = QCheckBox("Mostra il percorso completo delle cartelle")
        self.g_full_path.setToolTip("Colonna Cartella della scheda PC e Cartella della sorgente della scheda iPhone: "
                                    "il percorso completo invece del solo nome della cartella")
        self.g_full_path.setChecked(self.settings.show_full_path)
        self.g_preferred = QLineEdit("; ".join(self.settings.preferred_folders))
        self.g_preferred.setPlaceholderText("es. Musica buona; Musica FLAC; Raccolte")
        self.g_preferred.setToolTip("Quando un brano c'è in più copie sul PC, le associazioni (proposta in rosso, "
                                    "Associa sorgente, Associa sorgenti) scelgono la copia nella prima di queste "
                                    "cartelle, poi nella seconda… Nomi di cartella (valgono in qualsiasi punto del "
                                    "percorso) o percorsi interi, separati da punto e virgola.")
        self.g_various = QLineEdit("; ".join(self.settings.various_artists))
        self.g_various.setPlaceholderText("es. Compilation; Artisti diversi")
        self.g_various.setToolTip("\"AA.VV.\", \"Artisti vari\", \"Various Artists\", \"VA\" e simili sono già un "
                                  "artista solo negli elenchi Artisti. Qui altri nomi che valgono come loro, separati da "
                                  "punto e virgola: valgono anche per le playlist delle compilation.")
        self.g_tagscan = QLineEdit(self.settings.tagscan_path)
        self.g_tagscan.setPlaceholderText(tr("vuoto: cercato in Programmi"))
        self.g_tagscan.setToolTip("Il file Tagscan.exe, o la cartella che lo contiene. Vuoto: si cerca in Programmi "
                                  "(cartella TagScanner). Serve per Apri in TagScanner, nel tasto destro su brani e "
                                  "album.")
        self.g_tagscan.textChanged.connect(lambda _text: self._show_tagscan())
        tagscan_button = QPushButton("Sfoglia…")
        tagscan_button.clicked.connect(self._choose_tagscan)
        tagscan_row = QHBoxLayout()
        tagscan_row.addWidget(self.g_tagscan, 1)
        tagscan_row.addWidget(tagscan_button)
        self.g_tagscan_state = QLabel()
        self.g_tagscan_state.setWordWrap(True)
        cache_tip = ("La cache dei tag (cache_tag.json nella cartella dati) ricorda i tag già letti, così una cartella "
                     "grande si riapre in fretta. Le voci dei file cancellati, spostati o rinominati non servono più: "
                     "la pulizia le toglie. Si fa all'avvio, in sottofondo; le voci dei dischi non collegati non si "
                     "guardano e restano. Le impronte dell'audio dei file che "
                     "ci sono restano: le associazioni con l'iPhone non cambiano.")
        self.g_cache_days = QSpinBox()
        self.g_cache_days.setRange(0, 3650)
        self.g_cache_days.setSuffix(tr(" giorni"))
        self.g_cache_days.setSpecialValueText(tr("mai"))
        days = self.settings.cache_clean_days
        self.g_cache_days.setValue(days if isinstance(days, int) else 30)
        self.g_cache_days.setToolTip(cache_tip)
        self.g_cache_now = QPushButton("Ripulisci la cache ora")
        self.g_cache_now.setToolTip(cache_tip)
        self.g_cache_now.setEnabled(self.tag_cache is not None)
        self.g_cache_now.clicked.connect(self._clean_cache_now)
        self.g_cache_disconnected = QCheckBox("Anche le voci dei dischi non collegati")
        self.g_cache_disconnected.setToolTip("Toglie anche le voci dei file su dischi che ora non rispondono (un disco "
                                             "esterno staccato, una cartella di rete): quando li ricolleghi, i loro "
                                             "tag si rileggono dai file, una volta sola.")
        cache_row = QHBoxLayout()
        cache_row.addWidget(self.g_cache_days)
        cache_row.addWidget(self.g_cache_now)
        cache_row.addWidget(self.g_cache_disconnected)
        cache_row.addStretch(1)
        note = QLabel("La scansione usa sempre le regole locali (gratuite). Con un profilo AI, l'AI riceve una tabella "
                      "degli album (artisti, titoli, numeri di traccia, nomi delle cartelle) e propone altri problemi e "
                      "le correzioni. Con un'AI nel cloud questi dati escono dal computer; con Ollama restano qui.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {note_color()}")
        form = QFormLayout()
        form.addRow("AI della scansione", self.g_scan_profile)
        form.addRow("Lingua dell'interfaccia", self.g_language)
        form.addRow("Colonne delle cartelle", self.g_full_path)
        form.addRow("Cartelle preferite", self.g_preferred)
        form.addRow("Altri nomi per \"Artisti vari\"", self.g_various)
        form.addRow("TagScanner", tagscan_row)
        form.addRow("", self.g_tagscan_state)
        form.addRow("Ripulisci la cache dei tag ogni", cache_row)
        form.addRow(note)
        widget = QWidget()
        widget.setLayout(form)
        self._show_tagscan()
        return widget

    def _clean_cache_now(self) -> None:
        """Pulisce subito la cache dei tag (vale anche senza OK: sono solo voci della cache, i file non cambiano)."""
        disconnected = self.g_cache_disconnected.isChecked()
        self.setCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            removed, kept = self.tag_cache.clean(disconnected)
            self.tag_cache.save()
        finally:
            self.unsetCursor()
        text = f"Tolte {removed} voci di file che non esistono più. Restano {len(self.tag_cache)} voci."
        if kept:
            text += (f"\n\n{kept} voci sono di dischi non collegati e restano: per toglierle spunta \"Anche le voci "
                     "dei dischi non collegati\".")
        QMessageBox.information(self, "Cache dei tag", text)

    def _choose_tagscan(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(self, "Tagscan.exe", self.g_tagscan.text(),
                                                      "TagScanner (Tagscan.exe);;Programmi (*.exe)")
        if chosen:
            self.g_tagscan.setText(os.path.normpath(chosen))

    def _show_tagscan(self) -> None:
        from .file_actions import find_tagscan
        found = find_tagscan(self.g_tagscan.text())
        if found is not None:
            self.g_tagscan_state.setText(tr(f"✔ trovato: {found}"))
            self.g_tagscan_state.setStyleSheet(f"color: {ok_color()}")
        elif self.g_tagscan.text().strip():
            self.g_tagscan_state.setText(tr("✖ non trovato: scegli il file Tagscan.exe"))
            self.g_tagscan_state.setStyleSheet(f"color: {error_color()}")
        else:
            self.g_tagscan_state.setText(tr("✖ TagScanner non è in Programmi: installalo o scegli il file Tagscan.exe"))
            self.g_tagscan_state.setStyleSheet(f"color: {error_color()}")

    def _build_ringtones_tab(self) -> QWidget:
        """La cartella delle suonerie e ffmpeg (che l'utente installa da sé: il programma non lo contiene)."""
        self.r_folder = QLineEdit(self.settings.ringtone_folder)
        self.r_folder.setPlaceholderText(tr("non ancora scelta: la chiede la prima suoneria"))
        self.r_folder.setToolTip("Dove vanno le suonerie create con Crea una suoneria e quelle copiate dall'iPhone. "
                                 "Se sta dentro una cartella della musica, la scheda PC non la mostra.")
        folder_button = QPushButton("Sfoglia…")
        folder_button.clicked.connect(self._choose_ringtone_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.r_folder, 1)
        folder_row.addWidget(folder_button)
        self.r_ffmpeg = QLineEdit(self.settings.ffmpeg_path)
        self.r_ffmpeg.setPlaceholderText(tr("vuoto: ffmpeg del PATH"))
        self.r_ffmpeg.setToolTip("Il file ffmpeg.exe, o la cartella che lo contiene. Vuoto: quello nel PATH.")
        self.r_ffmpeg.textChanged.connect(lambda _text: self._show_ffmpeg())
        ffmpeg_button = QPushButton("Sfoglia…")
        ffmpeg_button.clicked.connect(self._choose_ffmpeg)
        ffmpeg_row = QHBoxLayout()
        ffmpeg_row.addWidget(self.r_ffmpeg, 1)
        ffmpeg_row.addWidget(ffmpeg_button)
        self.r_ffmpeg_state = QLabel()
        self.r_ffmpeg_state.setWordWrap(True)
        note = QLabel("Crea una suoneria (tasto destro su un brano nella scheda PC o iPhone) usa <b>ffmpeg</b>, che il "
                      "programma non contiene: installalo tu (per esempio <i>winget install ffmpeg</i>). Le suonerie "
                      "si vedono e si inviano all'iPhone dalla scheda Suonerie.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {note_color()}")
        form = QFormLayout()
        form.addRow("Cartella delle suonerie", folder_row)
        form.addRow("ffmpeg", ffmpeg_row)
        form.addRow("", self.r_ffmpeg_state)
        form.addRow(note)
        widget = QWidget()
        widget.setLayout(form)
        self._show_ffmpeg()
        return widget

    def _choose_ringtone_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "La cartella delle suonerie",
                                                  self.r_folder.text() or self._library)
        if chosen:
            self.r_folder.setText(os.path.normpath(chosen))

    def _choose_ffmpeg(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(self, "ffmpeg.exe", self.r_ffmpeg.text(),
                                                      "ffmpeg (ffmpeg.exe);;Programmi (*.exe)")
        if chosen:
            self.r_ffmpeg.setText(os.path.normpath(chosen))

    def _show_ffmpeg(self) -> None:
        found = ringtones.find_ffmpeg(self.r_ffmpeg.text())
        if found is not None:
            self.r_ffmpeg_state.setText(tr(f"✔ trovato: {found}"))
            self.r_ffmpeg_state.setStyleSheet(f"color: {ok_color()}")
        elif self.r_ffmpeg.text().strip():
            self.r_ffmpeg_state.setText(tr("✖ non trovato: scegli il file ffmpeg.exe"))
            self.r_ffmpeg_state.setStyleSheet(f"color: {error_color()}")
        else:
            self.r_ffmpeg_state.setText(tr("✖ ffmpeg non è nel PATH: installalo o scegli il file ffmpeg.exe"))
            self.r_ffmpeg_state.setStyleSheet(f"color: {error_color()}")

    def _fill_scan_profiles(self) -> None:
        chosen = self.g_scan_profile.currentText() or self.settings.scan_profile
        self.g_scan_profile.clear()
        self.g_scan_profile.addItem(tr(NO_AI))
        for profile in self.profiles:
            self.g_scan_profile.addItem(profile.name)
        index = self.g_scan_profile.findText(chosen)
        self.g_scan_profile.setCurrentIndex(max(0, index))

    # ------------------------------------------------------------------ profili

    def _build_profiles_tab(self) -> QWidget:
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select_profile)
        add = QPushButton("Aggiungi")
        duplicate = QPushButton("Duplica")
        remove = QPushButton("Elimina")
        mark_danger(remove)
        import_button = QPushButton("Importa da myCalibreTools…")
        import_button.setToolTip(f"Copia i profili AI di myCalibreTools ({calibre_tools_folder()}), con le chiavi "
                                 "salvate nella Gestione credenziali")
        add.clicked.connect(self._add_profile)
        duplicate.clicked.connect(self._duplicate_profile)
        remove.clicked.connect(self._remove_profile)
        import_button.clicked.connect(self._import_calibre_tools)
        row = QHBoxLayout()
        for button in (add, duplicate, remove):
            row.addWidget(button)
        left = QVBoxLayout()
        left.addWidget(self.list)
        left.addLayout(row)
        left.addWidget(import_button)

        self.f_name = QLineEdit()
        self.f_kind = QComboBox()
        for kind, label in KINDS:
            self.f_kind.addItem(label, kind)
        self.f_kind.currentIndexChanged.connect(self._kind_changed)
        self.l_url = QLabel()
        self.f_url = QLineEdit()
        self.f_url.setToolTip(VARIABLE_TIP + "\nUn indirizzo scritto qui va nella Gestione credenziali di Windows, "
                              "non in un file.")
        self.l_model = QLabel()
        self.f_model = QComboBox()
        self.f_model.setEditable(True)
        self.b_models = QPushButton("Aggiorna modelli")
        self.b_models.clicked.connect(self._refresh_models)
        model_row = QHBoxLayout()
        model_row.addWidget(self.f_model, 1)
        model_row.addWidget(self.b_models)
        self.f_key = QLineEdit()
        self.f_key.setEchoMode(QLineEdit.Password)
        self.f_key.setToolTip(VARIABLE_TIP + "\nUna chiave scritta qui va nella Gestione credenziali di Windows; se "
                              "inizia davvero con $, scrivi $$.")
        self.f_key.textChanged.connect(self._key_typed)
        self.f_version = QLineEdit()
        self.f_temp_on = QCheckBox("Invia la temperatura")
        self.f_temp = QDoubleSpinBox()
        self.f_temp.setRange(0, 2)
        self.f_temp.setSingleStep(0.1)
        self.f_temp_on.toggled.connect(self.f_temp.setEnabled)
        temp_row = QHBoxLayout()
        temp_row.addWidget(self.f_temp_on)
        temp_row.addWidget(self.f_temp, 1)
        self.f_timeout = QSpinBox()
        self.f_timeout.setRange(10, 3600)
        self.f_timeout.setSuffix(" s")
        self.f_ctx = QSpinBox()
        self.f_ctx.setRange(2048, 1_048_576)
        self.f_ctx.setSingleStep(2048)
        batch_tip = ("Controlla la musica con l'AI: quanti album e quanti brani mandare all'AI in ogni richiesta. Ci si "
                     "ferma al primo dei due limiti; un album non si divide mai, quindi da solo può superare i brani. "
                     "Con un modello piccolo, o un contesto corto, tienili bassi.")
        self.f_batch_albums = QSpinBox()
        self.f_batch_albums.setRange(1, 1000)
        self.f_batch_albums.setSuffix(tr(" album"))
        self.f_batch_albums.setToolTip(batch_tip)
        self.f_batch_tracks = QSpinBox()
        self.f_batch_tracks.setRange(1, 100_000)
        self.f_batch_tracks.setSingleStep(50)
        self.f_batch_tracks.setSuffix(tr(" brani"))
        self.f_batch_tracks.setToolTip(batch_tip)
        self.f_failures = QSpinBox()
        self.f_failures.setRange(0, 100)
        self.f_failures.setSpecialValueText(tr("mai"))
        self.f_failures.setToolTip("In un controllo, dopo tanti errori di fila (nessuna risposta, risposta vuota…) "
                                   "l'AI smette: il resto del controllo va avanti senza, senza aspettare il server. "
                                   "0 = non smette mai.")
        batch_row = QHBoxLayout()
        batch_row.addWidget(self.f_batch_albums)
        batch_row.addWidget(self.f_batch_tracks)
        batch_row.addStretch(1)
        self.test_button = QPushButton("Prova la connessione")
        self.test_button.clicked.connect(self._test)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(f"color: {note_color()}")

        form = QFormLayout()
        form.addRow("Nome", self.f_name)
        form.addRow("Tipo", self.f_kind)
        form.addRow(self.l_url, self.f_url)
        form.addRow(self.l_model, model_row)
        form.addRow("Chiave API", self.f_key)
        form.addRow("Versione API", self.f_version)
        form.addRow("Temperatura", temp_row)
        form.addRow("Timeout", self.f_timeout)
        form.addRow("Contesto (Ollama)", self.f_ctx)
        form.addRow("Al massimo per richiesta", batch_row)
        form.addRow("Errori di fila prima di smettere", self.f_failures)
        self.fields = QWidget()
        self.fields.setLayout(form)
        right = QVBoxLayout()
        right.addWidget(self.fields)
        right.addWidget(self.test_button)
        right.addWidget(self.hint)
        right.addStretch(1)
        columns = QHBoxLayout()
        columns.addLayout(left, 1)
        columns.addLayout(right, 2)
        widget = QWidget()
        widget.setLayout(columns)
        return widget

    def _refresh_list(self) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for profile in self.profiles:
            self.list.addItem(profile.name)
        self.list.blockSignals(False)
        has = bool(self.profiles)
        self.fields.setEnabled(has)
        self.test_button.setEnabled(has)

    def _select_profile(self, row: int) -> None:
        self._store_current()
        if 0 <= row < len(self.profiles):
            self._current = self.profiles[row]
        else:
            self._current = None
        profile = self._current
        if profile is not None:
            self._loading = True
            self.f_name.setText(profile.name)
            self.f_kind.setCurrentIndex(max(0, self.f_kind.findData(profile.kind)))
            self.f_url.setText(profile.base_url)
            self.f_model.clear()
            self.f_model.setEditText(profile.model)
            if profile.api_key_variable:
                self.f_key.setText(f"${profile.api_key_variable}")
            else:
                self.f_key.setText(as_written(self.keys.get(profile.name, "")))
            self.f_version.setText(profile.api_version)
            self.f_temp_on.setChecked(profile.temperature is not None)
            self.f_temp.setValue(profile.temperature or 0.0)
            self.f_temp.setEnabled(profile.temperature is not None)
            self.f_timeout.setValue(profile.timeout)
            self.f_ctx.setValue(profile.num_ctx)
            self.f_batch_albums.setValue(profile.batch_albums)
            self.f_batch_tracks.setValue(profile.batch_tracks)
            self.f_failures.setValue(profile.max_failures)
            # ancora in caricamento: un profilo salvato si mostra com'è; i valori predefiniti del tipo (server,
            # $NOME della chiave) valgono solo quando l'utente cambia il tipo
            self._kind_changed()
            self._loading = False

    def _key_typed(self, text: str) -> None:
        """Un nome si vede, una chiave no."""
        if variable_in(text):
            self.f_key.setEchoMode(QLineEdit.Normal)
        else:
            self.f_key.setEchoMode(QLineEdit.Password)

    def _store_current(self) -> None:
        profile = self._current
        if profile is not None and not self._loading:
            old_name = profile.name
            new_name = self.f_name.text().strip() or old_name
            if new_name != old_name and new_name in {p.name for p in self.profiles}:
                new_name = old_name
            profile.name = new_name
            profile.kind = self.f_kind.currentData()
            profile.base_url = self.f_url.text().strip()
            profile.model = self.f_model.currentText().strip()
            profile.api_key_variable = variable_in(self.f_key.text())
            profile.api_version = self.f_version.text().strip()
            if self.f_temp_on.isChecked() and profile.kind != ANTHROPIC:
                profile.temperature = self.f_temp.value()
            else:
                profile.temperature = None
            profile.timeout = self.f_timeout.value()
            profile.num_ctx = self.f_ctx.value()
            profile.batch_albums = self.f_batch_albums.value()
            profile.batch_tracks = self.f_batch_tracks.value()
            profile.max_failures = self.f_failures.value()
            if old_name != profile.name:
                self.keys[profile.name] = self.keys.get(old_name, "")
                self.keys[old_name] = ""
                self.removed.append(old_name)
            if not profile.api_key_variable:
                self.keys[profile.name] = literal_text(self.f_key.text())
            row = self.profiles.index(profile)
            if self.list.item(row) is not None:
                self.list.item(row).setText(profile.name)

    def _kind_changed(self) -> None:
        kind = self.f_kind.currentData()
        azure = kind == AZURE
        local = kind == OLLAMA
        fixed = kind in (OPENAI, ANTHROPIC)
        self.l_url.setText("Endpoint" if azure or fixed else "Server")
        self.l_model.setText("Deployment" if azure else "Modello")
        self.f_url.setEnabled(not fixed)
        self.f_version.setEnabled(azure)
        self.f_ctx.setEnabled(local)
        self.b_models.setEnabled(local)
        self.f_temp_on.setEnabled(kind != ANTHROPIC)
        if local:
            self.f_key.setPlaceholderText("nessuna: solo per un server che la chiede, es. $OLLAMA_API_KEY")
        else:
            self.f_key.setPlaceholderText("la chiave, oppure $NOME di una variabile d'ambiente")
        if not self._loading and self._current is not None:
            # i $NOME predefiniti di un altro tipo (PROFILE_VARIABLES) lasciano il posto a quelli di questo tipo
            other_servers = set()
            other_keys = set()
            for other_kind, (server_name, key_name) in PROFILE_VARIABLES.items():
                if other_kind != kind:
                    other_servers.add(server_name)
                    other_keys.add(key_name)
            if variable_in(self.f_url.text()) in other_servers - {""}:
                self.f_url.setText("")
            if variable_in(self.f_key.text()) in other_keys - {""}:
                self.f_key.setText("")
            server_variable, key_variable = default_variables(kind)
            if kind == OPENAI:
                self.f_url.setText(OPENAI_SERVER)
            elif kind == ANTHROPIC:
                self.f_url.setText(ANTHROPIC_SERVER)
                self.f_temp_on.setChecked(False)
            elif server_variable and not variable_in(self.f_url.text()):
                self.f_url.setText(f"${server_variable}")
            elif azure and "openai.azure" not in self.f_url.text() and not variable_in(self.f_url.text()):
                self.f_url.setText("https://<risorsa>.openai.azure.com")
            elif kind == OLLAMA and not self.f_url.text().strip():
                self.f_url.setText(OLLAMA_LOCAL_SERVER)
            if key_variable and not self.f_key.text().strip():
                self.f_key.setText(f"${key_variable}")
            if not self.f_model.currentText().strip():
                self.f_model.setEditText(DEFAULT_MODELS.get(kind, ""))
        hints = {
            OLLAMA: "Ollama: l'indirizzo del server (predefinito http://localhost:11434) o $OLLAMA_API_BASE. "
                    "\"Aggiorna modelli\" elenca i modelli installati. Con Ollama i dati restano sul computer.",
            AZURE: "Azure OpenAI: l'endpoint della risorsa ($AZURE_FOUNDRY_EP) e il nome del deployment, la chiave "
                   "$AZURE_FOUNDRY_KEY (gli stessi nomi di myCalibreTools); versione API per esempio "
                   "2024-10-21, oppure v1. Togli \"Invia la temperatura\" per i modelli di ragionamento.",
            OPENAI: "OpenAI: il nome del modello e la chiave. L'endpoint è api.openai.com.",
            ANTHROPIC: "Anthropic (Claude): il nome del modello (predefinito claude-opus-5-5) e la chiave. La "
                       "temperatura non si invia: i modelli attuali non la accettano.",
        }
        self.hint.setText(hints.get(kind, ""))

    def _refresh_models(self) -> None:
        self._store_current()
        if self._current is not None:
            try:
                models = make_provider(self._current).list_models()
                current = self.f_model.currentText()
                self.f_model.clear()
                self.f_model.addItems(models)
                self.f_model.setEditText(current or (models[0] if models else ""))
            except AIError as exc:
                QMessageBox.warning(self, "Modelli", str(exc))

    def _test(self) -> None:
        self._store_current()
        profile = self._current
        if profile is not None:
            set_secret(profile.name, self.keys.get(profile.name, ""))
            self.setCursor(Qt.WaitCursor)
            self.test_button.setText("Prova in corso…")
            self.test_button.setEnabled(False)
            QApplication.processEvents()
            try:
                good, message = connection_test(profile)
            finally:
                self.unsetCursor()
                self.test_button.setText("Prova la connessione")
                self.test_button.setEnabled(True)
            if environment.uses_a_key(profile):
                message += f"\n\nChiave usata: {environment.key_source(profile)}."
            if good:
                QMessageBox.information(self, f"Prova: {profile.name}", message)
            else:
                QMessageBox.warning(self, f"Prova: {profile.name}", message)

    def _unique_name(self, base: str) -> str:
        names = {profile.name for profile in self.profiles}
        name = base
        number = 2
        while name in names:
            name = f"{base} {number}"
            number += 1
        return name

    def _add_profile(self) -> None:
        self._store_current()
        self.profiles.append(new_profile(self._unique_name("Nuovo profilo")))
        self._refresh_list()
        self.list.setCurrentRow(len(self.profiles) - 1)
        self._fill_scan_profiles()

    def _duplicate_profile(self) -> None:
        self._store_current()
        if self._current is not None:
            profile = copy.deepcopy(self._current)
            name = self._unique_name(profile.name)
            self.keys[name] = self.keys.get(profile.name, "")
            profile.name = name
            self.profiles.append(profile)
            self._refresh_list()
            self.list.setCurrentRow(len(self.profiles) - 1)
            self._fill_scan_profiles()

    def _remove_profile(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.profiles):
            self._current = None
            removed = self.profiles.pop(row)
            self.keys[removed.name] = ""
            self._refresh_list()
            if self.profiles:
                self.list.setCurrentRow(min(row, len(self.profiles) - 1))
            self._fill_scan_profiles()

    def _import_calibre_tools(self) -> None:
        self._store_current()
        found = calibre_tools_profiles()
        if not found:
            QMessageBox.information(self, "Importa da myCalibreTools",
                                    f"Nessun profilo AI trovato in {calibre_tools_folder()}.")
        else:
            imported = []
            with_key = 0
            for profile in found:
                source_name = profile.name
                profile.name = self._unique_name(profile.name)
                if not profile.api_key_variable and import_calibre_tools_key(source_name, profile.name):
                    self.keys[profile.name] = get_secret(profile.name)
                    with_key += 1
                if profile.kind == ANTHROPIC:
                    profile.temperature = None
                self.profiles.append(profile)
                imported.append(profile.name)
            self._refresh_list()
            self.list.setCurrentRow(len(self.profiles) - 1)
            self._fill_scan_profiles()
            QMessageBox.information(self, "Importa da myCalibreTools",
                                    f"Importati {len(imported)} profili: {', '.join(imported)}.\n"
                                    f"Chiavi copiate nella Gestione credenziali: {with_key}.\n"
                                    "I profili che leggono una chiave da $NOME continuano a leggerla da lì.")

    # ------------------------------------------------------------------ salvataggio

    def accept(self) -> None:
        self._store_current()
        save_profiles(self.profiles)
        names = {profile.name for profile in self.profiles}
        for name, value in self.keys.items():
            if name in names:
                set_secret(name, value)
            else:
                set_secret(name, "")
        self.settings.set_music_dirs(self.music_folders(), self._library)
        self.settings.hidden_folders = self.excluded_folders()
        self.settings.language = self.g_language.currentData() or DEFAULT_LANGUAGE
        self.settings.show_full_path = self.g_full_path.isChecked()
        preferred = []
        for entry in self.g_preferred.text().split(";"):
            if entry.strip():
                preferred.append(entry.strip())
        self.settings.preferred_folders = preferred
        various = []
        for entry in self.g_various.text().split(";"):
            if entry.strip():
                various.append(entry.strip())
        self.settings.various_artists = various
        self.settings.ringtone_folder = self.r_folder.text().strip()
        self.settings.ffmpeg_path = self.r_ffmpeg.text().strip()
        self.settings.tagscan_path = self.g_tagscan.text().strip()
        self.settings.cache_clean_days = self.g_cache_days.value()
        chosen =self.g_scan_profile.currentText()
        if chosen == tr(NO_AI):
            self.settings.scan_profile = ""
        else:
            self.settings.scan_profile = chosen
        self.settings.save()
        self._save_accepted()
        super().accept()
