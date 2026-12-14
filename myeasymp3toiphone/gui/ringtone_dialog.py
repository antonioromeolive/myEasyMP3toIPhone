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
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .. import ringtones
from ..i18n import tr
from .worker import BackgroundJob
from .theme import note_color

log = logging.getLogger(__name__)

WAVE_COLOR = QColor(70, 130, 220)
SELECTION_COLOR = QColor(40, 110, 230, 60)
HANDLE_COLOR = QColor(40, 110, 230)
CURSOR_COLOR = QColor(220, 60, 60)
HANDLE_GRAB = 6          # pixel: quanto vicino a un bordo del pezzo si prende il bordo
TICK_MS = 40


def _format_seconds(value: float) -> str:
    whole = int(value)
    result = f"{whole // 60}:{whole % 60:02d}.{int(round((value - whole) * 10)) % 10}"
    return result


class Player:
    """L'ascolto: un WAV temporaneo (ringtones.make_preview, in sottofondo) suonato da winsound. on_started(secondi)
    quando parte, on_stopped() quando finisce o si ferma, on_error(messaggio)."""

    def __init__(self, on_started, on_stopped, on_error) -> None:
        self._on_started = on_started
        self._on_stopped = on_stopped
        self._on_error = on_error
        self._file = None
        self._job = None
        self._generation = 0         # cresce a ogni ascolto o Ferma: un WAV pronto troppo tardi non suona
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.stop)

    @staticmethod
    def available() -> bool:
        try:
            import winsound  # noqa: F401 - solo per sapere se c'è (Windows)
            result = True
        except ImportError:
            result = False
        return result

    def play(self, ffmpeg: Path, source: Path, start: float, end: float, effects: ringtones.Effects = None) -> None:
        self.stop()
        self._generation += 1
        generation = self._generation
        sound = effects if effects is not None else ringtones.Effects()

        def work(_progress, _cancel, emit):
            emit(ringtones.make_preview(ffmpeg, source, start, end, sound))

        job = BackgroundJob(work)
        job.item.connect(lambda path: self._ready(Path(path), end - start, generation))
        job.failed.connect(self._on_error)
        self._job = job
        job.start()

    def _ready(self, path: Path, seconds: float, generation: int) -> None:
        import winsound
        if generation != self._generation:
            path.unlink(missing_ok=True)         # fermato (o chiuso) mentre ffmpeg lo preparava
        else:
            self._cleanup()
            self._file = path
            try:
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
                self._timer.start(int(seconds * 1000) + 200)
                self._on_started(seconds)
            except RuntimeError as exc:
                self._on_error(str(exc))

    def stop(self) -> None:
        self._generation += 1
        self._timer.stop()
        if self._file is not None:
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except (ImportError, RuntimeError):
                pass
            self._cleanup()
            self._on_stopped()

    def _cleanup(self) -> None:
        if self._file is not None:
            try:
                self._file.unlink(missing_ok=True)
            except OSError:
                pass        # winsound lo tiene ancora aperto: resta nella cartella temporanea
            self._file = None


