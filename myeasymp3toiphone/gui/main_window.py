# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Finestra principale di myEasyMP3toIPhone. Le cartelle aperte sono in sola lettura: le modifiche dei tag restano in
sospeso (overlay) e vanno solo sulle copie inviate all'iPhone, esportate o importate."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QByteArray, QItemSelection, QItemSelectionModel, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QSplitter, QTableView, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from ..albumcheck import SERVICE_DISCOGS, SERVICE_MUSICBRAINZ, make_clients
from ..check_flow import HOW_ALBUMS, HOW_ALL, HOW_ARTISTS, HOW_SELECTED, SIDE_PC, SIDE_PHONE, scope_text
from ..config import PRODUCT, AppSettings, config_dir
from ..i18n import tr
from ..library import (
    album_folder, album_strays, assign_groups, copy_organized, group_by_album, load_track, scan_folder, set_various_artist_names,
    track_sort_key,
)
from .. import provenance
from ..scan_rules import album_parts
from ..phone_library import (
    DEVICE_ABSENT, DEVICE_SAME, DEVICE_STALE, PhoneIndex, PhonePlaylist, comparison, device_status, differences,
    load_listing, save_listing,
)
from ..overlay import TagOverlay, path_key
from ..pending import (
    ALBUM, ALBUM_PREFIX, DELETE, EDIT, FILE_PREFIX, PLAYLIST_DELETE, PLAYLIST_PREFIX, REMOVE, REPLACE, RING_DELETE,
    RING_PHONE_PREFIX, RING_PREFIX, RING_SEND, SEND, UPDATE, Job, Pending, album_key, key_pid, toggled, wanted,
)
from .. import ringtones
from ..phone_ringtones import ORIGIN_COMPUTER, PhoneRingtone
from ..tag_cache import TagCache, cached_track
from ..tags import prepare_copy, protect_folder, read_cover
from ..version import app_version
from .about import AboutDialog
from .checks_panel import ChecksPanel
from .apply_dialog import EXIT_WITHOUT_APPLY, GROUPS, ApplyDialog, songs, summary
from .widgets import ICON_COLOR, ActionBar, ChipBar, CornerDot, Flasher
from .browser import LibraryBrowser
from .compare_tip import comparison_html, show_on_tooltip
from .file_actions import add_file_entries
from .iphone_panel import IPhonePanel, show_entries_menu
from .ringtone_dialog import RingtoneDialog
from .ringtones_panel import RingtonesPanel
from .scan_dialog import ScanLauncher
from .settings_dialog import SettingsDialog
from .tag_editor import TagEditor
from .icons import icon
from .theme import ok_color
from .track_model import COL_DEVICE, COL_TITLE, COLUMNS, TrackTableModel
from .worker import BackgroundJob, TaskRunner, waiting

APP_NAME = PRODUCT
# Il filtro per formato: (etichetta, estensioni); None = tutti
FORMATS = (("Tutti i formati", None), ("MP3", (".mp3",)), ("FLAC", (".flac",)), ("M4A / AAC", (".m4a",)),
           ("OGG / Opus", (".ogg", ".opus")), ("WMA / WAV / AIFF", (".wma", ".wav", ".aif", ".aiff")))

DEVICE_TIP = {DEVICE_SAME: "Nell'app Musica dell'iPhone c'è questo brano, con gli stessi tag",
              DEVICE_STALE: "Nell'app Musica dell'iPhone c'è questo brano, ma con tag diversi:",
              DEVICE_ABSENT: "Non è nell'app Musica dell'iPhone"}
# "Anche sull'iPhone" dell'editor: perché un brano non è andato in attesa, nell'ordine in cui si dice
SKIP_ERROR = 1
SKIP_UNKNOWN = 2
SKIP_ABSENT = 3
SKIP_BY_TAGS = 4
SKIP_OTHER = 5
SKIP_SAME = 6
SKIP_ORDER = (SKIP_ERROR, SKIP_UNKNOWN, SKIP_ABSENT, SKIP_BY_TAGS, SKIP_OTHER, SKIP_SAME)
# le modifiche in attesa (passo 5): segno, colore del segno, tinta della riga; diversi da quelli "fatti"
FINGERPRINT_SUFFIXES = {".mp3", ".flac", ".m4a", ".m4b", ".mp4"}   # provenance.fingerprint li sa leggere
FINGERPRINT_BATCH = 200       # impronte per giro: annullare (nuova cartella, uscita) aspetta al massimo un giro
FINGERPRINT_NOTICE = 100      # da quanti file in su lo si dice nella barra di stato
FINGERPRINTS_TO_DO, FINGERPRINTS_DONE = "impronte_da_fare", "impronte_fatte"   # i messaggi del lavoro in sottofondo
SPACER = object()             # nella barra in alto: quello che segue va a destra
MUSIC_MARK = "*"              # last_opened: erano aperte le cartelle della musica
# il pulsante Applica: verde con la spunta (iPhone connesso), neutro con la spunta blu (iPhone scollegato: si apre
# l'elenco, non parte niente), rosso (Ferma) col quadrato
APPLY_ICONS = {"go": ("check", "white"), "": ("check", ICON_COLOR), "danger": ("stop", "white")}
EXIT_NOW, EXIT_AFTER_APPLY, EXIT_CANCEL ="esci_ora", "esci_dopo_applica", "resta_aperto"   # all'uscita
PENDING_LOOK = {SEND: ("＋", QColor(40, 110, 230), QColor(40, 110, 230, 40)),
                REMOVE: ("－", QColor(210, 50, 50), QColor(230, 60, 90, 40)),
                DELETE: ("－", QColor(210, 50, 50), QColor(230, 60, 90, 40)),
                UPDATE: ("⟳", QColor(40, 110, 230), QColor(40, 110, 230, 40)),
                REPLACE: ("⟳", QColor(40, 110, 230), QColor(40, 110, 230, 40)),
                ALBUM: ("⟳", QColor(40, 110, 230), QColor(40, 110, 230, 40))}
PENDING_TIP = {SEND: "In attesa: da copiare da PC a iPhone (Applica)",
               REMOVE: "In attesa: da eliminare dall'iPhone (Applica)",
               DELETE: "In attesa: da eliminare dall'iPhone (Applica)",
               UPDATE: "In attesa: i tag da portare da PC a iPhone (Applica)",
               REPLACE: "In attesa: da ricopiare da PC a iPhone (Applica)",
               ALBUM: "In attesa: l'album si ricopia intero da PC a iPhone (Applica)"}
# i filtri a pulsanti della scheda PC: (chiave, testo, suggerimento); la chiave è una categoria di _categories
PC_CHIPS = [
    ("all", "Tutti", "Tutti i brani della cartella aperta (del formato scelto)"),
    ("absent", "Non sull'iPhone", "I brani che nell'app Musica dell'iPhone non ci sono (anche quelli in attesa di "
                                  "Copia da PC a iPhone)"),
    ("same", "✔ Uguali", "Sull'iPhone c'è questo brano, con la sorgente certa e gli stessi tag"),
    ("stale", "⟳ Tag diversi", "Sull'iPhone c'è questo brano, con la sorgente certa ma tag diversi: Usa i tag o Ricopia"),
    ("probable", "≈ Da rivedere", "Sull'iPhone c'è un brano con gli stessi tag, ma non è collegato a questo file: "
                                  "associalo nella scheda iPhone"),
    ("edited", "✎ Modificati", "Brani con modifiche dei tag in sospeso (i file non cambiano)"),
    ("stray", "Fuori cartella", "Brani di un album che stanno in una cartella diversa da quella con il resto "
                                "dell'album (CD1, Disc 2… contano come una cartella sola): sull'iPhone finiscono "
                                "nello stesso album"),
    ("pending", "＋ In attesa", "Brani con un'azione per l'iPhone in attesa di Applica"),
]
PHRASES = {SEND: "da copiare da PC a iPhone", REMOVE: "da eliminare dall'iPhone", DELETE: "da eliminare dall'iPhone",
           UPDATE: "con i tag da portare da PC a iPhone", REPLACE: "da ricopiare da PC a iPhone",
           EDIT: "con i tag da cambiare sull'iPhone", RING_SEND: "da inviare da PC a iPhone",
           RING_DELETE: "da eliminare dall'iPhone", ALBUM: "da ricopiare interi da PC a iPhone"}



@dataclass
class WholeAlbum:
    """Ricopia l'album intero da PC a iPhone, per una copia dell'album: la chiave della coda, i brani del PC da
    inviare, le righe d'album dell'iPhone (album_sync_id) e i brani (sync_id) da togliere prima, il nome, quanti brani
    si tolgono dall'iPhone."""
    key: str
    tracks: list
    rows: list
    singles: list
    name: str
    removed: int = 0


def skip_line(reason: int, count: int) -> str:
    """Una riga del messaggio di "Anche sull'iPhone": quanti brani non sono andati in attesa per un motivo e perché."""
    number = songs(count)
    if reason == SKIP_ERROR:
        result = f"• {number}: il file non si legge"
    elif reason == SKIP_UNKNOWN:
        result = f"• {number}: la musica dell'iPhone non è ancora letta: connetti l'iPhone e riprova"
    elif reason == SKIP_ABSENT:
        result = f"• {number}: non sono sull'iPhone: per mandarli usa Copia da PC a iPhone"
    elif reason == SKIP_BY_TAGS:
        result = f"• {number}: sono abbinati solo per i tag: prima associa la sorgente (scheda iPhone, tasto destro)"
    elif reason == SKIP_OTHER:
        result = f"• {number}: sull'iPhone non li ha messi un computer: da qui non si cambiano"
    else:
        result = f"• {number}: sull'iPhone hanno già questi tag: niente da cambiare"
    return result


def _format_length(seconds: float) -> str:
    total = int(round(seconds))
    result = f"{total // 60}:{total % 60:02d}"
    return result


def outermost_folders(folders: list) -> list:
    """Le cartelle da leggere: senza quelle uguali o dentro un'altra dell'elenco (la Libreria dentro la cartella
    principale), che si leggerebbero due volte. L'ordine resta."""
    result = []
    for folder in folders:
        inside = False
        for other in folders:
            if path_key(other) != path_key(folder) and Path(folder).is_relative_to(other):
                inside = True
        already = False
        for kept in result:
            if path_key(kept) == path_key(folder):
                already = True
        if not inside and not already:
            result.append(folder)
    return result




