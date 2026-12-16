# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Crea una suoneria da un brano: la forma d'onda (ffmpeg), il pezzo da usare (al massimo ~40 s, trascinando sulla
forma d'onda o con i campi), dissolvenze, volume (Normalizza, ±dB) e volume crescente facoltativi
(ringtones.Effects), l'ascolto del pezzo con gli stessi effetti (ffmpeg prepara un WAV temporaneo, lo suona winsound:
niente QtMultimedia, che porterebbe nella build altre DLL di FFmpeg). Il risultato è un .m4r nuovo nella cartella
delle suonerie: il brano non cambia. Il brano può essere anche una suoneria (.m4r) riaperta per accorciarla o
cambiarne il volume: anche quella non cambia, la nuova è un altro file."""

from __future__ import annotations

import logging
import math
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .. import ringtones
from ..i18n import tr
from .worker import BackgroundJob
from .icons import icon
from .theme import note_color, set_role
from .widgets import ICON_COLOR, SideSwitch

log = logging.getLogger(__name__)

WAVE_COLOR = QColor(70, 130, 220)
SELECTION_COLOR = QColor(40, 110, 230, 60)
HANDLE_COLOR = QColor(40, 110, 230)
CURSOR_COLOR = QColor(220, 60, 60)
HANDLE_GRAB = 6          # pixel: quanto vicino a un bordo del pezzo si prende il bordo
TICK_MS = 40
ZOOM_MARGIN = 5.0        # lo zoom mostra il pezzo con questi secondi prima e dopo
TICK_STEPS = (0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0)   # i passi possibili del righello (secondi)
TICK_PIXELS = 70         # almeno tanti pixel tra due tacche del righello
PAUSE_TEXT = "#222222"   # il testo e l'icona di Pause sul giallo
STOPPED, LOADING, PLAYING, PAUSED = 0, 1, 2, 3     # gli stati dell'ascolto: fermo, ffmpeg lo prepara, suona, pausa


def _steady_width(buttons: list, texts: list) -> None:
    """Tutti i pulsanti larghi come il più largo con la scritta più lunga (in grassetto, come quando sono colorati o
    premuti): cambiando scritta o colore non si allargano e non spostano quelli accanto."""
    widest = 0
    for button in buttons:
        button.ensurePolished()
        before = button.text()
        bold = QFont(button.font())
        bold.setBold(True)
        for text in texts:
            button.setText(text)
            extra = QFontMetrics(bold).horizontalAdvance(text) - QFontMetrics(button.font()).horizontalAdvance(text)
            widest = max(widest, button.sizeHint().width() + extra)
        button.setText(before)
    for button in buttons:
        button.setFixedWidth(widest + 6)


def _format_seconds(value: float) -> str:
    whole = int(value)
    result = f"{whole // 60}:{whole % 60:02d}.{int(round((value - whole) * 10)) % 10}"
    return result


def _remove(path) -> None:
    if path is not None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass            # winsound lo tiene ancora aperto: resta nella cartella temporanea


class Player:
    """L'ascolto: il pezzo con gli effetti in un WAV temporaneo (ringtones.make_preview, in sottofondo), suonato da
    winsound. winsound non ha la pausa e non sa partire a metà: il WAV resta pronto finché pezzo ed effetti non
    cambiano, e per partire da un punto (Play dopo Pause) se ne suona una copia tagliata da lì
    (ringtones.cut_wav, subito). on_started(offset: i secondi dall'inizio del pezzo) quando parte, on_finished()
    quando arriva alla fine da solo, on_error(messaggio). stop() non avvisa: chi lo chiama sa perché."""

    def __init__(self, on_started, on_finished, on_error) -> None:
        self._on_started = on_started
        self._on_finished = on_finished
        self._on_error = on_error
        self._piece = None           # il WAV del pezzo intero, con gli effetti
        self._key = None             # (file, inizio, fine, effetti) di _piece
        self._cut = None             # la copia tagliata che suona ora
        self._sounding = False
        self._job = None
        self._generation = 0         # cresce a ogni ascolto o stop: un WAV pronto troppo tardi non suona
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._finish)

    @staticmethod
    def available() -> bool:
        try:
            import winsound  # noqa: F401 - solo per sapere se c'è (Windows)
            result = True
        except ImportError:
            result = False
        return result

    def play(self, ffmpeg: Path, source: Path, start: float, end: float, effects: ringtones.Effects = None,
             offset: float = 0.0) -> None:
        """Suona il pezzo start…end da offset secondi dopo l'inizio: subito se il WAV di questo pezzo con questi
        effetti è già pronto, altrimenti dopo ffmpeg."""
        self.stop()
        sound = effects if effects is not None else ringtones.Effects()
        key = (str(source), start, end, sound)
        if self._piece is not None and self._key == key:
            self._sound(offset, end - start)
        else:
            generation = self._generation

            def work(_progress, _cancel, emit):
                emit(ringtones.make_preview(ffmpeg, source, start, end, sound))

            job = BackgroundJob(work)
            job.item.connect(lambda path: self._ready(Path(path), key, offset, generation))
            job.failed.connect(lambda message: self._failed(message, generation))
            self._job = job
            job.start()

    def _ready(self, path: Path, key: tuple, offset: float, generation: int) -> None:
        if generation != self._generation:
            _remove(path)                        # fermato (o chiuso) mentre ffmpeg lo preparava
        else:
            _remove(self._piece)
            self._piece = path
            self._key = key
            self._sound(offset, key[2] - key[1])

    def _failed(self, message: str, generation: int) -> None:
        if generation == self._generation:
            self._on_error(message)

    def _sound(self, offset: float, length: float) -> None:
        import winsound
        try:
            target = self._piece
            if offset >= TICK_MS / 1000:
                self._cut = ringtones.cut_wav(self._piece, offset)
                target = self._cut
            winsound.PlaySound(str(target), winsound.SND_FILENAME | winsound.SND_ASYNC)
            self._sounding = True
            self._timer.start(max(0, int((length - offset) * 1000)) + 200)
            self._on_started(offset)
        except (RuntimeError, ringtones.RingtoneError) as exc:
            self._on_error(str(exc))

    def stop(self) -> None:
        self._generation += 1
        self._timer.stop()
        if self._sounding:
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except (ImportError, RuntimeError):
                pass
            self._sounding = False
        _remove(self._cut)
        self._cut = None

    def _finish(self) -> None:
        self.stop()
        self._on_finished()

    def close(self) -> None:
        """Alla chiusura della finestra: ferma e cancella anche il WAV del pezzo."""
        self.stop()
        _remove(self._piece)
        self._piece = None
        self._key = None


def _tick_step(pixels_per_second: float) -> float:
    """Ogni quanti secondi una tacca del righello: la più fitta con almeno TICK_PIXELS tra una tacca e l'altra."""
    result = TICK_STEPS[-1]
    index = len(TICK_STEPS) - 1
    while index >= 0:
        if TICK_STEPS[index] * pixels_per_second >= TICK_PIXELS:
            result = TICK_STEPS[index]
        index -= 1
    return result


def _tick_label(seconds: float, step: float) -> str:
    """La scritta di una tacca: m:ss, con i decimi se le tacche sono più fitte di un secondo."""
    whole = int(round(seconds, 1))
    result = f"{whole // 60}:{whole % 60:02d}"
    if step < 1:
        result = _format_seconds(seconds)
    return result


class WaveformView(QWidget):
    """La forma d'onda con il pezzo scelto: un clic e un trascinamento scelgono il pezzo, i bordi si spostano. In
    pausa (cursor_movable) la riga rossa dell'ascolto si trascina, solo dentro il pezzo (cursor_moved). Con lo zoom
    (set_zoom) si vede solo il pezzo con ZOOM_MARGIN secondi prima e dopo: la vista non si muove mentre si trascina,
    si rifà sul pezzo nuovo al rilascio. In alto un righello con i minuti e i secondi del brano."""

    selection_changed = Signal(float, float)
    cursor_moved = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.peaks = []
        self.total = 0.0
        self.start = 0.0
        self.end = 0.0
        self.cursor = -1.0           # la posizione dell'ascolto (secondi), -1 = niente
        self.cursor_movable = False  # in pausa: la riga rossa si trascina
        self.zoomed = False
        self.view_start = 0.0        # la parte del brano che si vede (secondi): tutto, o il pezzo ± ZOOM_MARGIN
        self.view_end = 0.0
        self._drag = ""              # "cursor", "start", "end" o "new"
        self._anchor = 0.0
        self.message = tr("Lettura del brano…")

    def set_audio(self, total: float, peaks: list) -> None:
        self.total = total
        self.peaks = list(peaks)
        self.message = ""
        self._fit_view()
        self.update()

    def set_selection(self, start: float, end: float) -> None:
        self.start = start
        self.end = end
        if not self._drag:
            self._fit_view()
        self.update()

    def set_zoom(self, zoomed: bool) -> None:
        self.zoomed = zoomed
        self._fit_view()
        self.update()

    def _fit_view(self) -> None:
        """La vista: tutto il brano, o con lo zoom il pezzo con ZOOM_MARGIN secondi prima e dopo."""
        if self.zoomed:
            self.view_start = max(0.0, self.start - ZOOM_MARGIN)
            self.view_end = min(self.total, self.end + ZOOM_MARGIN)
        else:
            self.view_start = 0.0
            self.view_end = self.total

    def _span(self) -> float:
        result = self.view_end - self.view_start
        return result

    def _x(self, seconds: float) -> float:
        span = self._span()
        result = (seconds - self.view_start) / span * self.width() if span > 0 else 0.0
        return result

    def _seconds(self, x: float) -> float:
        """I secondi del brano sotto x, dentro la parte che si vede."""
        seconds = self.view_start + x / max(1, self.width()) * self._span()
        result = min(max(self.view_start, seconds), self.view_end)
        return result

    def _peak(self, first: float, last: float) -> float:
        """Il picco più alto tra i secondi first e last (tutti i picchi che cadono in una colonna di pixel)."""
        count = len(self.peaks)
        low = min(count - 1, max(0, int(first / self.total * count)))
        high = min(count, max(low + 1, int(last / self.total * count)))
        result = max(self.peaks[low:high])
        return result

    def _paint_ruler(self, painter: QPainter) -> None:
        """Le tacche dei secondi in alto, con il tempo del brano."""
        span = self._span()
        if span > 0:
            step = _tick_step(self.width() / span)
            painter.setPen(QPen(QColor(note_color()), 1))
            metrics = painter.fontMetrics()
            moment = math.ceil(self.view_start / step - 1e-6) * step
            while moment <= self.view_end:
                x = int(self._x(moment))
                painter.drawLine(x, 0, x, 5)
                painter.drawText(x + 3, metrics.ascent() + 1, _tick_label(moment, step))
                moment += step

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        if self.message:
            painter.drawText(self.rect(), Qt.AlignCenter, self.message)
        elif self.peaks and self._span() > 0:
            painter.fillRect(QRectF(self._x(self.start), 0, self._x(self.end) - self._x(self.start), self.height()),
                             SELECTION_COLOR)
            ruler = painter.fontMetrics().height() + 2
            middle = ruler + (self.height() - ruler) / 2
            room = (self.height() - ruler) / 2 - 2
            painter.setPen(QPen(WAVE_COLOR, 1))
            width = self.width()
            per_column = self._span() / max(1, width)
            column = 0
            while column < width:
                first = self.view_start + column * per_column
                half = self._peak(first, first + per_column) * room
                painter.drawLine(column, int(middle - half), column, int(middle + half))
                column += 1
            self._paint_ruler(painter)
            painter.setPen(QPen(HANDLE_COLOR, 2))
            for seconds in (self.start, self.end):
                x = int(self._x(seconds))
                painter.drawLine(x, 0, x, self.height())
            if self.cursor >= 0:
                painter.setPen(QPen(CURSOR_COLOR, 2))
                x = int(self._x(self.cursor))
                painter.drawLine(x, 0, x, self.height())
        painter.end()

    def _near_cursor(self, x: float) -> bool:
        result = self.cursor_movable and self.cursor >= 0 and abs(x - self._x(self.cursor)) <= HANDLE_GRAB
        return result

    def mousePressEvent(self, event) -> None:
        if self.peaks and event.button() == Qt.LeftButton:
            x = event.position().x()
            if self._near_cursor(x):                # prima la riga rossa: in pausa è quella che si sposta
                self._drag = "cursor"
            elif abs(x - self._x(self.start)) <= HANDLE_GRAB:
                self._drag = "start"
            elif abs(x - self._x(self.end)) <= HANDLE_GRAB:
                self._drag = "end"
            else:
                self._drag = "new"
                self._anchor = self._seconds(x)

    def mouseMoveEvent(self, event) -> None:
        x = event.position().x()
        near = self.peaks and (abs(x - self._x(self.start)) <= HANDLE_GRAB or abs(x - self._x(self.end)) <= HANDLE_GRAB
                               or self._near_cursor(x))
        self.setCursor(Qt.SizeHorCursor if near or self._drag in ("cursor", "start", "end") else Qt.ArrowCursor)
        if self._drag == "cursor":
            # non prima dell'inizio e non oltre la fine del pezzo
            self.cursor_moved.emit(min(max(self._seconds(x), self.start), self.end))
        elif self._drag:
            seconds = self._seconds(x)
            if self._drag == "start":
                start, end = seconds, self.end
            elif self._drag == "end":
                start, end = self.start, seconds
            else:
                start, end = min(self._anchor, seconds), max(self._anchor, seconds)
            if end - start >= 0.1:
                self.selection_changed.emit(start, end)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag == "new" and abs(self._seconds(event.position().x()) - self._anchor) < 0.1:
            # un clic senza trascinare: il pezzo parte da qui, con la stessa lunghezza
            length = self.end - self.start
            self.selection_changed.emit(self._anchor, self._anchor + length)
        self._drag = ""
        self._fit_view()             # con lo zoom: la vista si rifà sul pezzo nuovo
        self.update()


class RingtoneDialog(QDialog):
    """source: il file del brano (del PC, o una copia temporanea di quello dell'iPhone); title: il nome proposto;
    folder: la cartella delle suonerie. Dopo exec(), created è il file creato (o None) e send dice se metterlo in
    attesa per l'iPhone."""

    def __init__(self, parent, ffmpeg: Path, source: Path, title: str, folder: Path, label: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Crea una suoneria"))
        self.resize(860, 540)
        self._ffmpeg = ffmpeg
        self._source = source
        self._folder = folder
        self._reopened = source.suffix.lower() == ringtones.RINGTONE_SUFFIX
        self.created = None
        self.send = False
        self._updating = False
        self._clock = QElapsedTimer()
        self._play_start = 0.0       # dove è partito l'ascolto (secondi del brano)
        self._state = STOPPED
        self._position = 0.0         # la riga rossa (secondi del brano), in pausa e mentre suona
        self._showing_position = False  # il programma scrive Posizione: non è l'utente che la cambia
        self._ringtone_values = None  # com'era la suoneria prima di passare ad Avviso (_set_alert)
        self._tick = QTimer(self)
        self._tick.setInterval(TICK_MS)
        self._tick.timeout.connect(self._advance)
        self._player = Player(self._playing, self._finished, self._play_failed)

        heading = QLabel(f"<b>{label or source.name}</b>")
        heading.setWordWrap(True)
        if self._reopened:
            intro = QLabel(tr(f"Accorcia la suoneria o cambiane il volume (al massimo {ringtones.MAX_SECONDS:g} "
                              "secondi): trascina sulla forma d'onda, sposta i bordi o scrivi inizio e fine. Questa "
                              "suoneria non cambia: quella nuova è un altro file nella cartella delle suonerie (se la "
                              "vecchia non ti serve più: tasto destro → Sposta nel cestino)."))
        else:
            intro = QLabel(tr(f"Scegli il pezzo (al massimo {ringtones.MAX_SECONDS:g} secondi): trascina sulla "
                              "forma d'onda, sposta i bordi o scrivi inizio e fine. Il brano non cambia: la suoneria "
                              "è un file nuovo nella cartella delle suonerie."))
        intro.setWordWrap(True)
        self._wave = WaveformView()
        self._wave.selection_changed.connect(self._dragged)
        self._wave.cursor_moved.connect(self._cursor_dragged)
        self._start = self._spin()
        self._end = self._spin()
        self._start.valueChanged.connect(lambda _value: self._typed(True))
        self._end.valueChanged.connect(lambda _value: self._typed(False))
        self._length = QLabel()
        # Suoneria / Avviso: un interruttore vero, la levetta dalla parte della scelta (il suo nome in grassetto)
        self._mode_switch = SideSwitch(tr("Suoneria"), tr(f"Avviso ({ringtones.ALERT_SECONDS:g} s)"))
        ringtone_help = tr("Una suoneria per le chiamate. Tornando qui da Avviso, il pezzo riprende la sua lunghezza da "
                           "dove inizia ora, e dissolvenze e volume crescente tornano come li avevi; dal nome si toglie "
                           "\"Avviso - \"")
        alert_help = tr(f"Un pezzo di {ringtones.ALERT_SECONDS:g} secondi da dove inizia ora, con una dissolvenza corta "
                        "alla fine, e il nome comincia con \"Avviso - \": un suono per messaggi, email, calendario o "
                        "promemoria. Sull'iPhone le suonerie si scelgono anche lì (Impostazioni → Suoni e feedback "
                        "aptico) e si distinguono solo dal nome. Poi si può ancora cambiare tutto")
        self._mode_switch.setToolTip(f"{tr('Suoneria')}: {ringtone_help}\n\n"
                                     f"{tr(f'Avviso ({ringtones.ALERT_SECONDS:g} s)')}: {alert_help}")
        self._mode_switch.setEnabled(False)
        self._mode_switch.changed.connect(self._set_alert)
        # una suoneria riaperta con il nome "Avviso - …" si apre su Avviso
        self._alert_on = self._reopened and self._has_alert_prefix(title)
        self._show_mode()
        self._fade_in = QCheckBox("Dissolvenza all'inizio")
        self._fade_in_seconds = self._fade_spin(0.5)
        self._fade_out = QCheckBox("Dissolvenza alla fine")
        self._fade_out.setChecked(True)
        self._fade_out_seconds = self._fade_spin(2.0)
        self._normalize = QCheckBox("Normalizza")
        self._normalize.setToolTip(tr(f"Alza il pezzo se è registrato piano (fino a {ringtones.MAX_BOOST:g} dB in "
                                      "più); un pezzo già forte resta com'è"))
        self._gain = self._number(-12, 12, 0, " dB", 1)
        self._gain.setToolTip(tr("Alza o abbassa il volume; alzando, un limitatore evita che i picchi distorcano"))
        self._rise = QCheckBox("Volume crescente: parte dal")
        self._rise.setToolTip(tr("La suoneria parte piano e cresce fino al volume pieno (l'iPhone non lo fa da "
                                 "solo)"))
        self._rise_from = self._number(5, 90, 30, " %", 5)
        self._rise_seconds = self._number(1, ringtones.MAX_SECONDS, 20, " s", 1)
        self._steps = QCheckBox("a gradini ogni")
        self._steps.setChecked(True)
        self._rise_step = self._number(1, 20, 5, " s", 1)
        self._rise_text = QLabel()
        self._rise_text.setStyleSheet(f"color: {note_color()}")
        self._rise_text.setWordWrap(True)
        for box in (self._rise, self._steps):
            box.toggled.connect(lambda _on: self._show_rise())
        for spin in (self._rise_from, self._rise_seconds, self._rise_step):
            spin.valueChanged.connect(lambda _value: self._show_rise())
        self._name = QLineEdit(title)
        self._name.setToolTip(tr("Il nome che vedrai nell'elenco delle suonerie dell'iPhone (e del file sul PC)"))
        self._send = QCheckBox("Mettila anche in attesa per l'iPhone (Invia come suoneria, parte con Applica)")
        # l'ascolto, come un lettore: Play (verde) che mentre suona diventa Pause (giallo), Stop rosso solo quando c'è
        # qualcosa da fermare; Posizione è la riga rossa. Le icone sono disegnate (icons.py): si spengono in grigio con
        # il pulsante. Larghezza fissa: cambiando la scritta i pulsanti non si spostano
        self._play = QPushButton()
        self._play.setIcon(icon("play", "white"))
        self._stop = QPushButton(tr("Stop"))
        self._stop.setToolTip(tr("Ferma l'ascolto e torna all'inizio del pezzo"))
        set_role(self._stop, "danger")
        self._stop.setIcon(icon("stop", "white"))
        _steady_width([self._play, self._stop], [tr("Play"), tr("Pause"), tr("Stop")])
        # lo zoom: il pezzo con ZOOM_MARGIN secondi prima e dopo, per scegliere inizio e fine al decimo di secondo
        self._zoom = QPushButton(tr(f"Zoom ±{ZOOM_MARGIN:g} s"))
        self._zoom.setCheckable(True)
        self._zoom.setEnabled(False)
        self._zoom.setToolTip(tr(f"Ingrandisce la forma d'onda: si vede solo il pezzo, con {ZOOM_MARGIN:g} secondi "
                                 "prima e dopo, per scegliere inizio e fine con precisione. Trascinando un bordo fino al "
                                 "margine, quando lo lasci la vista si allarga di nuovo. Premuto di nuovo: tutto il "
                                 "brano"))
        self._zoom.toggled.connect(self._zoom_toggled)
        self._show_zoom()
        _steady_width([self._zoom], [self._zoom.text()])
        self._position_spin = QDoubleSpinBox()
        self._position_spin.setDecimals(1)
        self._position_spin.setSingleStep(0.1)
        self._position_spin.setSuffix(" s")
        self._position_spin.setRange(0.0, 0.0)
        self._position_spin.setToolTip(tr("Dove è arrivato l'ascolto, in secondi dall'inizio del brano (come Inizio e "
                                          "Fine). In pausa si cambia, al decimo di secondo, dentro il pezzo"))
        self._position_spin.valueChanged.connect(self._position_typed)
        self._position_text = QLabel()
        self._position_text.setStyleSheet(f"color: {note_color()}")
        self._use_start = QPushButton(tr("Usa come inizio"))
        self._use_start.setToolTip(tr("Il pezzo comincia dalla riga rossa"))
        self._use_end = QPushButton(tr("Usa come fine"))
        self._use_end.setToolTip(tr("Il pezzo finisce alla riga rossa"))
        self._play.clicked.connect(self._play_clicked)
        self._stop.clicked.connect(self._stop_clicked)
        self._use_start.clicked.connect(lambda: self._use_position(True))
        self._use_end.clicked.connect(lambda: self._use_position(False))
        self._space = QShortcut(QKeySequence(Qt.Key_Space), self)
        self._space.activated.connect(self._space_pressed)
        self._player_controls = [self._play, self._stop, self._position_spin,
                                 self._use_start, self._use_end]
        if not Player.available():
            self._play.setToolTip(tr("L'ascolto c'è solo su Windows"))
        where = QLabel(tr(f"Cartella delle suonerie: {folder}"))
        where.setStyleSheet(f"color: {note_color()}")
        where.setWordWrap(True)

        times = QHBoxLayout()
        times.addWidget(QLabel("Inizio"))
        times.addWidget(self._start)
        times.addWidget(QLabel("Fine"))
        times.addWidget(self._end)
        times.addWidget(self._length, 1)
        times.addWidget(self._zoom)
        times.addSpacing(16)
        times.addWidget(self._mode_switch)
        listen = QHBoxLayout()
        for button in (self._play, self._stop):
            listen.addWidget(button)
        listen.addSpacing(16)
        listen.addWidget(QLabel("Posizione"))
        listen.addWidget(self._position_spin)
        listen.addWidget(self._position_text, 1)
        listen.addWidget(self._use_start)
        listen.addWidget(self._use_end)
        fades = QHBoxLayout()
        fades.addWidget(self._fade_in)
        fades.addWidget(self._fade_in_seconds)
        fades.addSpacing(20)
        fades.addWidget(self._fade_out)
        fades.addWidget(self._fade_out_seconds)
        fades.addStretch(1)
        volume = QHBoxLayout()
        volume.addWidget(self._normalize)
        volume.addSpacing(20)
        volume.addWidget(QLabel("Volume"))
        volume.addWidget(self._gain)
        volume.addStretch(1)
        rise = QHBoxLayout()
        rise.addWidget(self._rise)
        rise.addWidget(self._rise_from)
        rise.addWidget(QLabel("e arriva al 100% dopo"))
        rise.addWidget(self._rise_seconds)
        rise.addSpacing(10)
        rise.addWidget(self._steps)
        rise.addWidget(self._rise_step)
        rise.addStretch(1)
        form = QFormLayout()
        form.addRow("Nome della suoneria", self._name)
        self._buttons = QDialogButtonBox()
        self._create = self._buttons.addButton("Crea la suoneria", QDialogButtonBox.AcceptRole)
        self._create.setProperty("role", "go")
        self._create.setEnabled(False)
        self._buttons.addButton("Annulla", QDialogButtonBox.RejectRole)
        self._buttons.accepted.connect(self._make)
        self._buttons.rejected.connect(self.reject)
        self._making = None          # il lavoro di ffmpeg che crea la suoneria, mentre gira
        self._busy_bar = QProgressBar()
        self._busy_bar.setRange(0, 0)
        self._busy_bar.setMaximumWidth(160)
        self._busy_text = QLabel(tr("Creo la suoneria con ffmpeg, attendi…"))
        self._busy_text.setStyleSheet("font-weight: 600")
        bottom = QHBoxLayout()
        bottom.addWidget(self._busy_text)
        bottom.addWidget(self._busy_bar)
        bottom.addStretch(1)
        bottom.addWidget(self._buttons)
        self._busy_text.setVisible(False)
        self._busy_bar.setVisible(False)
        # quello che si spegne mentre ffmpeg crea la suoneria: i valori sono già presi, cambiarli non servirebbe
        self._inputs = [self._wave, self._start, self._end, self._zoom, self._mode_switch, self._fade_in,
                        self._fade_in_seconds, self._fade_out, self._fade_out_seconds, self._normalize, self._gain,
                        self._rise, self._rise_from, self._rise_seconds, self._steps, self._rise_step, self._name,
                        self._send, self._buttons] + self._player_controls
        # cambiare il suono mentre suona mette in pausa lì: Play fa sentire subito la differenza
        for box in (self._fade_in, self._fade_out, self._normalize, self._rise, self._steps):
            box.toggled.connect(lambda _on: self._interrupt())
        for spin in (self._fade_in_seconds, self._fade_out_seconds, self._gain, self._rise_from, self._rise_seconds,
                     self._rise_step):
            spin.valueChanged.connect(lambda _value: self._interrupt())
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(intro)
        layout.addWidget(self._wave, 1)
        layout.addLayout(times)
        layout.addLayout(listen)
        layout.addLayout(fades)
        layout.addLayout(volume)
        layout.addLayout(rise)
        layout.addWidget(self._rise_text)
        layout.addLayout(form)
        layout.addWidget(self._send)
        layout.addWidget(where)
        layout.addLayout(bottom)
        # la suoneria di serie, per tornarci da una suoneria riaperta come Avviso
        self._ringtone_defaults = self._ringtone_snapshot(ringtones.DEFAULT_SECONDS)
        self._show_rise()
        self._show_state()
        self._load()

    @staticmethod
    def _spin() -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setDecimals(1)
        spin.setSingleStep(0.5)
        spin.setSuffix(" s")
        spin.setRange(0.0, 0.0)
        return spin

    @staticmethod
    def _number(low: float, high: float, value: float, suffix: str, step: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setDecimals(0)
        spin.setSingleStep(step)
        spin.setRange(low, high)
        spin.setSuffix(suffix)
        spin.setValue(value)
        return spin

    @staticmethod
    def _fade_spin(value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setDecimals(1)
        spin.setSingleStep(0.5)
        spin.setRange(0.1, 10.0)
        spin.setSuffix(" s")
        spin.setValue(value)
        return spin

    def _load(self) -> None:
        ffmpeg = self._ffmpeg
        source = self._source

        def work(_progress, _cancel, emit):
            emit(ringtones.waveform(ffmpeg, source))

        self._job = BackgroundJob(work)
        self._job.item.connect(self._loaded)
        self._job.failed.connect(self._load_failed)
        self._job.start()

    def _loaded(self, value) -> None:
        total, peaks = value
        self._wave.set_audio(total, peaks)
        for spin in (self._start, self._end):
            spin.setRange(0.0, round(total, 1))
        # una suoneria riaperta: tutta (si accorcia da lì); un brano: i primi DEFAULT_SECONDS
        proposed = total if self._reopened else ringtones.DEFAULT_SECONDS
        start, end = ringtones.clamp_selection(0.0, proposed, total)
        self._set_selection(start, end)
        self._create.setEnabled(True)
        self._zoom.setEnabled(True)
        self._show_mode()
        self._show_state()

    def _load_failed(self, message: str) -> None:
        self._wave.message = tr("Il brano non si legge")
        self._wave.update()
        QMessageBox.warning(self, tr("Crea una suoneria"), message)

    def _set_selection(self, start: float, end: float) -> None:
        """Il pezzo scelto, in tutti i campi; mentre suona l'ascolto va in pausa lì, e la riga rossa resta dentro il
        pezzo nuovo."""
        self._interrupt()
        start, end = ringtones.clamp_selection(start, end, self._wave.total)
        self._updating = True
        self._start.setValue(start)
        self._end.setValue(end)
        self._updating = False
        self._wave.set_selection(start, end)
        self._length.setText(tr(f"Durata: {end - start:.1f} s (da {_format_seconds(start)} a "
                                f"{_format_seconds(end)})"))
        self._show_rise()
        self._show_position(self._position)

    def _dragged(self, start: float, end: float) -> None:
        self._set_selection(start, end)

    def _typed(self, start_changed: bool) -> None:
        if not self._updating and self._wave.total:
            start = self._start.value()
            end = self._end.value()
            if start_changed and end - start > ringtones.MAX_SECONDS:
                end = start + ringtones.MAX_SECONDS       # si sposta la fine: l'inizio è quello scritto
            elif not start_changed and end - start > ringtones.MAX_SECONDS:
                start = end - ringtones.MAX_SECONDS
            self._set_selection(start, end)

    @staticmethod
    def _has_alert_prefix(name: str) -> bool:
        result = name.strip().casefold().startswith(tr("Avviso - ").rstrip(" -").casefold())
        return result

    def _ringtone_snapshot(self, length: float) -> tuple:
        """Com'è la suoneria (per tornarci da Avviso): lunghezza del pezzo, dissolvenze, volume crescente."""
        result = (length, self._fade_in.isChecked(), self._fade_in_seconds.value(), self._fade_out.isChecked(),
                  self._fade_out_seconds.value(), self._rise.isChecked())
        return result

    def _set_alert(self, alert: bool) -> None:
        """L'interruttore Suoneria / Avviso. Avviso: ALERT_SECONDS da dove inizia il pezzo, niente dissolvenza
        all'inizio né volume crescente, una dissolvenza corta alla fine, il nome con "Avviso - " davanti (sull'iPhone
        si distingue dalle suonerie solo dal nome); com'era la suoneria si ricorda. Suoneria: da dove inizia ora, la
        lunghezza, le dissolvenze e il volume crescente di prima (o quelli di serie), il nome senza "Avviso - ". Poi
        si può ancora cambiare tutto."""
        name = self._name.text().strip()
        if alert and not self._alert_on:
            self._ringtone_values = self._ringtone_snapshot(self._end.value() - self._start.value())
            self._alert_on = True
            if not self._has_alert_prefix(name):
                self._name.setText(tr("Avviso - ") + name)
            start, end = ringtones.alert_selection(self._start.value(), self._wave.total)
            self._set_selection(start, end)
            self._fade_in.setChecked(False)
            self._fade_out.setChecked(True)
            self._fade_out_seconds.setValue(ringtones.ALERT_FADE_OUT)
            self._rise.setChecked(False)
        elif not alert and self._alert_on:
            values = self._ringtone_values or self._ringtone_defaults
            self._ringtone_values = None
            self._alert_on = False
            length, fade_in, fade_in_seconds, fade_out, fade_out_seconds, rise = values
            if self._has_alert_prefix(name):
                bare = name[len(tr("Avviso - ").rstrip(" -")):].lstrip(" -")
                self._name.setText(bare or name)
            start = self._start.value()
            self._set_selection(start, start + length)
            self._fade_in.setChecked(fade_in)
            self._fade_in_seconds.setValue(fade_in_seconds)
            self._fade_out.setChecked(fade_out)
            self._fade_out_seconds.setValue(fade_out_seconds)
            self._rise.setChecked(rise)
        self._show_mode()

    def _show_mode(self) -> None:
        """L'interruttore com'è (la levetta dalla parte della scelta); attivo quando il brano è letto."""
        self._mode_switch.set_right(self._alert_on)
        self._mode_switch.setEnabled(self._wave.total > 0)

    def _effects(self) -> ringtones.Effects:
        """Dissolvenze, volume e volume crescente come sono scelti nella finestra."""
        rising = self._rise.isChecked()
        result = ringtones.Effects(
            fade_in=self._fade_in_seconds.value() if self._fade_in.isChecked() else 0.0,
            fade_out=self._fade_out_seconds.value() if self._fade_out.isChecked() else 0.0,
            normalize=self._normalize.isChecked(),
            gain_db=self._gain.value(),
            rise_from=self._rise_from.value(),
            rise_seconds=self._rise_seconds.value() if rising else 0.0,
            rise_step=self._rise_step.value() if self._steps.isChecked() else 0.0)
        return result

    def _show_rise(self) -> None:
        """I campi del volume crescente attivi solo con la casella; sotto, i gradini a parole."""
        rising = self._rise.isChecked()
        for widget in (self._rise_from, self._rise_seconds, self._steps):
            widget.setEnabled(rising)
        self._rise_step.setEnabled(rising and self._steps.isChecked())
        text = ""
        if rising:
            levels = ringtones.rise_levels(self._effects())
            parts = []
            for moment, level in levels:
                parts.append(f"{level}% a {moment:g} s")
            text = tr("Volume: ") + " → ".join(parts)
            length = self._end.value() - self._start.value()
            if 0 < length < self._rise_seconds.value():
                text += tr(f". Il pezzo dura {length:.1f} s: finisce prima di arrivare al 100%.")
        self._rise_text.setText(text)
        self._rise_text.setVisible(bool(text))

    # --- l'ascolto: fermo, preparo (ffmpeg), suona, pausa; _position è la riga rossa, in secondi del brano ---

    def _current(self) -> float:
        """Dove è arrivato l'ascolto: mentre suona, dall'orologio; altrimenti la riga rossa."""
        result = self._position
        if self._state == PLAYING:
            result = self._play_start + self._clock.elapsed() / 1000
        return result

    def _show_position(self, seconds: float) -> None:
        """La riga rossa a seconds (dentro il pezzo): sulla forma d'onda, nel campo Posizione e a parole."""
        start = self._start.value()
        end = self._end.value()
        self._position = min(max(seconds, start), end)
        self._showing_position = True
        self._position_spin.setRange(start, end)
        self._position_spin.setValue(self._position)
        self._showing_position = False
        self._position_text.setText(tr(f"{_format_seconds(self._position)} · {self._position - start:.1f} s nel "
                                       "pezzo"))
        self._wave.cursor = self._position if self._state != STOPPED else -1.0
        self._wave.update()

    def _show_state(self) -> None:
        """I pulsanti dell'ascolto come lo stato, come un lettore: Play verde da fermi e in pausa (in pausa riparte
        dalla riga rossa), Pause giallo mentre suona; Stop rosso solo quando c'è qualcosa da fermare, altrimenti
        grigio e spento. Posizione si cambia solo da fermi o in pausa, e in pausa la riga rossa si trascina."""
        ready = self._wave.total > 0 and Player.available()
        state = self._state
        moving = state in (PLAYING, LOADING)
        if moving:
            self._play.setText(tr("Pause"))
            self._play.setIcon(icon("pause", PAUSE_TEXT))
            set_role(self._play, "pause")
            self._play.setToolTip(tr("Ferma l'ascolto dove sei: la riga rossa resta lì e si può spostare (Posizione, "
                                     "o trascinandola), poi Play riparte da lì. Barra spaziatrice: Play / Pause"))
        else:
            self._play.setText(tr("Play"))
            self._play.setIcon(icon("play", "white"))
            set_role(self._play, "go")
            if state == PAUSED:
                self._play.setToolTip(tr("Riparte dalla riga rossa. Barra spaziatrice: Play / Pause"))
            elif Player.available():
                self._play.setToolTip(tr("Ascolta il pezzo dall'inizio, con dissolvenze e volume come sono scelti. "
                                         "Barra spaziatrice: Play / Pause"))
        self._play.setEnabled(ready)
        self._stop.setEnabled(ready and state != STOPPED)
        self._position_spin.setEnabled(ready)
        self._position_spin.setReadOnly(moving)
        self._use_start.setEnabled(ready and state in (PLAYING, PAUSED))
        self._use_end.setEnabled(ready and state in (PLAYING, PAUSED))
        self._wave.cursor_movable = state == PAUSED
        self._wave.cursor = self._position if state != STOPPED else -1.0
        self._wave.update()

    def _halt(self, state: int, position: float) -> None:
        """Ferma il suono e passa a state (pausa o fermo) con la riga rossa a position."""
        self._player.stop()
        self._tick.stop()
        self._state = state
        self._show_position(position)
        self._show_state()

    def _interrupt(self) -> None:
        """Si cambia il pezzo o il suono: se suona (o ffmpeg lo prepara) va in pausa lì."""
        if self._state in (PLAYING, LOADING):
            self._halt(PAUSED, self._current())

    def _space_pressed(self) -> None:
        if self._play.isEnabled():
            self._play_clicked()

    def _play_clicked(self) -> None:
        """Play / Pause. Play: da fermo dall'inizio del pezzo, in pausa dalla riga rossa (alla fine del pezzo: da
        capo); Pause: mentre suona (o ffmpeg lo prepara) si ferma lì."""
        if self._state in (PLAYING, LOADING):
            self._halt(PAUSED, self._current())
        else:
            start = self._start.value()
            end = self._end.value()
            position = self._position if self._state == PAUSED else start
            if position >= end - TICK_MS / 1000:
                position = start
            self._state = LOADING
            self._show_position(position)
            self._show_state()
            self._player.play(self._ffmpeg, self._source, start, end, self._effects(), position - start)

    def _playing(self, offset: float) -> None:
        self._play_start = self._start.value() + offset
        self._clock.start()
        self._tick.start()
        self._state = PLAYING
        self._show_state()

    def _advance(self) -> None:
        self._show_position(self._current())

    def _stop_clicked(self) -> None:
        self._halt(STOPPED, self._start.value())

    def _finished(self) -> None:
        self._halt(STOPPED, self._start.value())

    def _position_typed(self, value: float) -> None:
        """Posizione scritta o cambiata con le frecce, da fermi o in pausa: la riga rossa va lì (in pausa)."""
        if not self._showing_position and self._state in (STOPPED, PAUSED):
            self._state = PAUSED
            self._show_position(value)
            self._show_state()

    def _cursor_dragged(self, seconds: float) -> None:
        if self._state == PAUSED:
            self._show_position(seconds)

    def _zoom_toggled(self, zoomed: bool) -> None:
        self._wave.set_zoom(zoomed)
        self._show_zoom()

    def _show_zoom(self) -> None:
        """Zoom premuto: blu pieno con l'icona bianca."""
        self._zoom.setIcon(icon("zoom", "white" if self._zoom.isChecked() else ICON_COLOR))

    def _use_position(self, as_start: bool) -> None:
        """Usa come inizio / Usa come fine: il pezzo comincia o finisce alla riga rossa (l'ascolto va in pausa)."""
        position = self._current()
        if as_start:
            self._set_selection(position, self._end.value())
        else:
            self._set_selection(self._start.value(), position)

    def _play_failed(self, message: str) -> None:
        self._halt(STOPPED, self._start.value())
        QMessageBox.warning(self, tr("Ascolta il pezzo"), message)

    def _make(self) -> None:
        """ffmpeg crea la suoneria in sottofondo (con Normalizza passa due volte sul pezzo: qualche secondo): la
        finestra intanto risponde, dice di attendere e non si può premere di nuovo Crea la suoneria."""
        name = self._name.text().strip()
        if not name:
            QMessageBox.information(self, tr("Crea una suoneria"), tr("Scrivi il nome della suoneria."))
        elif self._making is None:
            self._halt(STOPPED, self._start.value())
            ffmpeg = self._ffmpeg
            source = self._source
            folder = self._folder
            start = self._start.value()
            end = self._end.value()
            effects = self._effects()

            def work(_progress, _cancel, emit):
                try:
                    value = (ringtones.create_ringtone(ffmpeg, source, folder, start, end, effects, name), "")
                except (ringtones.RingtoneError, OSError) as exc:
                    value = (None, str(exc))
                emit(value)

            self._set_making(True)
            job = BackgroundJob(work)
            job.item.connect(self._made)
            job.failed.connect(lambda message: self._made((None, message)))
            self._making = job
            job.start()

    def _set_making(self, making: bool) -> None:
        if making:
            self._enabled_before = {}
            for widget in self._inputs:
                self._enabled_before[widget] = widget.isEnabled()
                widget.setEnabled(False)
            self._create.setText(tr("Creazione in corso…"))
            self.setCursor(Qt.BusyCursor)
        else:
            for widget in self._inputs:
                widget.setEnabled(self._enabled_before.get(widget, True))
            self._create.setText(tr("Crea la suoneria"))
            self.unsetCursor()
        self._busy_text.setVisible(making)
        self._busy_bar.setVisible(making)

    def _made(self, value) -> None:
        created, message = value
        self._making = None
        self._set_making(False)
        if created is not None:
            self.created = created
            self.send = self._send.isChecked()
            self.accept()
        else:
            QMessageBox.warning(self, tr("Crea una suoneria"), message)

    def reject(self) -> None:
        """Esc o la ✕ mentre ffmpeg scrive la suoneria: si aspetta (il file sarebbe a metà, o creato senza dirlo)."""
        if self._making is None:
            super().reject()

    def done(self, code: int) -> None:
        self._tick.stop()
        self._player.close()
        if getattr(self, "_job", None) is not None:
            self._job.cancel()
        super().done(code)