class WaveformView(QWidget):
    """La forma d'onda con il pezzo scelto: un clic e un trascinamento scelgono il pezzo, i bordi si spostano."""

    selection_changed = Signal(float, float)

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
        self._drag = ""              # "start", "end" o "new"
        self._anchor = 0.0
        self.message = tr("Lettura del brano…")

    def set_audio(self, total: float, peaks: list) -> None:
        self.total = total
        self.peaks = list(peaks)
        self.message = ""
        self.update()

    def set_selection(self, start: float, end: float) -> None:
        self.start = start
        self.end = end
        self.update()

    def _x(self, seconds: float) -> float:
        result = seconds / self.total * self.width() if self.total else 0.0
        return result

    def _seconds(self, x: float) -> float:
        result = min(max(0.0, x / max(1, self.width()) * self.total), self.total)
        return result

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().base())
        if self.message:
            painter.drawText(self.rect(), Qt.AlignCenter, self.message)
        elif self.peaks:
            painter.fillRect(QRectF(self._x(self.start), 0, self._x(self.end) - self._x(self.start), self.height()),
                             SELECTION_COLOR)
            middle = self.height() / 2
            painter.setPen(QPen(WAVE_COLOR, 1))
            width = self.width()
            count = len(self.peaks)
            column = 0
            while column < width:
                peak = self.peaks[min(count - 1, column * count // max(1, width))]
                half = peak * (middle - 2)
                painter.drawLine(column, int(middle - half), column, int(middle + half))
                column += 1
            painter.setPen(QPen(HANDLE_COLOR, 2))
            for seconds in (self.start, self.end):
                x = int(self._x(seconds))
                painter.drawLine(x, 0, x, self.height())
            if self.cursor >= 0:
                painter.setPen(QPen(CURSOR_COLOR, 2))
                x = int(self._x(self.cursor))
                painter.drawLine(x, 0, x, self.height())
        painter.end()

    def mousePressEvent(self, event) -> None:
        if self.peaks and event.button() == Qt.LeftButton:
            x = event.position().x()
            if abs(x - self._x(self.start)) <= HANDLE_GRAB:
                self._drag = "start"
            elif abs(x - self._x(self.end)) <= HANDLE_GRAB:
                self._drag = "end"
            else:
                self._drag = "new"
                self._anchor = self._seconds(x)

    def mouseMoveEvent(self, event) -> None:
        x = event.position().x()
        near = self.peaks and (abs(x - self._x(self.start)) <= HANDLE_GRAB or abs(x - self._x(self.end)) <= HANDLE_GRAB)
        self.setCursor(Qt.SizeHorCursor if near or self._drag in ("start", "end") else Qt.ArrowCursor)
        if self._drag:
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


class RingtoneDialog(QDialog):
    """source: il file del brano (del PC, o una copia temporanea di quello dell'iPhone); title: il nome proposto;
    folder: la cartella delle suonerie. Dopo exec(), created è il file creato (o None) e send dice se metterlo in
    attesa per l'iPhone."""

    def __init__(self, parent, ffmpeg: Path, source: Path, title: str, folder: Path, label: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Crea una suoneria"))
        self.resize(860, 480)
        self._ffmpeg = ffmpeg
        self._source = source
        self._folder = folder
        self._reopened = source.suffix.lower() == ringtones.RINGTONE_SUFFIX
        self.created = None
        self.send = False
        self._updating = False
        self._clock = QElapsedTimer()
        self._play_start = 0.0
        self._tick = QTimer(self)
        self._tick.setInterval(TICK_MS)
        self._tick.timeout.connect(self._advance)
        self._player = Player(self._playing, self._stopped, self._play_failed)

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
        self._start = self._spin()
        self._end = self._spin()
        self._start.valueChanged.connect(lambda _value: self._typed(True))
        self._end.valueChanged.connect(lambda _value: self._typed(False))
        self._length = QLabel()
        self._alert = QPushButton(tr(f"Avviso breve ({ringtones.ALERT_SECONDS:g} s)"))
        self._alert.setToolTip(tr(f"Un pezzo di {ringtones.ALERT_SECONDS:g} secondi da dove inizia ora, con una "
                                  "dissolvenza corta alla fine, e il nome comincia con \"Avviso - \": un suono per "
                                  "messaggi, email, calendario o promemoria. Sull'iPhone le suonerie si scelgono anche "
                                  "lì (Impostazioni → Suoni e feedback aptico) e si distinguono solo dal nome"))
        self._alert.clicked.connect(self._short_alert)
        self._alert.setEnabled(False)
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
        self._play = QPushButton("Ascolta il pezzo")
        self._play.clicked.connect(self._toggle_play)
        self._play.setEnabled(False)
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
        times.addWidget(self._alert)
        times.addWidget(self._play)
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
        self._inputs = [self._wave, self._start, self._end, self._alert, self._play, self._fade_in, self._fade_in_seconds,
                        self._fade_out, self._fade_out_seconds, self._normalize, self._gain, self._rise,
                        self._rise_from, self._rise_seconds, self._steps, self._rise_step, self._name, self._send,
                        self._buttons]
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(intro)
        layout.addWidget(self._wave, 1)
        layout.addLayout(times)
        layout.addLayout(fades)
        layout.addLayout(volume)
        layout.addLayout(rise)
        layout.addWidget(self._rise_text)
        layout.addLayout(form)
        layout.addWidget(self._send)
        layout.addWidget(where)
        layout.addLayout(bottom)
        self._show_rise()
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
        self._alert.setEnabled(True)
        self._play.setEnabled(Player.available())

    def _load_failed(self, message: str) -> None:
        self._wave.message = tr("Il brano non si legge")
        self._wave.update()
        QMessageBox.warning(self, tr("Crea una suoneria"), message)

    def _set_selection(self, start: float, end: float) -> None:
        start, end = ringtones.clamp_selection(start, end, self._wave.total)
        self._updating = True
        self._start.setValue(start)
        self._end.setValue(end)
        self._updating = False
        self._wave.set_selection(start, end)
        self._length.setText(tr(f"Durata: {end - start:.1f} s (da {_format_seconds(start)} a "
                                f"{_format_seconds(end)})"))
        self._show_rise()

    def _dragged(self, start: float, end: float) -> None:
        self._player.stop()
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

    def _short_alert(self) -> None:
        """Avviso breve: ALERT_SECONDS da dove inizia il pezzo, niente dissolvenza all'inizio né volume crescente,
        una dissolvenza corta alla fine; il nome prende il prefisso "Avviso - " (sull'iPhone si distingue dalle
        suonerie solo dal nome). Poi si può ancora spostare e cambiare tutto."""
        self._player.stop()
        prefix = tr("Avviso - ")
        name = self._name.text().strip()
        if not name.casefold().startswith(prefix.rstrip(" -").casefold()):
            self._name.setText(prefix + name)
        start, end = ringtones.alert_selection(self._start.value(), self._wave.total)
        self._set_selection(start, end)
        self._fade_in.setChecked(False)
        self._fade_out.setChecked(True)
        self._fade_out_seconds.setValue(ringtones.ALERT_FADE_OUT)
        self._rise.setChecked(False)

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

    def _toggle_play(self) -> None:
        if self._tick.isActive():
            self._player.stop()
        else:
            self._play.setEnabled(False)
            self._player.play(self._ffmpeg, self._source, self._start.value(), self._end.value(), self._effects())

    def _playing(self, _seconds: float) -> None:
        self._play_start = self._start.value()
        self._clock.start()
        self._tick.start()
        self._play.setText(tr("Ferma"))
        self._play.setEnabled(True)

    def _advance(self) -> None:
        position = self._play_start + self._clock.elapsed() / 1000
        self._wave.cursor = position if position <= self._end.value() else -1.0
        self._wave.update()

    def _stopped(self) -> None:
        self._tick.stop()
        self._wave.cursor = -1.0
        self._wave.update()
        self._play.setText(tr("Ascolta il pezzo"))
        self._play.setEnabled(True)

    def _play_failed(self, message: str) -> None:
        self._stopped()
        QMessageBox.warning(self, tr("Ascolta il pezzo"), message)

    def _make(self) -> None:
        """ffmpeg crea la suoneria in sottofondo (con Normalizza passa due volte sul pezzo: qualche secondo): la
        finestra intanto risponde, dice di attendere e non si può premere di nuovo Crea la suoneria."""
        name = self._name.text().strip()
        if not name:
            QMessageBox.information(self, tr("Crea una suoneria"), tr("Scrivi il nome della suoneria."))
        elif self._making is None:
            self._player.stop()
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
        self._player.stop()
        if getattr(self, "_job", None) is not None:
            self._job.cancel()
        super().done(code)