class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        # la versione intera, con la data: due build -dev dello stesso numero si distinguono (come myCalibreTools)
        self.setWindowTitle(f"{APP_NAME} {app_version()}")
        self.resize(1400, 820)
        self.app_settings = AppSettings.load()
        set_various_artist_names(self.app_settings.various_artists)
        self._phone_index: Optional[PhoneIndex] = None   # la musica dell'app Musica, per la colonna "iPhone"
        self.phone_tracks = []     # la musica dell'app Musica (phone_library.PhoneTrack), letta o ricordata
        self._phone_rows = {}
        self._phone_songs = {}
        self._phone_by_pid = {}
        self.phone_label = ""      # di quale iPhone e quando
        self.phone_playlists = None   # le playlist dell'iPhone (phone_library.PhonePlaylist); None: non lette
        self.registry = provenance.Registry.load(config_dir())   # da dove viene ogni brano dell'iPhone
        self.overlay = TagOverlay(config_dir())
        self.tag_cache = TagCache(config_dir())
        self.pending = Pending(config_dir())   # le spunte della colonna iPhone non ancora applicate
        self._states = {}                      # id(brano) -> (stato, PhoneTrack, collegato): rifatto quando serve
        self.open_on_start: Optional[Path] = None   # --open CARTELLA: aperta all'avvio al posto delle cartelle della musica
        if self.app_settings.window_geometry:
            self.restoreGeometry(QByteArray.fromBase64(self.app_settings.window_geometry.encode("ascii")))
        self.album_clients = make_clients()      # i cataloghi di Verifica album online
        self.mb_client = self.album_clients[SERVICE_MUSICBRAINZ]   # anche per i nomi d'artista della scansione
        self.tracks = []           # i brani della cartella aperta, senza quelli delle cartelle nascoste
        self._all_tracks = []      # tutti i brani letti, anche quelli nascosti
        self._visible = []
        self._last_filters = ("", 0, 0)
        self.root_folders = []     # le cartelle aperte: le cartelle della musica, o una con Apri cartella
        self.check_results = {}
        self._exit_checked = False     # le modifiche in attesa sono già state applicate (o lasciate) per uscire
        self._fingerprint_job = None   # le impronte in sottofondo (_start_fingerprints)
        self._cache_job = None         # la pulizia della cache dei tag in sottofondo (_start_cache_cleaning)
        self._by_path = {}             # overlay.path_key -> Track dei brani aperti (le azioni in attesa per file)
        self._strays = {}              # id(Track) -> cartella principale del suo album (library.album_strays)
        self._last_pending = ""        # l'ultima cosa messa in attesa, sotto il totale nella barra blu
        self._shown_total = None       # le azioni in attesa all'ultimo aggiornamento della barra: se crescono, lampeggio

        self.runner = TaskRunner(self.statusBar())
        self.runner.error.connect(lambda title, message: QMessageBox.warning(self, title, message))
        self.runner.busy_changed.connect(self._busy_changed)

        self._build_toolbar()
        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_library_tab(), "PC")
        self.iphone_panel = IPhonePanel(self)
        self._tabs.addTab(self.iphone_panel, "iPhone")
        self.ringtones_panel = RingtonesPanel(self)
        self._tabs.addTab(self.ringtones_panel, "Suonerie")
        self._tabs.currentChanged.connect(self._tab_changed)
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(6, 6, 6, 0)
        central_layout.addWidget(self._build_pending_bar())   # le azioni in attesa, in tutte le schede
        central_layout.addWidget(self._tabs, 1)
        self.setCentralWidget(central)
        self._update_pending_bar()
        self.scan_launcher = ScanLauncher(self)
        self.checks_panel = ChecksPanel(self)
        self._tabs.addTab(self.checks_panel, "Controlli")
        QTimer.singleShot(0, self, self._startup)

    # ================================================================== costruzione interfaccia

    def _tab_changed(self, _index: int) -> None:
        if self._tabs.currentWidget() is self.ringtones_panel:
            self.ringtones_panel.tab_shown()

    def _build_toolbar(self) -> None:
        """La barra in alto, a gruppi: la musica (La mia musica, Apri cartella), copiare (Importa, Esporta) e, a
        destra, Impostazioni e Informazioni. Controlla e Verifica sono solo tasti (F6, F7): stanno nella linguetta
        Controlli."""
        toolbar = QToolBar("Azioni")
        toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        toolbar.setIconSize(QSize(20, 20))
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        definitions = [
            ("La mia musica", icon("music"), self.open_music,
             "Mostra tutte le cartelle della musica di questo PC (Impostazioni → Cartelle della musica)", "Ctrl+L"),
            ("Apri cartella…", icon("folder"), self._open_folder,
             "Mostra i brani di una cartella qualsiasi, in sola lettura: i file non vengono mai modificati",
             "Ctrl+O"),
            None,
            ("Importa nella Libreria…", icon("import"), self._import_folder,
             "Copia una cartella nella Libreria, ordinandola per Artista/Album", "Ctrl+I"),
            ("Esporta…", icon("export"), self._export_selection,
             "Copia i brani selezionati in una cartella, ordinati per Artista/Album", "Ctrl+E"),
            ("Verifica album online", None, self._check_albums,
             "F7: la linguetta Controlli. Confronta gli album scelti (o tutti) con i cataloghi online (Deezer, Apple "
             "Music, Discogs, MusicBrainz): brani mancanti, tag giusti, copertina. In background", "F7"),
            ("Controlla la musica", None, self._scan,
             "F6: la linguetta Controlli. Cerca i problemi confrontando i tuoi brani tra loro (cartelle aperte o "
             "iPhone), senza cataloghi online: file non aggiornati, album con pochi brani, collezioni divise, artisti "
             "scritti in modi diversi, brani duplicati (con l'AI, se configurata)", "F6"),
            SPACER,
            ("Impostazioni", icon("gear"), self._open_settings,
             "Cartelle della musica, AI della scansione, lingua, profili AI e chiavi", "Ctrl+,"),
            ("Informazioni", icon("info"), self._open_about,
             "Versione, cartella dati, variabili d'ambiente e dove sono salvate le chiavi", None),
        ]
        self._task_actions = []
        for definition in definitions:
            if definition is None:
                toolbar.addSeparator()
            elif definition is SPACER:              # Impostazioni e Informazioni a destra
                spacer = QWidget()
                spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                toolbar.addWidget(spacer)
            else:
                text, picture, slot, tip, shortcut = definition
                if picture is None:          # solo il tasto: Controlla e Verifica stanno nella linguetta Controlli
                    action = QAction(text, self)
                    self.addAction(action)
                else:
                    action = QAction(picture, text, self)
                    toolbar.addAction(action)
                action.setToolTip(tip)
                action.setStatusTip(tip)
                if shortcut is not None:
                    action.setShortcut(QKeySequence(shortcut))
                action.triggered.connect(slot)
                self._task_actions.append(action)

    def _build_library_tab(self) -> QWidget:
        self._search = QLineEdit()
        self._search.setPlaceholderText("Cerca per titolo, artista o album…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _text: self._fill_table())
        self._folder_label = QLabel()
        self._folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._format = QComboBox()
        self._format.setToolTip("Mostra solo i brani di un formato: vale per gli elenchi, la tabella, l'esportazione, "
                                "Verifica album online, la scansione e l'invio all'iPhone")
        for label, _extensions in FORMATS:
            self._format.addItem(tr(label))
        self._format.currentIndexChanged.connect(lambda _index: self._rebuild_views())
        self._reload_button = QPushButton("Rileggi")
        self._reload_button.setToolTip("F5. Rilegge la cartella aperta: i file nuovi, tolti o cambiati (gli altri "
                                       "dalla cache dei tag). Con Maiusc premuto rilegge tutti i file da zero.")
        self._reload_button.clicked.connect(self.reload_folder)
        self._reload_button.setIcon(icon("refresh"))
        self._reload_selected_button = QPushButton("Rileggi selezionati")
        self._reload_selected_button.setToolTip("Ctrl+F5. Rilegge solo le cartelle dei brani scelti (o degli artisti e "
                                                "degli album scelti negli elenchi): più svelto di Rileggi dopo aver "
                                                "cambiato qualche album fuori dal programma (TagScanner)")
        self._reload_selected_button.clicked.connect(self.reload_selected)
        self._folders_combo = QComboBox()
        self._folders_combo.setToolTip("Quali cartelle mostrare: tutte le cartelle della musica di questo PC "
                                       "(Impostazioni), una sola, o un'altra cartella qualsiasi")
        self._folders_combo.activated.connect(self._folder_chosen)
        top = QHBoxLayout()
        top.addWidget(self._search, 1)
        top.addWidget(QLabel("Cartelle:"))
        top.addWidget(self._folders_combo)
        top.addWidget(QLabel("Formato:"))
        top.addWidget(self._format)
        top.addWidget(self._folder_label, 1)
        top.addWidget(self._reload_button)
        top.addWidget(self._reload_selected_button)
        self._hidden_button = QPushButton()
        self._hidden_button.setToolTip("Le cartelle nascoste con il tasto destro: qui le mostri di nuovo")
        self._hidden_button.clicked.connect(self._show_hidden_folders)
        top.addWidget(self._hidden_button)
        self._update_hidden_button()
        self._fill_folder_combo()
        # i filtri a pulsanti, con quanti brani ha ognuno: fanno anche da legenda dei segni della colonna iPhone
        self._chips = ChipBar([text for _key, text, _tip in PC_CHIPS])
        self._chips.set_tips([tip for _key, _text, tip in PC_CHIPS])
        self._chips.currentIndexChanged.connect(lambda _index: self._fill_table())
        # la barra delle azioni sopra la tabella: le stesse voci del tasto destro, per i brani scelti
        self._actions = ActionBar([("copy", "go"), ("replace", ""), ("whole", ""), ("tags", ""), ("delete", "danger"),
                                   ("edit", ""), ("export", "")])

        self.browser = LibraryBrowser()
        self.browser.filter_changed.connect(self._fill_table)
        self._chips.scopeReset.connect(self._search_everywhere)
        self.browser.phone_state = self._browser_phone_state
        self.browser.phone_toggled.connect(self.set_wanted)
        self.browser.menu_requested.connect(self._browser_menu)

        self._table = QTableView()
        self._model = TrackTableModel(self, PENDING_LOOK, PENDING_TIP)
        self._table.setModel(self._model)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(self._table.fontMetrics().height() + 6)
        self._table.setAlternatingRowColors(False)    # le righe hanno la tinta del loro album (theme.album_bands)
        self._table.setWordWrap(False)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        header.setMinimumSectionSize(30)
        # nessun ordinamento iniziale: si mantiene l'ordine Artista/Album/Disco/Traccia finché l'utente non clicca
        # un'intestazione di colonna (Artista, Album, Titolo…), che poi mostra la freccia dell'ordinamento
        header.setSortIndicator(-1, Qt.AscendingOrder)
        header.setSortIndicatorShown(True)
        widths = [40, 50, 230, 160, 140, 180, 50, 90, 55, 220]
        for column, width in enumerate(widths):
            self._table.setColumnWidth(column, width)
        self._table.selectionModel().selectionChanged.connect(lambda _new, _old: self._selection_changed())
        self._table.setSortingEnabled(True)
        header.setSortIndicator(-1, Qt.AscendingOrder)
        self._table.setContextMenuPolicy(Qt.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._table_menu)
        self._table.viewport().installEventFilter(self)    # il suggerimento della colonna iPhone, al passaggio

        self.editor = TagEditor()
        self.editor.apply_requested.connect(self._apply_tag_changes)
        self.editor.revert_requested.connect(self._revert_tag_changes)
        self.editor.cover_provider = self.cover_of
        self.editor.edited_check = lambda track: self.overlay.is_edited(track.path)
        self.editor.renumber_requested.connect(self._renumber_selection)
        # E sulla tabella dei brani: il cursore nell'editor dei tag (solo quando la tabella ha il fuoco: in Cerca la E
        # resta una lettera)
        edit_shortcut = QShortcut(QKeySequence("E"), self._table, context=Qt.WidgetShortcut)
        edit_shortcut.activated.connect(self._edit_current_track)
        # Canc sulla tabella: i brani selezionati in attesa per Elimina dall'iPhone (i file del PC mai)
        delete_shortcut = QShortcut(QKeySequence(Qt.Key_Delete), self._table, context=Qt.WidgetShortcut)
        delete_shortcut.activated.connect(self._remove_selected_from_phone)
        # F5, in tutta la finestra: Rileggi della scheda che si vede
        refresh_shortcut = QShortcut(QKeySequence(Qt.Key_F5), self)
        refresh_shortcut.activated.connect(self._refresh_current_tab)
        # Ctrl+F5: Rileggi selezionati della scheda che si vede (PC e iPhone)
        selected_shortcut = QShortcut(QKeySequence(Qt.CTRL | Qt.Key_F5), self)
        selected_shortcut.activated.connect(self._refresh_selected_in_tab)
        editor_scroll = QScrollArea()
        self._editor_scroll = editor_scroll
        editor_scroll.setWidget(self.editor)
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        editor_scroll.setMinimumWidth(320)
        # l'editor dei tag si chiude (✕) e si riapre con Cambia i tag o il tasto E
        self._editor_panel = QWidget()
        editor_title = QLabel("Cambia i tag")
        editor_title.setObjectName("panelTitle")
        close_editor = QToolButton()
        close_editor.setText("✕")
        close_editor.setAccessibleName(tr("Chiudi l'editor dei tag"))
        close_editor.setToolTip("Chiude l'editor dei tag: si riapre con Cambia i tag o il tasto E")
        close_editor.clicked.connect(lambda: self._editor_panel.setVisible(False))
        editor_head = QHBoxLayout()
        editor_head.addWidget(editor_title, 1)
        editor_head.addWidget(close_editor)
        editor_layout = QVBoxLayout(self._editor_panel)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.addLayout(editor_head)
        editor_layout.addWidget(editor_scroll, 1)

        tracks_box = QWidget()
        tracks_layout = QVBoxLayout(tracks_box)
        tracks_layout.setContentsMargins(0, 0, 0, 0)
        tracks_layout.setSpacing(4)
        tracks_layout.addWidget(self._actions)
        tracks_layout.addWidget(self._table, 1)
        left = QSplitter(Qt.Vertical)
        left.addWidget(self.browser)
        left.addWidget(tracks_box)
        left.setSizes([240, 520])
        left.setStretchFactor(1, 1)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self._editor_panel)
        splitter.setSizes([1040, 330])
        splitter.setStretchFactor(0, 1)

        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addLayout(top)
        layout.addWidget(self._chips)
        layout.addWidget(splitter, 1)
        self._update_action_bar()
        return tab

    def _build_pending_bar(self) -> QFrame:
        """La barra blu delle azioni sull'iPhone in attesa, sopra le schede: il totale, cosa c'è, l'ultima cosa
        aggiunta (già contata nel totale), Annulla tutto e Applica. Si vede quando c'è qualcosa da dire."""
        self._pending_bar = QFrame()
        self._pending_bar.setObjectName("pendingBar")
        self._pending_bar.setStyleSheet("QFrame#pendingBar { background: rgba(40, 110, 230, 30); "
                                        "border: 1px solid rgba(40, 110, 230, 90); border-radius: 6px; }")
        self._pending_label = QLabel()
        self._pending_label.setWordWrap(True)
        self._pending_last = QLabel()
        self._pending_last.setWordWrap(True)
        self._pending_last.setStyleSheet(f"color: {ok_color()}")
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(self._pending_label)
        texts.addWidget(self._pending_last)
        self._undo_button = QPushButton("Annulla tutto")
        self._undo_button.setToolTip("Toglie tutte le azioni in attesa: sull'iPhone non cambia niente")
        self._undo_button.clicked.connect(self._undo_pending)
        self._apply_button = QPushButton("Applica…")
        self._apply_button.setProperty("role", "go")
        self._apply_button.setIcon(icon("check", "white"))
        self._apply_button.clicked.connect(self._apply_clicked)
        self._apply_dot = CornerDot(self._apply_button)     # giallo: azioni da applicare (smorzato: iPhone scollegato)
        self._apply_flash = Flasher(self._apply_button)     # un breve lampeggio a ogni azione aggiunta
        self._applying = False         # Applica in corso: il pulsante è rosso, Ferma
        self._stopping = False
        row = QHBoxLayout(self._pending_bar)
        row.setContentsMargins(10, 6, 10, 6)
        row.addLayout(texts, 1)
        row.addWidget(self._undo_button)
        row.addWidget(self._apply_button)
        self._pending_bar.setVisible(False)
        return self._pending_bar

    # ================================================================== avvio e cartelle

    def _load_device_listing(self) -> None:
        """L'ultimo elenco della musica dell'iPhone, per la colonna "iPhone" e la scheda iPhone anche a telefono
        scollegato."""
        listing = load_listing(config_dir())
        if listing and not self.pending.needs_refresh and (
                not self.pending.total() or self.pending.device_id == listing["device_id"]):
            self.pending.device_id = listing["device_id"]
            self.pending.device_name = listing["device"]
            self.phone_playlists = listing["playlists"]
            self._show_phone_tracks(listing["tracks"], f"{listing['device']}, elenco del {listing['saved_at']}")

    def show_iphone_connected(self, connected: bool) -> None:
        """Il titolo della scheda iPhone dice se è connesso ("iPhone ●" verde), anche quando si guarda la scheda PC."""
        index = self._tabs.indexOf(self.iphone_panel) if hasattr(self, "iphone_panel") else -1
        if index >= 0:
            self._tabs.tabBar().setTabTextColor(index, QColor(60, 180, 100) if connected else QColor())
            self._tabs.setTabToolTip(index, "iPhone connesso" if connected else "iPhone non connesso")
            self._update_tab_text()
            QTimer.singleShot(0, self._update_pending_bar)   # Applica si può premere solo a iPhone connesso

    def _update_tab_text(self) -> None:
        """Il titolo della scheda iPhone: "iPhone ●" se è connesso, con quante azioni sono in attesa."""
        index = self._tabs.indexOf(self.iphone_panel) if hasattr(self, "iphone_panel") else -1
        if index >= 0:
            text = "iPhone ●" if self.iphone_panel.connected else "iPhone"
            total = self.pending.total()
            if total:
                text += f" · {total} in attesa"
            self._tabs.setTabText(index, text)

    def set_registry(self, registry) -> None:
        """Il registro della provenienza è cambiato (collegamenti nuovi o tolti): confronti e viste da rifare."""
        self.registry = registry
        self._phone_index = PhoneIndex(self.phone_tracks, registry.links_here())
        self._states = {}
        self._fill_table()
        self.browser.refresh_phone_states()
        self._update_pending_bar()
        self.iphone_panel.pc_changed()

    def set_phone_tracks(self, tracks: list, device: str, playlists: list = None) -> None:
        """Chiamata dalla scheda iPhone quando ha letto la musica dell'app Musica: la salva e aggiorna le viste.
        playlists: le playlist lette insieme (PhonePlaylist, anche vuote); None: restano quelle di prima."""
        if playlists is not None:
            self.phone_playlists = list(playlists)
        try:
            if self.pending.needs_refresh:
                self.pending.recover(tracks)
            save_listing(config_dir(), device, tracks, self.phone_playlists, self.pending.device_id)
        except OSError as exc:
            self.statusBar().showMessage(f"Elenco dell'iPhone non salvato: {exc}", 10000)
        self._show_phone_tracks(tracks, f"{device}, letto ora")

    def _show_phone_tracks(self, tracks: list, label: str) -> None:
        self.phone_tracks = list(tracks)
        self._phone_rows = {}
        self._phone_songs = {}
        self._phone_by_pid = {}
        for position, item in enumerate(self.phone_tracks):
            self._phone_by_pid[item.pid] = item
            if item.album_sync_id:
                self._phone_rows.setdefault(item.album_sync_id, []).append(position)
            if item.sync_id:
                self._phone_songs.setdefault(item.sync_id, []).append(position)
        self.phone_label = label
        self._phone_index = PhoneIndex(tracks, self.registry.links_here())
        self._states = {}
        removed = self.pending.reconcile(self.tracks, lambda track: self._device_state(track)[0])
        removed += self.pending.reconcile_phone(tracks, self._update_still_needed)
        removed += self.pending.reconcile_sent(self._sent_since)
        removed += self.pending.reconcile_playlists(self.phone_playlists)
        gone = self.pending.drop_missing_files()
        if gone:
            self.statusBar().showMessage(f"Tolte dalla coda {gone} azioni per l'iPhone di file del PC che non ci sono "
                                         "più (spostati o rinominati): rifalle dal nuovo posto", 10000)
        removed += gone
        if removed:
            self._save_pending()
        self._model.device_header_tip = (f"Nell'app Musica dell'iPhone ({label}): ✔ stesso brano, ⟳ stesso brano "
                                         "con tag diversi, ≈ forse lo stesso (abbinato solo per i tag: da rivedere), "
                                         "vuoto = non c'è; la spunta: voglio il brano sull'iPhone")
        self.iphone_panel.set_phone_tracks(tracks, label)
        self._update_chip_counts()
        self._fill_table()
        self.browser.refresh_phone_states()
        self._update_pending_bar()

    def _startup(self) -> None:
        """All'avvio: --open; altrimenti quello che era aperto l'ultima volta: le cartelle della musica di questo
        computer (anche la prima volta) o una cartella aperta con Apri cartella, se c'è ancora; altrimenti le cartelle
        della musica."""
        self.statusBar().showMessage("Avvio: preparo l'elenco salvato dell'iPhone, attendi…")
        self.statusBar().repaint()
        with waiting():
            self._load_device_listing()
        self.statusBar().clearMessage()
        if self.pending.invalid:
            QMessageBox.warning(self, "Applica", f"Azioni non valide ignorate: {self.pending.invalid}. "
                                "Controlla la coda prima di applicarla.")
        self._start_cache_cleaning()
        last = self.app_settings.last_opened
        music = self._existing_music_dirs()
        if self.open_on_start is not None:
            self.load_folder(self.open_on_start)
        elif last and last != MUSIC_MARK and Path(last).is_dir():
            self.load_folder(Path(last))
        elif music:
            self.open_music()
            if last and last != MUSIC_MARK:
                self.statusBar().showMessage(f"L'ultima cartella usata non è disponibile ({last}): apro le "
                                             "cartelle della musica", 15000)
        else:
            self.statusBar().showMessage(
                "Benvenuto! Premi \"Apri cartella\" per vedere la tua musica, o \"Importa cartella\" per copiarla "
                "nella Libreria. Le cartelle della musica di questo PC si scelgono in Impostazioni.")

    def library_dir(self) -> Path:
        result = self.app_settings.library_path()
        return result

    def source_track(self, path: Path):
        """Il brano di un file del PC fuori dalla cartella aperta (la sorgente di un brano dell'iPhone), con le
        modifiche in sospeso: dalla cache dei tag o letto dal file (solo lettura). None se non si legge."""
        track = cached_track(path, self.tag_cache)
        if track is None:
            track = load_track(path)
            if not track.error:
                self.tag_cache.store(track)
        if track.error:
            result = None
        else:
            self.overlay.apply([track])
            result = track
        return result

    def music_dirs(self) -> list:
        """Le cartelle della musica di questo computer (Impostazioni), in ordine."""
        result = self.app_settings.music_dirs()
        return result

    def _existing_music_dirs(self) -> list:
        result = []
        for folder in self.music_dirs():
            if folder.is_dir():
                result.append(folder)
        return result

    def preferred_order(self) -> tuple:
        """Tra più copie dello stesso brano: prima le Cartelle preferite (nomi), poi l'ordine delle cartelle della
        musica (library.preference)."""
        order = list(self.app_settings.preferred_folders)
        for folder in self.music_dirs():
            order.append(str(folder))
        result = tuple(order)
        return result

    @property
    def root_folder(self) -> Optional[Path]:
        """La cartella aperta, se è una sola (None con più cartelle o nessuna)."""
        result = self.root_folders[0] if len(self.root_folders) == 1 else None
        return result

    def showing_music(self) -> bool:
        """Sono aperte le cartelle della musica di questo computer (tutte quelle che ci sono)."""
        opened = set()
        for folder in self.root_folders:
            opened.add(path_key(folder))
        music = set()
        for folder in self._existing_music_dirs():
            music.add(path_key(folder))
        result = bool(opened) and opened == music
        return result

    def is_open(self, path: Path) -> bool:
        """Il file è in una delle cartelle aperte."""
        result = False
        for folder in self.root_folders:
            if Path(path).is_relative_to(folder):
                result = True
        return result

    def open_description(self) -> str:
        """Cosa è aperto, per i messaggi: le cartelle della musica, o la cartella."""
        if self.showing_music() and len(self.root_folders) > 1:
            result = f"le cartelle della musica ({len(self.root_folders)})"
        elif self.root_folders:
            result = str(self.root_folders[0])
        else:
            result = ""
        return result

    def save_settings(self) -> None:
        self.app_settings.save()

    def _open_settings(self) -> None:
        before = (self.library_dir(), self.music_dirs())
        showing = self.showing_music()
        various = list(self.app_settings.various_artists)
        dialog = SettingsDialog(self.app_settings, self, self.tag_cache)
        if dialog.exec():
            self._model.refresh()                  # il percorso completo delle cartelle, se è cambiato
            self.iphone_panel.pc_changed()
            if self.app_settings.various_artists != various:     # gli elenchi Artisti si rifanno
                set_various_artist_names(self.app_settings.various_artists)
                self._rebuild_views()
                self.iphone_panel.regroup()
            self._fill_folder_combo()
            if (self.library_dir(), self.music_dirs()) != before and (showing or not self.root_folders):
                self.open_music()
            else:
                self._apply_hidden()               # le cartelle escluse, se sono cambiate
            self.ringtones_panel.refresh_pc()      # la cartella delle suonerie, se è cambiata

    def _open_about(self) -> None:
        AboutDialog(self).exec()

    def _scan(self) -> None:
        """F6: la linguetta Controlli; dalla scheda iPhone controlla l'iPhone, dalla scheda PC il PC."""
        current = self._tabs.currentWidget()
        if current is self.iphone_panel:
            self.checks_panel.options.set_side(SIDE_PHONE)
        elif current is not self.checks_panel:
            self.checks_panel.options.set_side(SIDE_PC)
        else:
            self.checks_panel.refresh()
        self.show_checks()
        self.checks_panel.focus_scan()

    def show_checks(self) -> None:
        self._tabs.setCurrentWidget(self.checks_panel)

    def open_music(self) -> None:
        """La mia musica: tutte le cartelle della musica di questo computer insieme (la Libreria si crea se manca)."""
        library = self.library_dir()
        if library in self.music_dirs():
            try:
                library.mkdir(parents=True, exist_ok=True)
            except OSError as exc:             # disco scollegato, permessi: si aprono le altre cartelle
                QMessageBox.warning(self, "Libreria", f"La Libreria {library} non c'è e non si può creare: {exc}")
        folders = self._existing_music_dirs()
        if folders:
            self.load_folders(folders)
        else:
            self.statusBar().showMessage("Le cartelle della musica di questo PC non ci sono (dischi scollegati?): "
                                         "sceglile in Impostazioni → Cartelle della musica", 15000)

    def open_library(self) -> None:
        """Per compatibilità: apre le cartelle della musica."""
        self.open_music()

    def _open_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Cartella da aprire",
                                                  self.app_settings.last_folder)
        if folder:
            self.app_settings.last_folder = folder
            self.save_settings()
            self.load_folder(Path(folder))

    def _fill_folder_combo(self) -> None:
        """La scelta "Cartelle" della scheda PC: tutte le cartelle della musica, ognuna da sola (la Libreria segnata),
        la cartella aperta con Apri cartella se è un'altra, e Apri un'altra cartella…"""
        combo = self._folders_combo
        combo.blockSignals(True)
        combo.clear()
        music = self.music_dirs()
        library = path_key(self.library_dir())
        combo.addItem(f"Tutte le cartelle della musica ({len(music)})", "*")
        combo.setItemData(0, "\n".join(str(folder) for folder in music), Qt.ToolTipRole)
        current = 0 if self.showing_music() else -1
        for folder in music:
            text = folder.name or str(folder)
            if path_key(folder) == library:
                text += tr(" (Libreria)")
            combo.addItem(text, str(folder))
            combo.setItemData(combo.count() - 1, str(folder), Qt.ToolTipRole)
            if current < 0 and self.root_folder is not None and path_key(self.root_folder) == path_key(folder):
                current = combo.count() - 1
        if current < 0 and self.root_folder is not None:
            combo.addItem(f"Altra: {self.root_folder.name or self.root_folder}", str(self.root_folder))
            combo.setItemData(combo.count() - 1, str(self.root_folder), Qt.ToolTipRole)
            current = combo.count() - 1
        combo.addItem("Apri un'altra cartella…", "")
        combo.setCurrentIndex(max(0, current))
        combo.blockSignals(False)

    def _folder_chosen(self, index: int) -> None:
        value = self._folders_combo.itemData(index)
        if value == "*":
            self.open_music()
        elif value:
            self.load_folder(Path(value))
        else:
            self._fill_folder_combo()           # torna a quello aperto, poi la finestra per scegliere
            self._open_folder()

    # ------------------------------------------------------------------ cartelle nascoste

    @staticmethod
    def _folder_key(folder) -> str:
        result = os.path.normcase(os.path.abspath(str(folder)))
        return result

    def _is_hidden(self, path: Path, hidden: list) -> bool:
        """Il file è in una cartella nascosta o in una sua sottocartella."""
        key = self._folder_key(path.parent)
        result = False
        for folder in hidden:
            if key == folder or key.startswith(folder.rstrip("\\/") + os.sep):
                result = True
        return result

    def without_hidden(self, tracks: list) -> list:
        """I brani senza quelli delle cartelle nascoste e della cartella delle suonerie (anche se sta dentro una
        cartella della musica: le suonerie non sono musica)."""
        hidden = []
        for folder in self.app_settings.hidden_folders:
            hidden.append(self._folder_key(folder))
        ringtone_folder = self.app_settings.ringtone_path()
        if ringtone_folder is not None:
            hidden.append(self._folder_key(ringtone_folder))
        result = []
        for track in tracks:
            if not hidden or not self._is_hidden(track.path, hidden):
                result.append(track)
        return result

    def ringtone_folder_changed(self) -> None:
        """Scelta un'altra cartella delle suonerie: la scheda PC non la mostra (_apply_hidden), la scheda Suonerie sì."""
        self._apply_hidden()
        self.ringtones_panel.refresh_pc()

    def _update_hidden_button(self) -> None:
        count = len(self.app_settings.hidden_folders)
        self._hidden_button.setText(f"Cartelle nascoste ({count})…")
        self._hidden_button.setVisible(count > 0)

    def hide_folders(self, folders: list) -> None:
        """Nasconde le cartelle (con le sottocartelle) nella scheda PC: i file non cambiano, si ricorda in
        settings.json."""
        known = set()
        for folder in self.app_settings.hidden_folders:
            known.add(self._folder_key(folder))
        added = 0
        for folder in folders:
            if self._folder_key(folder) not in known:
                self.app_settings.hidden_folders.append(str(folder))
                known.add(self._folder_key(folder))
                added += 1
        self.save_settings()
        self._apply_hidden()
        self.statusBar().showMessage(f"Nascoste {added} cartelle: le mostri di nuovo con Cartelle nascoste… in alto",
                                     10000)

    def _apply_hidden(self) -> None:
        before = len(self.tracks)
        self.tracks = self.without_hidden(self._all_tracks)
        self._update_hidden_button()
        if len(self.tracks) != before:
            self._rebuild_views()

    def _show_hidden_folders(self) -> None:
        """La finestra delle cartelle nascoste: quelle spuntate si mostrano di nuovo."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Cartelle nascoste")
        dialog.resize(700, 360)
        label = QLabel("Spunta le cartelle da mostrare di nuovo nella scheda PC (i file non sono mai cambiati).")
        label.setWordWrap(True)
        folders = QListWidget()
        for folder in self.app_settings.hidden_folders:
            item = QListWidgetItem(folder)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            folders.addItem(item)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Mostra le spuntate")
        buttons.button(QDialogButtonBox.Cancel).setText("Chiudi")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label)
        layout.addWidget(folders, 1)
        layout.addWidget(buttons)
        if dialog.exec():
            kept = []
            for index in range(folders.count()):
                item = folders.item(index)
                if item.checkState() != Qt.Checked:
                    kept.append(item.text())
            self.app_settings.hidden_folders = kept
            self.save_settings()
            self._apply_hidden()

    def reload_folder(self) -> None:
        """Rileggi: rilegge le cartelle aperte; con Maiusc premuto tutti i file, senza la cache dei tag."""
        if not self.root_folders:
            QMessageBox.information(self, "Rileggi", "Nessuna cartella aperta")
        else:
            force = bool(QApplication.keyboardModifiers() & Qt.ShiftModifier)
            self.load_folders(list(self.root_folders), force)

    def reload_selected(self) -> None:
        """Rileggi selezionati (scheda PC, Ctrl+F5): solo le cartelle dei brani scelti (in tabella o, senza, degli
        artisti e degli album scelti negli elenchi)."""
        tracks = self.selected_tracks()
        if tracks:
            paths = []
            for track in tracks:
                paths.append(track.path)
            self.reload_paths(paths)
        else:
            self.statusBar().showMessage("Rileggi selezionati: scegli dei brani, o un artista o un album", 8000)

    def reload_paths(self, paths: list, then=None) -> None:
        """Rilegge solo le cartelle di questi file (con le sottocartelle), se sono dentro quelle aperte: i file nuovi,
        tolti o cambiati (gli altri dalla cache dei tag); i brani delle altre cartelle restano come sono. Una
        cartella che non c'è più toglie i suoi brani. then(), se c'è, alla fine (anche senza niente da rileggere)."""
        folders = []
        for path in paths:
            folder = Path(path).parent
            if self.is_open(folder):
                folders.append(folder)
        to_scan = outermost_folders(folders)
        chosen = set()
        for track in self._selected_table_tracks():
            chosen.add(path_key(track.path))

        def inside(path) -> bool:
            found = False
            for folder in to_scan:
                if Path(path).is_relative_to(folder):
                    found = True
            return found

        def work(progress, cancel):
            value = []
            seen = set()
            for folder in to_scan:
                if not cancel.is_set() and folder.is_dir():
                    for track in scan_folder(folder, progress, cancel, self.tag_cache):
                        key = path_key(track.path)
                        if key not in seen:
                            seen.add(key)
                            value.append(track)
            return value, cancel

        def done(result):
            tracks, cancel = result
            if cancel.is_set():
                self._start_fingerprints()
            elif self._leave_draft():
                replace_tracks(tracks)

        def replace_tracks(tracks):
            kept = []
            removed = 0
            for track in self._all_tracks:
                if inside(track.path):
                    removed += 1
                else:
                    kept.append(track)
            self.overlay.apply(tracks)
            self._all_tracks = kept + tracks
            self.tracks = self.without_hidden(self._all_tracks)
            keep = set()
            for track in self.tracks:
                if path_key(track.path) in chosen:
                    keep.add(id(track))
            self._rebuild_views(keep)
            self.statusBar().showMessage(f"Riletti {songs(len(tracks))} in {len(to_scan)} cartelle (prima "
                                         f"{removed})", 8000)
            self.iphone_panel.check_missing_sources()
            self._start_fingerprints()
            if then is not None:
                then()

        if to_scan:
            self._stop_fingerprints()
            self.runner.run("Rilettura dei brani scelti", work, done)
        else:
            self.statusBar().showMessage("Niente da rileggere: i file scelti non sono nelle cartelle aperte", 8000)
            if then is not None:
                then()

    def load_folder(self, folder: Path, force: bool = False) -> None:
        self.load_folders([folder], force)

    def load_folders(self, folders: list, force: bool = False) -> None:
        """Legge le cartelle (una, o le cartelle della musica insieme) e le mostra nella scheda PC; un file in due
        cartelle annidate conta una volta."""
        folders = list(folders)
        to_scan = outermost_folders(folders)

        def work(progress, cancel):
            value = []
            seen = set()
            for folder in to_scan:
                if not cancel.is_set():
                    for track in scan_folder(folder, progress, cancel, self.tag_cache, force):
                        key = path_key(track.path)
                        if key not in seen:
                            seen.add(key)
                            value.append(track)
            return value, cancel

        def done(result):
            tracks, cancel = result
            if cancel.is_set():
                self._start_fingerprints()
            elif self._leave_draft():
                replace_tracks(tracks)

        def replace_tracks(tracks):
            for folder in folders:
                protect_folder(folder)
            self.overlay.apply(tracks)
            self._all_tracks = tracks
            self.tracks = self.without_hidden(tracks)
            self.root_folders = folders
            showing_music = self.showing_music()
            self.app_settings.last_opened = MUSIC_MARK if showing_music else str(folders[0])   # al prossimo avvio
            self.save_settings()
            self.check_results = {}
            if showing_music and len(folders) > 1:
                label = f"Le cartelle della musica di questo PC: {', '.join(str(folder) for folder in folders)}"
            elif path_key(folders[0]) == path_key(self.library_dir()):
                label = f"Libreria: {folders[0]}"
            else:
                label = f"Cartella: {folders[0]}"
            self._folder_label.setText(label)
            self._folder_label.setToolTip("\n".join(str(folder) for folder in folders))
            self._fill_folder_combo()
            self._rebuild_views()
            self._tabs.setCurrentIndex(0)
            hidden = len(tracks) - len(self.tracks)
            text = f"{len(self.tracks)} brani caricati"
            if hidden:
                text += f" ({hidden} nelle cartelle nascoste)"
            self.statusBar().showMessage(text, 8000)
            self.iphone_panel.check_missing_sources()
            self._start_fingerprints()

        self._stop_fingerprints()                # erano per le cartelle di prima
        self.runner.run("Lettura brani", work, done)

    # ================================================================== impronte in sottofondo

    def _start_fingerprints(self) -> None:
        """In sottofondo, dopo l'apertura di una cartella: l'impronta dell'audio dei file che non ce l'hanno ancora
        nella cache dei tag (nuovi, spostati, cambiati), così un file spostato e rinominato si ritrova sempre
        (relocate). La prima volta tutta la cartella, poi solo i file nuovi o cambiati. Non blocca niente; la cache
        si salva alla fine."""
        paths = []
        for track in self.tracks:
            if not track.error and track.path.suffix.lower() in FINGERPRINT_SUFFIXES:
                paths.append(track.path)
        cache = self.tag_cache

        def work(progress, cancel, emit):
            missing = []
            for path in paths:
                if not cancel.is_set() and not cache.fingerprint(path):
                    missing.append(path)
            emit((FINGERPRINTS_TO_DO, len(missing)))
            done = 0
            start = 0
            while start < len(missing) and not cancel.is_set():
                batch = missing[start:start + FINGERPRINT_BATCH]
                for path, value in provenance.file_fingerprints(batch, None, cancel).items():
                    if value:
                        cache.store_fingerprint(path, value)
                        done += 1
                start += FINGERPRINT_BATCH
            emit((FINGERPRINTS_DONE, done))

        job = BackgroundJob(work)
        job.item.connect(self._fingerprints_news)
        job.finished.connect(self.tag_cache.save)
        self._fingerprint_job = job
        job.start()

    def _fingerprints_news(self, value) -> None:
        kind, count = value
        if kind == FINGERPRINTS_TO_DO and count >= FINGERPRINT_NOTICE:
            self.statusBar().showMessage(f"Impronte dell'audio in sottofondo: {count} file (servono per ritrovare i "
                                         "file spostati o rinominati)", 10000)
        elif kind == FINGERPRINTS_DONE and count >= FINGERPRINT_NOTICE:
            self.statusBar().showMessage(f"Impronte dell'audio calcolate: {count} file", 8000)

    def _stop_fingerprints(self) -> None:
        if self._fingerprint_job is not None and self._fingerprint_job.running:
            self._fingerprint_job.cancel()

    # ================================================================== pulizia della cache dei tag

    def _start_cache_cleaning(self) -> None:
        """All'avvio, ogni cache_clean_days giorni (Impostazioni): in sottofondo, la cache dei tag perde le voci dei
        file che non esistono più. Le voci dei dischi non collegati (un disco esterno staccato) non si guardano e
        restano: le toglie solo Ripulisci la cache ora con la sua spunta (Impostazioni)."""
        days = self.app_settings.cache_clean_days
        if isinstance(days, int) and self.tag_cache.clean_due(days):
            cache = self.tag_cache

            def work(progress, cancel, emit):
                emit(cache.clean(False, cancel))

            job = BackgroundJob(work)
            job.item.connect(self._cache_cleaned)
            job.finished.connect(self.tag_cache.save)
            self._cache_job = job
            job.start()

    def _cache_cleaned(self, value) -> None:
        removed, _kept = value
        if removed:
            self.statusBar().showMessage(f"Cache dei tag ripulita: tolte {removed} voci di file che non esistono "
                                         "più", 10000)

    def _stop_cache_cleaning(self) -> None:
        if self._cache_job is not None and self._cache_job.running:
            self._cache_job.cancel()

    # ================================================================== navigatore e tabella

    def format_tracks(self) -> list:
        """I brani del formato scelto (tutti con "Tutti i formati")."""
        extensions = FORMATS[max(0, self._format.currentIndex())][1]
        if extensions is None:
            result = list(self.tracks)
        else:
            result = []
            for track in self.tracks:
                if track.path.suffix.lower() in extensions:
                    result.append(track)
        return result

    def _update_format_counts(self) -> None:
        counts = {}
        for track in self.tracks:
            suffix = track.path.suffix.lower()
            counts[suffix] = counts.get(suffix, 0) + 1
        for index, (label, extensions) in enumerate(FORMATS):
            if extensions is None:
                total = len(self.tracks)
            else:
                total = 0
                for extension in extensions:
                    total += counts.get(extension, 0)
            self._format.setItemText(index, f"{tr(label)} ({total})")

    def _rebuild_views(self, keep_tracks: Optional[set] = None) -> None:
        self._states = {}
        self._by_path = {}
        for track in self.tracks:
            self._by_path[path_key(track.path)] = track
        assign_groups(self.tracks)
        self._strays = album_strays(self.tracks)
        self._update_format_counts()
        self.browser.set_data(group_by_album(self.format_tracks()), self.check_results)
        self._update_chip_counts()
        self._fill_table(keep_tracks)
        self.iphone_panel.pc_changed()
        self._update_pending_bar()

    def _track_filter(self):
        """None = tutti; altrimenti (artisti, album) scelti nel navigatore."""
        result = self.browser.track_filter()
        return result

    @staticmethod
    def _passes(track, track_filter) -> bool:
        if track_filter is None:
            result = True
        else:
            artists, albums = track_filter
            if albums:
                result = track.album_key in albums
            else:
                result = track.album_key[0] in artists
        return result

    def _categories(self, track) -> set:
        """I filtri a pulsanti (PC_CHIPS) in cui sta un brano: tutti; non sull'iPhone, ✔, ⟳ o ≈ (come la colonna
        iPhone); modificato; fuori dalla cartella del suo album; in attesa."""
        result = {"all"}
        if self.overlay.is_edited(track.path):
            result.add("edited")
        if id(track) in self._strays:
            result.add("stray")
        if self._phone_index is not None and not track.error:
            if self.pending.get(track.path):
                result.add("pending")
            status, _phone_track, linked = self._device_state(track)
            if status == DEVICE_ABSENT:
                result.add("absent")
            elif not linked:
                result.add("probable")
            elif status == DEVICE_SAME:
                result.add("same")
            else:
                result.add("stale")
        return result

    def _update_chip_counts(self) -> None:
        """Il numero di brani di ogni filtro a pulsanti, tra quelli del formato scelto."""
        counts = {}
        for key, _text, _tip in PC_CHIPS:
            counts[key] = 0
        for track in self.format_tracks():
            for key in self._categories(track):
                counts[key] += 1
        values = []
        for key, _text, _tip in PC_CHIPS:
            values.append(counts[key])
        if self._chips.set_counts(values):         # il filtro scelto era rimasto vuoto: di nuovo Tutti
            self._fill_table()

    def _update_action_bar(self) -> None:
        """La barra delle azioni sopra la tabella: le voci del tasto destro (pc_entries) per i brani scelti (o, senza
        selezione, quelli dell'artista o dell'album scelti negli elenchi), più Cambia i tag ed Esporta."""
        if hasattr(self, "_actions"):
            tracks = self.selected_tracks()
            entries = self.pc_entries(tracks) if tracks else []
            bar = {}
            notes = []
            keys = ["copy", "replace", "whole", "tags", "delete"]
            index = 0
            for text, enabled, slot in entries:
                if slot is not None and index < len(keys):
                    bar[keys[index]] = (text, enabled, slot)
                    index += 1
                elif slot is None:
                    notes.append(text)
            for key in keys:
                if key not in bar:
                    bar[key] = (tr({"copy": "Copia da PC a iPhone", "replace": "Ricopia da PC a iPhone",
                                    "whole": "Ricopia l'album intero da PC a iPhone",
                                    "tags": "Usa i tag da PC a iPhone", "delete": "Elimina dall'iPhone"}[key]),
                                False, None)
            editable = self.editor.editable(tracks)
            bar["edit"] = ("Cambia i tag…", editable, self._open_editor)
            bar["export"] = ("Esporta in una cartella…", bool(tracks), self._export_selection)
            if not tracks:
                who = "Scegli dei brani, o un artista o un album:"
            elif len(tracks) == 1:
                who = "1 brano scelto:"
            else:
                who = f"{len(tracks)} brani scelti:"
            self._actions.set_entries(who, bar, " · ".join(notes))
            self._actions.button("edit").setToolTip(
                "Seleziona brani leggibili, senza WMA, WAV o AIFF." if not editable else "Cambia i tag…")

    def _open_editor(self) -> None:
        """Cambia i tag (barra delle azioni, tasto destro): l'editor a destra, con il cursore nel primo campo."""
        if not self._selected_table_tracks() and self.editor.editable(self.selected_tracks()):
            self._table.selectAll()
        self._editor_panel.setVisible(True)
        if self.editor.focus_first_field():
            self._editor_scroll.ensureWidgetVisible(self.editor.focusWidget() or self.editor)

    def _visible_tracks(self) -> list:
        track_filter = self._track_filter()
        needle = self._search.text().strip().lower()
        chip = PC_CHIPS[self._chips.currentIndex()][0]
        visible = []
        without_chip = 0                          # quanti si vedrebbero con il filtro Tutti
        outside = 0                               # quanti la ricerca trova fuori dalla scelta di Artisti e Album
        for track in self.format_tracks():
            chosen = self._passes(track, track_filter)
            shown = chosen
            if needle:
                haystack = " ".join([track.title, track.tags.artist, track.tags.album_artist,
                                     track.tags.album]).lower()
                found = needle in haystack
                shown = chosen and found
                if found and not chosen:
                    outside += 1
            if shown:
                without_chip += 1
            if shown and chip != "all":
                shown = chip in self._categories(track)
            if shown:
                visible.append(track)
        self._chips.set_shown(len(visible), without_chip)
        self._chips.set_outside(self.browser.chosen_text(), outside)
        # lo stesso album in due copie (due cartelle, o FLAC e MP3 nella stessa cartella): prima tutta una copia, poi
        # l'altra, non mescolate; i dischi in cartelle diverse sono una copia, in ordine di disco (album_parts)
        part_of = album_parts(visible)
        visible.sort(key=lambda t: (t.album_key[0].lower(), t.album_key[1].lower(), part_of[str(t.path)].lower(),
                                    t.path.suffix.lower()) + track_sort_key(t))
        return visible

    def _search_everywhere(self) -> None:
        """Cerca in tutti (nota della ricerca): toglie la scelta di Artisti e Album, la ricerca resta."""
        self.browser.clear_selection()
        self._fill_table()

    def _fill_table(self, keep_tracks: Optional[set] = None) -> None:
        if keep_tracks is None:
            keep_tracks = set()
            for track in self._selected_table_tracks():
                keep_tracks.add(id(track))
        visible = self._visible_tracks()
        if self.editor.has_unsaved_changes():
            targets = {id(track) for track in self.editor.targets()}
            selected = {id(track) for track in visible if id(track) in keep_tracks}
            if selected != targets and not self._leave_draft():
                search, fmt, chip = self._last_filters
                for widget in (self._search, self._format, self._chips):
                    widget.blockSignals(True)
                self._search.setText(search)
                self._format.setCurrentIndex(fmt)
                self._chips.setCurrentIndex(chip)
                for widget in (self._search, self._format, self._chips):
                    widget.blockSignals(False)
                visible = self._visible_tracks()
                if not targets.issubset({id(t) for t in visible}):
                    self.browser.choose_albums({track.album_key for track in self.editor.targets()})
                    visible = self._visible_tracks()
                keep_tracks = targets
        self._last_filters = (self._search.text(), self._format.currentIndex(), self._chips.currentIndex())
        self._visible = visible
        model = self._table.selectionModel()
        model.blockSignals(True)
        self._model.set_tracks(self._visible)
        header = self._table.horizontalHeader()
        if header.sortIndicatorSection() >= 0:
            self._model.sort(header.sortIndicatorSection(), header.sortIndicatorOrder())
        selection = QItemSelection()
        last = len(COLUMNS) - 1
        for row in range(self._model.rowCount()):
            if id(self._model.track(row)) in keep_tracks:
                selection.select(self._model.index(row, 0), self._model.index(row, last))
        model.select(selection, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        model.blockSignals(False)
        self._table.viewport().update()
        self._selection_changed()

    # ================================================================== passo 5: spunte e modifiche in attesa

    def _device_state(self, track) -> tuple:
        """(stato, PhoneTrack o None, collegato dal registro) del brano rispetto all'iPhone, ricordato fino al prossimo
        cambio di brani, tag, registro o musica dell'iPhone."""
        key = id(track)
        result = self._states.get(key)
        if result is None:
            status = DEVICE_ABSENT
            phone_track = None
            linked = False
            if self._phone_index is not None and not track.error:
                status, phone_track, _found = device_status(track, self._phone_index)
                linked = phone_track is not None and self._phone_index.via_registry(track)
            result = (status, phone_track, linked)
            self._states[key] = result
        return result

    def phone_known(self) -> bool:
        """C'è un elenco della musica dell'iPhone (letto ora o ricordato): la colonna iPhone ha le spunte."""
        result = self._phone_index is not None
        return result

    def device_state(self, track) -> tuple:
        result = self._device_state(track)
        return result

    def stray_folder(self, track) -> str:
        """La cartella principale dell'album di un brano che sta fuori da lì (library.album_strays), "" altrimenti."""
        result = self._strays.get(id(track), "")
        return result

    def device_checked(self, row: int, checked: bool) -> None:
        """Una spunta della colonna iPhone cambiata a mano: vale per tutte le righe selezionate, se la riga lo è."""
        if self._phone_index is not None:
            rows = self._selected_rows()
            if row not in rows:
                rows = [row]
            tracks = []
            for selected in rows:
                tracks.append(self._track_at_row(selected))
            self.set_wanted(tracks, checked)

    def set_wanted(self, tracks: list, checked: bool) -> None:
        """Mette o toglie la spunta "voglio questi brani sull'iPhone": le modifiche restano in attesa fino ad Applica."""
        if self._phone_index is not None and not self._applying:
            kept = 0
            grouped = False
            for track in tracks:
                if self.pending.get(track.path) == ALBUM:
                    grouped = True
                elif not track.error:
                    status, _phone_track, linked = self._device_state(track)
                    action = self.pending.get(track.path)
                    new_action = toggled(status, linked, action, checked)
                    if not checked and status != DEVICE_ABSENT and not linked:
                        kept += 1
                    self.pending.set(track.path, new_action)
            self.pending_changed()
            if grouped:
                self.statusBar().showMessage("Per togliere l'album intero apri Applica e premi la ✕ dell'album.", 15000)
            elif kept:
                self.statusBar().showMessage(
                    f"{kept} brani restano sull'iPhone: sono abbinati solo per i tag. Per toglierli da qui associa "
                    "prima la sorgente (scheda iPhone, tasto destro), oppure eliminali dalla scheda iPhone.", 15000)

    # ------------------------------------------------------------------ mettere in attesa

    def queue_files(self, tracks: list, action: str) -> list:
        """Mette in attesa un'azione per file del PC (Copia, Ricopia, Usa i tag, Elimina dall'iPhone): parte con
        Applica. Usa i tag vale solo per i brani ⟳ associati, Ricopia ed Elimina per quelli con la sorgente certa
        (registro); un brano abbinato solo per i tag non si tocca: prima si associa la sorgente. Restituisce i brani
        andati in attesa."""
        queued = []
        albums = set()
        for track in tracks:
            if not track.error:
                status, phone_track, linked = self._device_state(track)
                if action == SEND:
                    good = status == DEVICE_ABSENT
                elif action == UPDATE:
                    good = status == DEVICE_STALE and linked and phone_track.from_computer
                else:                         # Ricopia (anche una copertina nuova con gli stessi tag), Elimina
                    good = status != DEVICE_ABSENT and linked and phone_track.from_computer
                if good:
                    self.pending.set(track.path, action)
                    queued.append(track)
                    albums.add(track.album_key)
        if action == SEND and len(queued) > 1:
            text = f"Appena aggiunti: {len(queued)} brani ({len(albums)} album) {tr(PHRASES[action])}"
        else:
            text = f"Appena aggiunti: {songs(len(queued))} {tr(PHRASES[action])}"
        self.pending_changed(text if queued else "")
        return queued

    def _skip_reason(self, track) -> int:
        """Perché un brano non è andato in attesa per Usa i tag o Ricopia da PC a iPhone (queue_files)."""
        status, phone_track, linked = self._device_state(track)
        if track.error:
            result = SKIP_ERROR
        elif self._phone_index is None:
            result = SKIP_UNKNOWN
        elif status == DEVICE_ABSENT:
            result = SKIP_ABSENT
        elif not linked:
            result = SKIP_BY_TAGS
        elif not phone_track.from_computer:
            result = SKIP_OTHER
        else:
            result = SKIP_SAME
        return result

    def _explain_also_phone(self, tracks: list, queued: list) -> None:
        """"Anche sull'iPhone" senza tutti i brani in attesa: dice quanti ci sono andati e perché gli altri no,
        invece di non fare niente in silenzio."""
        queued_ids = set()
        for track in queued:
            queued_ids.add(id(track))
        counts = {}
        for track in tracks:
            if id(track) not in queued_ids:
                reason = self._skip_reason(track)
                counts[reason] = counts.get(reason, 0) + 1
        if queued:
            lines = [f"In attesa per l'iPhone (partono con Applica): {songs(len(queued))}.",
                     f"Non in attesa: {songs(len(tracks) - len(queued))}."]
        else:
            lines = ["Nessun brano è andato in attesa per l'iPhone: l'iPhone resta com'è."]
        for reason in SKIP_ORDER:
            if reason in counts:
                lines.append(skip_line(reason, counts[reason]))
        lines.append("Le modifiche dei tag sono salvate; i file sul PC non cambiano.")
        QMessageBox.information(self, "Anche sull'iPhone", "\n".join(lines))

    def queue_lost(self, tracks: list) -> None:
        """Dopo Applica: i brani tolti dall'iPhone per ricopiarli la cui copia nuova non è partita
        (phone_actions.ActionReport.lost_tracks) tornano in coda come Copia, così il prossimo Applica li rimanda."""
        for track in tracks:
            self.pending.set(track.path, SEND)
        self.pending_changed(f"Rimessi in coda: {songs(len(tracks))} {tr(PHRASES[SEND])} (tolti dall'iPhone per "
                             "ricopiarli, la copia nuova non è partita)" if tracks else "")

    def queue_pairs(self, pairs: list, action: str) -> None:
        """Ricopia o Usa i tag da PC a iPhone per coppie (PhoneTrack, Track) scelte nella scheda iPhone (anche con il
        file fuori dalle cartelle aperte)."""
        for phone_track, track in pairs:
            self.pending.set_phone(phone_track.pid, action, track.path)
        self.pending_changed(f"Appena aggiunti: {songs(len(pairs))} {tr(PHRASES[action])}" if pairs else "")

    def queue_deletes(self, phone_tracks: list) -> None:
        """Elimina dall'iPhone, per brani dell'iPhone messi da un computer."""
        count = 0
        for item in phone_tracks:
            if item.from_computer:
                link = self.registry.get(item.sync_id) if item.sync_id else None
                path = link.path if link is not None and link.here else None
                self.pending.set_phone(item.pid, DELETE, path)
                count += 1
        self.pending_changed(f"Appena aggiunti: {songs(count)} {tr(PHRASES[DELETE])}. I file del PC non cambiano."
                             if count else "")

    def queue_edits(self, phone_tracks: list, values: dict, extra: str = "") -> None:
        """Cambia i tag sull'iPhone: gli stessi valori per i brani scelti (messi da un computer)."""
        count = 0
        for item in phone_tracks:
            if item.from_computer:
                self.pending.set_phone(item.pid, EDIT, values=values)
                count += 1
        self.pending_changed(f"Appena aggiunti: {songs(count)} {tr(PHRASES[EDIT])}{tr(extra)}" if count else "")

    def pending_changed(self, message: str = "") -> None:
        """La coda è cambiata: si salva, si ridisegnano spunte e segni, la barra dice il totale e l'ultima cosa."""
        if message:
            self._last_pending = message
        self._save_pending()
        self._restyle_rows([])
        self.browser.refresh_phone_states()
        self._update_chip_counts()
        if PC_CHIPS[self._chips.currentIndex()][0] == "pending":
            self._fill_table()
        self._update_pending_bar()
        self.iphone_panel.pending_changed()
        if hasattr(self, "ringtones_panel"):
            self.ringtones_panel.pending_changed()

    def _sent_since(self, key: str, since: str) -> bool:
        """Il file (overlay.path_key) è stato mandato all'iPhone da questo PC dall'ora since in poi: una Ricopia
        in coda è fatta (registro della provenienza, "inviato")."""
        result = False
        for link in self.registry.links.values():
            if link.here and link.how == provenance.HOW_SENT and link.date >= since and path_key(link.path) == key:
                result = True
        return result

    def _update_still_needed(self, phone_track, path: str) -> bool:
        """Usa i tag da PC a iPhone è ancora da fare: il file del PC ha tag diversi da quelli dell'iPhone."""
        track = self.track_for_path(path)
        result = track is not None and bool(differences(track.tags, phone_track.tags))
        return result

    def track_for_path(self, path: str):
        """Il brano di un file del PC: quello aperto (con le modifiche in sospeso) o letto dal file; None se manca."""
        result = None
        if path:
            result = self._by_path.get(path_key(path))
            if result is None and Path(path).is_file():
                result = self.source_track(Path(path))
        return result

    def _album_removals(self, rows: list, singles: list) -> list:
        positions = set()
        for row in rows:
            positions.update(self._phone_rows.get(row, ()))
        for sync_id in singles:
            positions.update(self._phone_songs.get(sync_id, ()))
        result = [self.phone_tracks[i] for i in sorted(positions)]
        return result

    def pending_jobs(self) -> list:
        """Le azioni in attesa che si possono fare ora (pending.Job): per un file del PC serve il brano aperto e,
        tranne Copia, il suo brano dell'iPhone collegato dal registro; per un brano dell'iPhone, che ci sia ancora.
        Le altre restano in attesa (un file di una cartella non aperta, l'iPhone non ancora letto)."""
        by_pid = self._phone_by_pid
        jobs = []
        for key, entry in self.pending.entries():
            action = entry["action"]
            pid = key_pid(key)
            if key.startswith(RING_PREFIX):
                if Path(entry["path"]).is_file() and hasattr(self, "ringtones_panel"):
                    jobs.append(Job(key, RING_SEND, track=self.ringtones_panel.pc_ringtone(entry["path"])))
            elif key.startswith(RING_PHONE_PREFIX):
                ringtone = PhoneRingtone(entry.get("name") or Path(entry["path"]).stem, entry["path"],
                                         ORIGIN_COMPUTER, entry["pid"])
                jobs.append(Job(key, RING_DELETE, phone=ringtone))
            elif key.startswith(ALBUM_PREFIX):
                tracks = []
                for path in entry["paths"]:
                    track = self.track_for_path(path)
                    if track is not None and not track.error and Path(path).is_file():
                        tracks.append(track)
                remove = self._album_removals(entry["albums"], entry["tracks"])
                if tracks and len(tracks) == len(entry["paths"]) and self._phone_index is not None:
                    jobs.append(Job(key, ALBUM, track=tracks, phone=remove, values={"name": entry["name"]}))
            elif key.startswith(PLAYLIST_PREFIX):
                playlist = PhonePlaylist(pid=0, sync_id=entry["sync_id"], name=entry.get("name") or "?", count=0)
                jobs.append(Job(key, PLAYLIST_DELETE, phone=playlist))
            elif pid is None:
                track = self._by_path.get(key[len(FILE_PREFIX):])
                if track is not None and not track.error and self._phone_index is not None:
                    status, phone_track, linked = self._device_state(track)
                    usable = phone_track is not None and linked and phone_track.from_computer
                    if action == SEND and status == DEVICE_ABSENT:
                        jobs.append(Job(key, SEND, track=track))
                    elif action == REMOVE and usable:
                        jobs.append(Job(key, DELETE, track=track, phone=phone_track))
                    elif action == UPDATE and status == DEVICE_STALE and usable:
                        jobs.append(Job(key, UPDATE, track=track, phone=phone_track))
                    elif action == REPLACE and usable:
                        jobs.append(Job(key, REPLACE, track=track, phone=phone_track))
            else:
                phone_track = by_pid.get(pid)
                if phone_track is not None and phone_track.from_computer:
                    if action == DELETE:
                        jobs.append(Job(key, DELETE, phone=phone_track))
                    elif action == EDIT:
                        jobs.append(Job(key, EDIT, phone=phone_track, values=dict(entry.get("values", {}))))
                    else:
                        track = self.track_for_path(entry.get("path", ""))
                        if track is not None and not track.error:
                            jobs.append(Job(key, action, track=track, phone=phone_track))
        return jobs

    def _preview_jobs(self) -> list:
        """Controlla i file anche se sono ancora in memoria, senza accedere al disco a ogni spunta."""
        jobs = []
        for job in self.pending_jobs():
            if job.action not in (SEND, REPLACE, UPDATE) or job.track.path.is_file():
                jobs.append(job)
        return jobs

    def _blocked_jobs(self, jobs: list) -> list:
        ready = {job.key for job in jobs}
        labels = {action: tr(label) for action, label, _sub, _phrase in GROUPS}
        labels[REMOVE] = labels[DELETE]
        blocked = []
        for key, entry in self.pending.entries():
            if key not in ready:
                path = key[len(FILE_PREFIX):] if key.startswith(FILE_PREFIX) else entry.get("path", "")
                paths = entry.get("paths", [path] if path else [])
                name = entry.get("name") or path or key
                missing = next((p for p in paths if not Path(p).is_file()), "")
                if missing:
                    reason = tr("File non disponibile. Ricollega il disco o ripristina il file.") + " " + missing
                elif key.startswith(FILE_PREFIX) and path not in self._by_path:
                    reason = tr("Cartella chiusa. Usa Apri cartella.") + " " + str(Path(path).parent)
                elif self._phone_index is None or not self.iphone_panel.connected:
                    reason = tr("Elenco non aggiornato. Connetti l'iPhone.")
                else:
                    reason = tr("Controlla la sorgente e l'associazione, poi rileggi l'iPhone.")
                blocked.append((key, f"{labels[entry['action']]}: {name}", reason))
        return blocked

    def _restyle_rows(self, _tracks: list) -> None:
        """Le spunte e i segni della colonna iPhone da ridisegnare (il modello ricalcola solo le righe visibili)."""
        self._model.refresh()

    def _save_pending(self) -> None:
        try:
            self.pending.save()
        except OSError as exc:
            self.statusBar().showMessage(f"Modifiche in attesa non salvate nella cartella dati: {exc}", 10000)

    def _browser_phone_state(self, tracks: list):
        """(spunta di un artista o album negli elenchi, c'è qualcosa in attesa) o None senza la musica dell'iPhone."""
        result = None
        if self._phone_index is not None:
            on = 0
            usable = 0
            waiting = False
            for track in tracks:
                if not track.error:
                    usable += 1
                    action = self.pending.get(track.path)
                    waiting = waiting or bool(action)
                    if wanted(self._device_state(track)[0], action):
                        on += 1
            if usable and on == usable:
                state = Qt.Checked
            elif on:
                state = Qt.PartiallyChecked
            else:
                state = Qt.Unchecked
            result = (state, waiting)
        return result

    def _update_pending_bar(self) -> None:
        """La barra blu: il totale e cosa c'è ("4 brani da copiare da PC a iPhone · …"), sotto l'ultima cosa messa in
        attesa; Applica si preme a iPhone connesso e libero."""
        if hasattr(self, "_pending_bar"):
            total = self.pending.total()
            jobs = self.pending_jobs() if total else []
            self._pending_bar.setVisible(total > 0 or bool(self._last_pending))
            if total:
                detail = summary(jobs) + ". " if jobs else ""
                waiting = total - len(jobs)
                later = tr(f"{waiting} per brani non aperti ora (o con l'iPhone non ancora letto): partono quando ci "
                           "sono. ") if waiting else ""
                text = (f"<b>Azioni in attesa per l'iPhone: {total}.</b> {detail}{later}"
                        "Partono solo con Applica, a iPhone connesso.")
            else:
                text = "<b>Nessuna azione in attesa.</b> Copia, Ricopia, Usa i tag, Cambia i tag ed Elimina mettono " \
                       "qui le azioni per l'iPhone."
            self._pending_label.setText(text)
            self._pending_last.setText(self._last_pending)
            self._pending_last.setVisible(bool(self._last_pending))
            if self._applying and self.runner.is_busy:
                # durante Applica: rosso, Ferma (quello già fatto resta fatto, il resto resta in attesa)
                self._apply_button.setText("Mi fermo…" if self._stopping else "Ferma")
                self._apply_button.setEnabled(not self._stopping)
                self._apply_button.setToolTip("Ferma l'invio all'iPhone: quello che è già sull'iPhone resta, il resto "
                                              "resta in attesa per il prossimo Applica")
                self._set_apply_look("danger")
                self._apply_flash.stop()
                self._apply_dot.set_state(CornerDot.OFF)
            else:
                ready = bool(jobs) and self.iphone_panel.connected
                label = f"Applica {len(jobs)} azioni…" if len(jobs) != 1 else "Applica 1 azione…"
                self._apply_button.setText(label if ready else "Vedi coda…")
                self._apply_button.setEnabled(bool(total))
                # verde solo quando può partire davvero; a iPhone scollegato neutro (si guarda l'elenco)
                self._set_apply_look("go" if ready else "")
                if not jobs:
                    self._apply_dot.set_state(CornerDot.OFF)
                    self._apply_button.setToolTip("")
                elif self.iphone_panel.connected:
                    self._apply_dot.set_state(CornerDot.ON)
                    self._apply_button.setToolTip("Ci sono azioni da applicare all'iPhone (pallino giallo)")
                else:
                    self._apply_dot.set_state(CornerDot.MUTED)
                    self._apply_button.setToolTip("Ci sono azioni in attesa (pallino giallo smorzato): per applicarle "
                                                  "connetti l'iPhone. L'elenco si vede anche così")
                if jobs and self._shown_total is not None and total > self._shown_total:
                    self._apply_flash.flash()            # un'azione appena aggiunta: il pulsante che la farà partire
            self._shown_total = total
            self._undo_button.setEnabled(total > 0 and not self._applying)
            self._update_tab_text()
            self._update_action_bar()

    def _undo_pending(self) -> None:
        total = self.pending.total()
        answer = QMessageBox.No if self._applying else QMessageBox.question(self, "Annulla tutto",
                                      f"Togliere tutte le {total} azioni in attesa per l'iPhone? Sull'iPhone non "
                                      "cambia niente; le spunte tornano come sono sull'iPhone.")
        if answer == QMessageBox.Yes:
            self.clear_pending("Tolte tutte le azioni in attesa: sull'iPhone non è cambiato niente.")

    def clear_pending(self, message: str) -> None:
        """Svuota la coda (anche il recupero di un Applica interrotto) dopo la conferma di chi chiama."""
        self.pending.clear()
        self._last_pending = message
        self.pending_changed()
        self._fill_table()

    def pending_done(self, keys: list, failed: int) -> None:
        """Alla fine di Applica: le azioni riuscite escono dalla coda subito (senza aspettare che l'iPhone aggiorni il
        suo elenco); quelle non riuscite restano."""
        self.pending.remove(keys)
        done = "Applicata 1 azione" if len(keys) == 1 else f"Applicate {len(keys)} azioni"
        if failed == 1:
            message = f"{done} sull'iPhone; 1 non riuscita resta in attesa."
        elif failed:
            message = f"{done} sull'iPhone; {failed} non riuscite restano in attesa."
        else:
            message = f"{done} sull'iPhone."
        self.pending_changed(message)

    def pending_skipped(self, keys: list) -> None:
        """Brani lasciati fuori all'avviso dei formati doppi (Invia senza questi): escono dalla coda."""
        self.pending.remove(keys)
        count = len(keys)
        self.pending_changed("Tolto dalla coda 1 brano già sull'iPhone in un altro formato." if count == 1 else
                             f"Tolti dalla coda {count} brani già sull'iPhone in un altro formato.")

    def _remove_pending(self, keys: list) -> list:
        """Dalla finestra di Applica: toglie le azioni dalla coda e restituisce quelle rimaste."""
        removed = 0 if self._applying else self.pending.remove(keys)
        if removed:
            self.pending_changed(f"Tolte {removed} azioni dalla coda: non partono.")
        result = self._preview_jobs()
        return result

    def _set_apply_look(self, role: str) -> None:
        if self._apply_button.property("role") != role:
            self._apply_button.setProperty("role", role)
            name, color = APPLY_ICONS[role]
            self._apply_button.setIcon(icon(name, color))
            self._apply_button.style().unpolish(self._apply_button)
            self._apply_button.style().polish(self._apply_button)

    def _apply_clicked(self) -> None:
        """Il pulsante della barra blu: Applica, o durante Applica Ferma."""
        if self._applying and self.runner.is_busy:
            self._stopping = True
            self.runner.cancel()
            self._update_pending_bar()
        else:
            self._apply_pending()

    def _apply_status(self) -> tuple:
        """(si può applicare, perché no e cosa fare): l'iPhone connesso e nessuna operazione in corso."""
        if self.runner.is_busy:
            result = (False, f"Aspetta la fine di \"{tr(self.runner.title)}\" (barra di stato, in basso): il pulsante "
                             "si accende da solo.")
        elif not self.iphone_panel.connected:
            result = (False, "Connetti l'iPhone (scheda iPhone, pulsante Connetti iPhone): il pulsante si accende "
                             "da solo.")
        else:
            result = (True, "")
        return result

    def _apply_pending(self) -> None:
        """Applica: la finestra con tutte le azioni (ognuna si toglie), poi le fa tutte insieme."""
        _answer, jobs = self._preview_pending()
        if jobs:
            self.iphone_panel.apply_jobs(jobs)
            self._lock_apply()

    def _preview_pending(self, closing: bool = False) -> tuple:
        panel = self.iphone_panel
        preview = self.phone_tracks
        ready, _reason = self._apply_status()
        device = self.pending.device_name or panel.device_name      # anche a telefono scollegato: quello della coda
        dialog = ApplyDialog(self, self._preview_jobs(), self._remove_pending, panel.jobs_seconds, panel.jobs_notes,
                             ready, device, self._apply_status, self.runner.busy_changed,
                             blocked=self._blocked_jobs, closing=closing)
        answer = dialog.exec()
        jobs = []
        if answer == QDialog.Accepted and dialog.jobs:
            if preview is not self.phone_tracks or not self._apply_status()[0] or dialog.jobs != self._preview_jobs():
                QMessageBox.warning(self, "Applica", "L'elenco è cambiato. Riapri Applica per controllare le azioni.")
            else:
                jobs = dialog.jobs
        return answer, jobs

    def _lock_apply(self) -> None:
        self._applying = self.runner.is_busy
        self._tabs.setEnabled(not self._applying)
        self._stopping = False
        self._update_pending_bar()

    def _track_at_row(self, row: int):
        result = self._model.track(row)
        return result

    def _selected_rows(self) -> list:
        """Le righe selezionate, dagli intervalli della selezione: selectedRows() di Qt interroga il modello per ogni
        cella (con 14.000 brani selezionati, secondi a ogni cambio della selezione)."""
        rows = set()
        for selected in self._table.selectionModel().selection():
            rows.update(range(selected.top(), selected.bottom() + 1))
        result = sorted(rows)
        return result

    def _selected_table_tracks(self) -> list:
        result = []
        for row in self._selected_rows():
            result.append(self._track_at_row(row))
        return result

    def eventFilter(self, watched, event) -> bool:
        handled = False
        if watched is self._table.viewport():
            handled = show_on_tooltip(event, self._table, self._table_tooltip_at)
        result = handled or super().eventFilter(watched, event)
        return result

    def _table_tooltip_at(self, position) -> str:
        """Il suggerimento della cella sotto il mouse: per la colonna iPhone la tabella del confronto."""
        row = self._table.rowAt(position.y())
        column = self._table.columnAt(position.x())
        result = ""
        if row >= 0 and column == COL_DEVICE:
            result = self.device_tooltip(self._track_at_row(row))
        elif row >= 0 and column >= 0:
            result = self._model.data(self._model.index(row, column), Qt.ToolTipRole) or ""
        return result

    def device_tooltip(self, track) -> str:
        result = ""
        if self._phone_index is not None and track is not None:
            status, phone_track, _found = device_status(track, self._phone_index)
            if phone_track is None:
                result = DEVICE_TIP[DEVICE_ABSENT]
            else:
                tags = phone_track.tags
                matched = f"{tags.artist or tags.album_artist} — {tags.title}  ({tags.album})"
                if self._phone_index.via_registry(track):
                    link = self.registry.get(phone_track.sync_id)
                    how = f"Abbinato dal registro della provenienza ({link.how if link else '?'}): certo"
                    certain = True
                else:
                    how = "Abbinato per artista, album e titolo: probabile, non certo"
                    certain = False
                result = comparison_html(DEVICE_TIP[status].rstrip(":"), matched, how, certain,
                                         comparison(track.tags, phone_track.tags))
        return result

    def _table_menu(self, position) -> None:
        self._tracks_menu(self._table.viewport().mapToGlobal(position))

    def pc_entries(self, tracks: list) -> list:
        """Le azioni verso l'iPhone per brani del PC (tasto destro sulla tabella o su un artista/album, barra delle
        azioni): [(testo, attiva, funzione)], funzione None per una nota grigia. Tutte vanno in attesa e partono con
        Applica: Copia i brani che sull'iPhone non ci sono; Ricopia e Usa i tag quelli ⟳ con la sorgente certa
        (registro); Elimina quelli con la sorgente certa. Un brano abbinato solo per i tag (≈) non si tocca."""
        absent = []
        albums = set()
        stale = []
        linked_here = []
        seen = set()
        unlinked = 0
        waiting = 0
        for track in tracks:
            if not track.error and self._phone_index is not None:
                status, phone_track, linked = self._device_state(track)
                if self.pending.get(track.path):
                    waiting += 1
                elif status == DEVICE_ABSENT:
                    absent.append(track)
                    albums.add(track.album_key)
                elif linked and phone_track.from_computer and phone_track.pid not in seen:
                    seen.add(phone_track.pid)
                    linked_here.append(track)
                    if status == DEVICE_STALE:
                        stale.append(track)
                elif not linked:
                    unlinked += 1
        if len(absent) == 1:
            copy_text = "Copia 1 brano da PC a iPhone"
        elif absent:
            copy_text = f"Copia {len(absent)} brani ({len(albums)} album) da PC a iPhone"
        else:
            copy_text = "Copia da PC a iPhone: sull'iPhone ci sono già tutti"
        stale_text = songs(len(stale)) if stale else "nessun brano ⟳ con la sorgente"
        whole_plans, whole_foreign = self.whole_album_plan(tracks)
        whole_count = 0
        for plan in whole_plans:
            whole_count += len(plan.tracks)
        if not whole_count:
            whole_text = "Ricopia l'album intero da PC a iPhone: niente da ricopiare"
        elif len(whole_plans) == 1:
            whole_text = f"Ricopia l'album intero da PC a iPhone ({songs(whole_count)})"
        else:
            whole_text = f"Ricopia gli album interi da PC a iPhone: {len(whole_plans)} album ({songs(whole_count)})"
        result = [
            (copy_text, bool(absent), lambda: self.queue_files(absent, SEND)),
            (f"Ricopia da PC a iPhone: {stale_text}", bool(stale), lambda: self.queue_files(stale, REPLACE)),
            (whole_text, bool(whole_count), lambda: self.queue_whole_albums(whole_plans)),
            (f"Usa i tag da PC a iPhone: {stale_text}", bool(stale), lambda: self.queue_files(stale, UPDATE)),
            (f"Elimina {songs(len(linked_here))} dall'iPhone" if linked_here else
             "Elimina dall'iPhone: nessun brano con la sorgente", bool(linked_here),
             lambda: self.queue_files(linked_here, REMOVE)),
        ]
        if waiting:
            result.append((f"{songs(waiting)} già in attesa (Applica)", False, None))
        if unlinked:
            result.append((f"{songs(unlinked)} sull'iPhone abbinati solo per i tag (≈): per toglierli o aggiornarli "
                           "prima associa la sorgente (scheda iPhone)", False, None))
        if whole_foreign and whole_count:
            result.append((f"Ricopia l'album intero: {songs(whole_foreign)} dell'album sull'iPhone non messi da un "
                           "computer non si possono togliere (l'album resta con il nome vecchio)", False, None))
        if self._phone_index is None:
            result.append(("Collega l'iPhone: la sua musica non è ancora stata letta", False, None))
        return result

    def whole_album_plan(self, tracks: list) -> tuple:
        """Ricopia l'album intero da PC a iPhone per i brani scelti: ([WholeAlbum], quanti brani sull'iPhone non si
        possono togliere perché non messi da un computer). Una voce per ogni copia dei loro album: stesso album, stessa
        cartella dell'album e stesso formato (con FLAC e MP3 dello stesso album non si mandano tutti e due; i dischi
        in cartelle diverse sono una copia sola, scan_rules.album_parts: tag Disco o canzoni diverse). Si
        tolgono dall'iPhone tutti i brani dell'album, che siano associati o abbinati solo per i tag: le righe d'album
        dei brani ritrovati (se almeno metà dei loro brani è di questa copia; altrimenti solo i brani ritrovati), poi
        si reinviano tutti i file; i brani nuovi li manda questo PC, quindi la loro sorgente è certa."""
        wanted = set()
        for track in tracks:
            if not track.error:
                wanted.add((track.album_key, track.path.suffix.lower()))
        library = []                     # i brani della libreria di quegli album, in tutte le loro cartelle
        if self._phone_index is not None:
            for track in self.tracks:
                if not track.error and (track.album_key, track.path.suffix.lower()) in wanted:
                    library.append(track)
        part_of = album_parts(library)
        copies = {}
        order = []
        for track in tracks:
            if not track.error:
                folder = part_of.get(str(track.path), album_folder(track.path))
                copy = (track.album_key, folder, track.path.suffix.lower())
                if copy not in copies:
                    copies[copy] = []
                    order.append(copy)
        for track in library:
            copy = (track.album_key, part_of[str(track.path)], track.path.suffix.lower())
            if copy in copies:
                copies[copy].append(track)
        plans = []
        foreign = 0
        for copy in order:
            members = copies[copy]
            found = {}
            for track in members:
                _status, phone_track, _linked = self._device_state(track)
                if phone_track is not None:
                    found[phone_track.pid] = phone_track
            per_row = {}
            for phone_track in found.values():
                per_row[phone_track.album_sync_id] = per_row.get(phone_track.album_sync_id, 0) + 1
            rows = []
            singles = []
            for phone_track in found.values():
                row = phone_track.album_sync_id
                if row and per_row[row] * 2 >= len(self._phone_rows.get(row, ())):
                    if row not in rows:
                        rows.append(row)
                else:
                    singles.append(phone_track.sync_id)
            removals = self._album_removals(rows, singles)
            removed = len(removals)
            foreign += sum(not item.from_computer for item in removals)
            if members:
                folder = copy[1]
                key = album_key(folder, copy[2], copy[0])
                name = f"{copy[0][0]} — {copy[0][1]}" if copy[0][1] else Path(folder).name
                plans.append(WholeAlbum(key, members, rows, singles, name, removed))
        result = (plans, foreign)
        return result

    def queue_whole_albums(self, plans: list) -> None:
        """Ricopia l'album intero da PC a iPhone (WholeAlbum): una voce per album, in attesa. Ad Applica si tolgono
        dall'iPhone tutti i brani dell'album, si aspetta che l'album sparisca e si reinviano tutti i file del PC."""
        count = 0
        for plan in plans:
            paths = []
            for track in plan.tracks:
                paths.append(track.path)
            self.pending.set_album(plan.key, paths, plan.rows, plan.name, plan.singles)
            count += len(paths)
        albums = "1 album" if len(plans) == 1 else f"{len(plans)} album"
        self.pending_changed(f"Appena aggiunti: {albums} ({songs(count)}) da ricopiare interi da PC a iPhone"
                             if plans else "")

    def browser_menu_entries(self, tracks: list) -> list:
        """Le voci del tasto destro su un artista o un album: le stesse dei brani (pc_entries), per tutti i suoi, e
        Apri in TagScanner sulla cartella dell'album (o quella che contiene le sue cartelle)."""
        from .file_actions import find_tagscan, open_in_tagscan, start_folder
        result = list(self.pc_entries(tracks))
        paths = []
        for track in tracks:
            paths.append(track.path)
        executable = find_tagscan(self.app_settings.tagscan_path)

        def start() -> None:
            opened = open_in_tagscan(executable, paths)
            if opened:
                self.statusBar().showMessage(f"TagScanner aperto su {opened}: quando hai finito di cambiare i tag, "
                                             "premi Rileggi (F5)", 8000)
            else:
                self.statusBar().showMessage("La cartella non c'è su questo PC (disco scollegato o file spostati)",
                                             8000)

        if executable is None:
            result.append(("Apri in TagScanner (non trovato: Impostazioni → Generale)", False, None))
        else:
            result.append(("Apri in TagScanner", bool(start_folder(paths)), start))
        return result

    def _browser_menu(self, where) -> None:
        """Tasto destro su un artista o un album: le azioni verso l'iPhone per tutti i suoi brani."""
        show_entries_menu(self, self.browser_menu_entries(self.browser.menu_tracks), where, True)

    def _tracks_menu(self, where) -> None:
        """Tasto destro sui brani: le azioni verso l'iPhone (pc_entries, in attesa fino ad Applica), poi i comandi
        sui file e Nascondi la cartella."""
        tracks = self._selected_table_tracks()
        if tracks:
            from .file_actions import add_section, track_texts
            menu = QMenu(self)
            add_section(menu, "Verso l'iPhone (in attesa: partono con Applica)")
            for text, enabled, slot in self.pc_entries(tracks):
                action = menu.addAction(text)
                action.setEnabled(enabled)
                if slot is not None:
                    action.triggered.connect(slot)
            add_section(menu, "Sul PC")
            edit = menu.addAction("Cambia i tag…")
            edit.triggered.connect(self._edit_current_track)
            self.add_ringtone_entry(menu, tracks[0].path, tracks[0].title, len(tracks) == 1)
            add_section(menu, "File")
            paths = []
            for track in tracks:
                paths.append(track.path)
            add_file_entries(menu, paths, lambda text: self.statusBar().showMessage(text, 8000),
                             tagscan=self.app_settings.tagscan_path, texts=track_texts(tracks))
            menu.addSeparator()
            distinct = []
            for path in paths:
                if path.parent not in distinct:
                    distinct.append(path.parent)
            hide = menu.addAction(f"Nascondi la cartella ({len(distinct)})")
            hide.setToolTip("Non mostrare più i brani di questa cartella (e delle sue sottocartelle) nella scheda PC: "
                            "i file non cambiano; Cartelle nascoste… in alto le mostra di nuovo")
            hide.triggered.connect(lambda: self.hide_folders(distinct))
            menu.setToolTipsVisible(True)
            menu.exec(where)

    def ringtone_entry(self, single: bool) -> tuple:
        """(testo, attiva, suggerimento) della voce Crea una suoneria: senza ffmpeg dice cosa manca."""
        if not single:
            result = ("Crea una suoneria… (scegli un brano solo)", False, "")
        elif ringtones.find_ffmpeg(self.app_settings.ffmpeg_path) is None:
            result = ("Crea una suoneria… (manca ffmpeg: Impostazioni → Suonerie)", False, ringtones.FFMPEG_MISSING)
        else:
            result = ("Crea una suoneria…", True, "Un pezzo del brano (al massimo 40 s) diventa un .m4r nuovo nella "
                                                  "cartella delle suonerie: il brano non cambia")
        return result

    def add_ringtone_entry(self, menu, path, title: str, single: bool, label: str = "") -> None:
        text, enabled, tip = self.ringtone_entry(single)
        action = menu.addAction(text)
        action.setEnabled(enabled)
        action.setToolTip(tip)
        action.triggered.connect(lambda: self.create_ringtone(Path(path), title, label))

    def create_ringtone(self, source: Path, title: str, label: str = "", cleanup=None) -> None:
        """Crea una suoneria dal file source (del PC, o una copia temporanea di un brano dell'iPhone; cleanup() la
        toglie alla fine): la finestra, poi la scheda Suonerie aggiornata e, se chiesto, l'invio in attesa."""
        ffmpeg = ringtones.find_ffmpeg(self.app_settings.ffmpeg_path)
        if ffmpeg is None:
            QMessageBox.information(self, "Crea una suoneria", ringtones.FFMPEG_MISSING)
        else:
            folder = self.ringtones_panel.ensure_folder()
            if folder is not None:
                dialog = RingtoneDialog(self, ffmpeg, source, title or source.stem, folder, label or source.name)
                dialog.exec()
                if dialog.created is not None:
                    self.ringtones_panel.refresh_pc()
                    if dialog.send:
                        self.ringtones_panel.queue_send([self.ringtones_panel.pc_ringtone(dialog.created)])
                    self.statusBar().showMessage(f"Suoneria creata: {dialog.created} (scheda Suonerie)", 10000)
        if cleanup is not None:
            cleanup()

    def selected_tracks(self) -> list:
        """Brani selezionati in tabella; altrimenti quelli dell'artista o dell'album scelti negli elenchi."""
        result = self._selected_table_tracks()
        if not result and self._track_filter() is not None:
            result = list(self._visible)
        return result

    def show_side_tab(self, side: str) -> None:
        """La scheda PC (SIDE_PC) o iPhone (SIDE_PHONE)."""
        if side == SIDE_PHONE:
            self._tabs.setCurrentWidget(self.iphone_panel)
        else:
            self._tabs.setCurrentIndex(0)

    def check_scope(self) -> tuple:
        """(brani, descrizione) per la linguetta Controlli, con la regola della barra delle azioni: i brani
        selezionati nella lista; altrimenti quelli degli artisti o degli album scelti negli elenchi; altrimenti tutti
        (del formato scelto)."""
        selected = self._selected_table_tracks()
        track_filter = self._track_filter()
        if selected:
            tracks = selected
            how = HOW_SELECTED
        elif track_filter is not None:
            tracks = list(self._visible)
            how = HOW_ALBUMS if track_filter[1] else HOW_ARTISTS
        else:
            tracks = self.format_tracks()
            how = HOW_ALL
        albums = []
        for track in tracks:
            if track.album_key not in albums:
                albums.append(track.album_key)
        result = (tracks, scope_text("PC", how, tracks, albums, self.open_description()))
        return result

    def linked_phone(self, track):
        """Il brano dell'iPhone collegato con certezza (registro) al brano del PC, o None."""
        result = None
        index = self._phone_index
        if index is not None and index.via_registry(track):
            result = index.find(track)
        return result

    def queue_empty_playlists(self, playlists: list) -> None:
        """Elimina dall'iPhone le playlist vuote messe da un computer (PhonePlaylist; Controlli, I5): in attesa, parte
        con Applica."""
        count = 0
        for playlist in playlists:
            if playlist.from_computer and playlist.count == 0:
                self.pending.set_playlist(playlist, PLAYLIST_DELETE)
                count += 1
        text = "1 playlist vuota" if count == 1 else f"{count} playlist vuote"
        self.pending_changed(f"Appena aggiunte: {text} da eliminare dall'iPhone" if count else "")

    def queue_edit_values(self, pairs: list) -> None:
        """Cambia i tag sull'iPhone con valori diversi per ogni brano: [(PhoneTrack, {campo: valore})]."""
        count = 0
        for item, values in pairs:
            if item.from_computer and values:
                self.pending.set_phone(item.pid, EDIT, values=values)
                count += 1
        self.pending_changed(f"Appena aggiunti: {songs(count)} {tr(PHRASES[EDIT])}" if count else "")

    def show_tracks(self, paths: set) -> None:
        """Mostra i brani indicati (Mostra i brani dei Controlli): la scheda PC con solo i loro album (scelti
        nell'elenco Album, senza Cerca, Formato e filtro a pulsanti), quei brani selezionati e la tabella con il fuoco,
        così la selezione si vede. Se nessuno è nella scheda (cartella nascosta, file spostato) lo dice."""
        wanted = set()
        for path in paths:
            wanted.add(path_key(path))
        self._tabs.setCurrentIndex(0)
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        self._format.blockSignals(True)
        self._format.setCurrentIndex(0)
        self._format.blockSignals(False)
        self._chips.blockSignals(True)
        self._chips.setCurrentIndex(0)
        self._chips.blockSignals(False)
        self._rebuild_views()
        keep = set()
        albums = set()
        for track in self.tracks:
            if path_key(track.path) in wanted:
                keep.add(id(track))
                albums.add(track.album_key)
        self.browser.blockSignals(True)
        if albums:
            self.browser.choose_albums(albums)
        else:
            self.browser.clear_selection()
        self.browser.blockSignals(False)
        self._fill_table(keep)
        rows = self._selected_rows()
        if rows:
            self._table.scrollTo(self._model.index(rows[0], COL_TITLE))
            self._table.setFocus()
            self.statusBar().showMessage(f"{songs(len(rows))} selezionati, negli album del problema (elenco Album: "
                                         "scegli \"(Tutti gli album)\" per tornare a tutta la musica)", 10000)
        else:
            self.statusBar().showMessage("I brani del problema non sono nella scheda PC (cartella nascosta, file "
                                         "spostato o cancellato): Rileggi", 10000)
        self.activateWindow()

    def _refresh_current_tab(self) -> None:
        """F5: Rileggi della scheda che si vede (iPhone: rilegge la sua musica; Suonerie: solo le suonerie; le
        altre: le cartelle aperte)."""
        if self._tabs.currentWidget() is self.iphone_panel:
            self.iphone_panel.refresh()
        elif self._tabs.currentWidget() is self.ringtones_panel:
            self.ringtones_panel.reload()
        else:
            self.reload_folder()

    def _refresh_selected_in_tab(self) -> None:
        """Ctrl+F5: Rileggi selezionati della scheda che si vede (iPhone: i file del PC dei brani scelti; PC: le
        cartelle dei brani scelti)."""
        if self._tabs.currentWidget() is self.iphone_panel:
            self.iphone_panel.reload_selected_sources()
        elif self._tabs.currentIndex() == 0:
            self.reload_selected()

    def _remove_selected_from_phone(self) -> None:
        """Canc sulla tabella: i brani selezionati (o quello su cui si è) che sono sull'iPhone con la sorgente certa
        vanno in attesa per Elimina dall'iPhone (parte con Applica). Sul PC non cambia niente."""
        current = self._table.currentIndex()
        if not self._selected_rows() and current.isValid():
            self._table.selectRow(current.row())
        removable = []
        for track in self._selected_table_tracks():
            if not track.error and self._phone_index is not None:
                status, phone_track, linked = self._device_state(track)
                if status != DEVICE_ABSENT and linked and phone_track.from_computer:
                    removable.append(track)
        if not removable:
            self.statusBar().showMessage("Nessuno dei brani selezionati è sull'iPhone con la sorgente associata", 8000)
        else:
            self.queue_files(removable, REMOVE)

    def _edit_current_track(self) -> None:
        """Il tasto E sulla tabella: il brano su cui si è (se nessuno è selezionato, quello con il cursore) nell'editor,
        con il cursore nel primo campo."""
        current = self._table.currentIndex()
        if not self._selected_rows() and current.isValid():
            self._table.selectRow(current.row())
        self._open_editor()

    def _leave_draft(self) -> bool:
        leave = True
        if self.editor.has_unsaved_changes():
            box = QMessageBox(QMessageBox.Question, "Cambia i tag", "Salvare la bozza prima di cambiare selezione?",
                              parent=self)
            save = box.addButton("Salva", QMessageBox.AcceptRole)
            discard = box.addButton("Scarta", QMessageBox.DestructiveRole)
            stay = box.addButton("Resta", QMessageBox.RejectRole)
            box.setDefaultButton(stay)
            box.exec()
            if box.clickedButton() is save:
                self.editor._apply()
                leave = not self.editor.has_unsaved_changes()
            elif box.clickedButton() is discard:
                self.editor.set_tracks([])
            else:
                leave = False
        return leave

    def _selection_changed(self) -> None:
        """L'editor dei brani selezionati; senza brani selezionati ma con un album scelto negli elenchi, la copertina
        e il nome dell'album."""
        tracks = self._selected_table_tracks()
        albums = self.browser.selected_albums()
        previous = {id(t) for t in self.editor.targets()}
        changed = previous != {id(t) for t in tracks}
        if changed and not self._leave_draft():
            self._fill_table(previous)
        elif not tracks and len(albums) == 1:
            self.editor.show_album(self.browser.album_tracks(next(iter(albums))))
        elif changed or not self.editor.has_unsaved_changes():
            self.editor.set_tracks(tracks)
        self._update_action_bar()

    def _busy_changed(self, busy: bool) -> None:
        if not busy:
            self._applying = False                       # Applica finito (o fermato): il pulsante torna verde
            self._tabs.setEnabled(True)
            self._stopping = False
        for action in self._task_actions:
            action.setEnabled(not busy)
        self._reload_button.setEnabled(not busy)
        self.editor.setEnabled(not busy)
        QTimer.singleShot(0, self._update_pending_bar)

    # ================================================================== modifica tag

    def apply_tag_changes(self, pairs: list, cover: Optional[bytes] = None) -> None:
        """pairs: (Track, nuovi TrackTags o None se invariati). Le modifiche restano in sospeso nella cartella dati: i
        file sul PC non cambiano; valgono per le copie inviate all'iPhone, esportate o importate. L'iPhone non cambia:
        la differenza si vede (⟳) e si allinea a mano (Usa i tag, o la casella "Anche sull'iPhone")."""
        for track, new_tags in pairs:
            if new_tags is not None:
                self.overlay.set_tags(track, new_tags)
            if cover is not None:
                self.overlay.set_cover(track, cover)
        try:
            self.overlay.save()
            self.statusBar().showMessage(f"Modifiche salvate per l'iPhone su {len(pairs)} brani: i file sul PC "
                                         "non cambiano", 8000)
        except OSError as exc:
            QMessageBox.warning(self, "Modifiche", f"Modifiche NON salvate nella cartella dati: {exc}")
        self.refresh_after_tag_change()

    def _revert_tag_changes(self) -> None:
        tracks = []
        for track in self._selected_table_tracks():
            if self.overlay.is_edited(track.path):
                tracks.append(track)
        if tracks:
            for track in tracks:
                self.overlay.clear(track)
            try:
                self.overlay.save()
            except OSError as exc:
                QMessageBox.warning(self, "Modifiche", f"Cartella dati non scrivibile: {exc}")
            self.statusBar().showMessage(f"Tornati ai tag del file: {len(tracks)} brani", 5000)
            self.refresh_after_tag_change()

    def prepare_copy_for(self, track, copy: Path) -> None:
        """Applica a una copia le modifiche in sospeso del brano (esportazione, importazione)."""
        if self.overlay.is_edited(track.path):
            prepare_copy(copy, track.tags, self.overlay.cover_for(track.path))

    def cover_of(self, track):
        """La copertina da mostrare: quella nuova in sospeso, altrimenti quella del file."""
        result = self.overlay.cover_for(track.path)
        if result is None:
            result = read_cover(track.path)
        return result

    def _apply_tag_changes(self, changes: dict, cover) -> None:
        """Salva modifiche dell'editor dei tag. Con la casella "Anche sull'iPhone" i brani con la sorgente certa
        sull'iPhone vanno in attesa: Usa i tag da PC a iPhone, o Ricopia se è cambiata la copertina."""
        tracks = self.editor.targets()
        if not self.editor.editable(tracks):
            tracks = []
        pairs = []
        for track in tracks:
            new_tags = None
            if changes:
                new_tags = track.tags.copy()
                for name, value in changes.items():
                    setattr(new_tags, name, value)
            pairs.append((track, new_tags))
        if pairs:
            also_phone = self.editor.also_phone.isChecked()
            self.editor.also_phone.setChecked(False)
            self.apply_tag_changes(pairs, cover)
            if also_phone:
                queued = self.queue_files(tracks, REPLACE if cover is not None else UPDATE)
                if len(queued) < len(tracks):
                    self._explain_also_phone(tracks, queued)

    def _renumber_selection(self) -> None:
        tracks = self._selected_table_tracks()
        pairs = []
        for position, track in enumerate(tracks, start=1):
            new_tags = track.tags.copy()
            new_tags.track_number = position
            new_tags.track_total = len(tracks)
            pairs.append((track, new_tags))
        answer = QMessageBox.No if len(tracks) < 2 or not self.editor.editable(tracks) else QMessageBox.question(
            self, "Numera in ordine",
            f"Assegnare i numeri da 1 a {len(tracks)} ai brani selezionati, nell'ordine della tabella?")
        if answer == QMessageBox.Yes:
            self.apply_tag_changes(pairs, None)

    def store_check_result(self, result) -> None:
        self.check_results[(result.artist, result.album)] = result

    def refresh_after_tag_change(self) -> None:
        """Aggiorna viste e risultati di verifica dopo una modifica dei tag."""
        rekeyed = {}
        for result in self.check_results.values():
            key = result.local_tracks[0].album_key
            result.artist, result.album = key
            rekeyed[key] = result
        self.check_results = rekeyed
        keep = set()
        for track in self._selected_table_tracks():
            keep.add(id(track))
        self._rebuild_views(keep)

    # ================================================================== importa / esporta

    def _import_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Cartella da importare nella Libreria",
                                                  self.app_settings.last_import)
        if folder:
            self.app_settings.last_import = folder
            self.save_settings()
            library = self.library_dir()
            source = Path(folder)
            if source.resolve() == library.resolve():
                QMessageBox.information(self, "Importa", "Questa cartella è già la Libreria.")
            else:
                def work(progress, cancel):
                    tracks = scan_folder(source, progress, cancel, self.tag_cache)
                    self.overlay.apply(tracks)
                    value = copy_organized(tracks, library, move=False, progress=progress, cancel=cancel,
                                           prepare=self.prepare_copy_for,
                                           forced=lambda track: self.overlay.is_edited(track.path))
                    return value

                def done(report):
                    self._show_copy_report("Importa cartella", report)
                    self.open_music()

                self.runner.run("Importazione", work, done)

    def _export_selection(self) -> None:
        tracks = self.selected_tracks()
        if not tracks:
            QMessageBox.information(self, "Esporta",
                                    "Seleziona i brani in tabella, oppure scegli un artista o un album negli elenchi in alto.")
        else:
            folder = QFileDialog.getExistingDirectory(self, f"Cartella in cui esportare {len(tracks)} brani",
                                                      self.app_settings.last_export)
            if folder:
                self.app_settings.last_export = folder
                self.save_settings()

                def work(progress, cancel):
                    value = copy_organized(tracks, Path(folder), move=False, progress=progress, cancel=cancel,
                                           prepare=self.prepare_copy_for,
                                           forced=lambda track: self.overlay.is_edited(track.path))
                    return value

                self.runner.run("Esportazione", work,
                                lambda report: self._show_copy_report("Esporta", report))

    def _show_copy_report(self, title: str, report, verb: str = "copiati") -> None:
        message = report.summary().replace("copiati", verb)
        if report.errors:
            details = []
            for path, error in report.errors[:10]:
                details.append(f"{Path(path).name}: {error}")
            message += "\n\n" + "\n".join(details)
            QMessageBox.warning(self, title, message)
        else:
            QMessageBox.information(self, title, message)

    # ================================================================== verifica album

    def album_discogs_ready(self) -> bool:
        result = self.album_clients[SERVICE_DISCOGS].available()
        return result

    def _check_albums(self) -> None:
        """F7: la linguetta Controlli, con la Verifica online accesa."""
        self._scan()
        self.checks_panel.options.online_box.setChecked(True)

    # ================================================================== chiusura

    def closeEvent(self, event) -> None:
        self._stop_fingerprints()
        self._stop_cache_cleaning()
        self.scan_launcher.stop_background()          # l'Analisi AI in background
        self.app_settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self.save_settings()
        if self._applying and self.runner.is_busy:
            self.runner.cancel()
            self._stopping = True
            self._update_pending_bar()
            event.ignore()
        elif self.runner.is_busy:
            answer = QMessageBox.question(self, APP_NAME,
                                          "C'è un'operazione in corso. Interromperla e uscire?")
            if answer == QMessageBox.Yes:
                self.runner.cancel()
                event.accept()
            else:
                event.ignore()
        elif self._exit_checked:
            event.accept()
        else:
            choice, jobs = self._ask_pending_on_exit()
            if choice == EXIT_NOW:
                event.accept()
            elif choice == EXIT_AFTER_APPLY:
                event.ignore()
                self._exit_checked = True        # alla fine di Applica si esce, senza chiedere di nuovo
                self.iphone_panel.apply_jobs(jobs, closing=True, then=self.close)
                self._lock_apply()
            else:
                event.ignore()

    def _ask_pending_on_exit(self) -> tuple:
        jobs = []
        if not self.pending.total():
            result = EXIT_NOW
        else:
            answer, jobs = self._preview_pending(closing=True)
            if jobs:
                result = EXIT_AFTER_APPLY
            elif answer == EXIT_WITHOUT_APPLY:
                result = EXIT_NOW
            else:
                result = EXIT_CANCEL
        return result, jobs
