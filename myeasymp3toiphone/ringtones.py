# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Le suonerie sul PC: i file .m4r (AAC, al massimo ~40 s) della cartella delle suonerie, e Crea una suoneria da un
brano con ffmpeg (che l'utente installa da sé: il programma non lo distribuisce).

Crea una suoneria scrive solo un file NUOVO nella cartella delle suonerie (ffmpeg -n: mai sopra un file che c'è): il
brano non cambia. Rinomina e Sposta nel cestino valgono solo per i .m4r della cartella delle suonerie, dopo una
conferma (la finestra)."""

from __future__ import annotations

import array
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from .library import safe_name
from .overlay import path_key

log = logging.getLogger(__name__)

RINGTONE_SUFFIX = ".m4r"
MAX_SECONDS = 39.5          # l'iPhone rifiuta una suoneria oltre i 40 s: un po' di margine per l'AAC
DEFAULT_SECONDS = 30.0      # il pezzo proposto all'apertura della finestra
ALERT_SECONDS = 4.0         # Avviso breve: il pezzo per messaggi, email, calendario, promemoria
ALERT_FADE_OUT = 0.5        # Avviso breve: la dissolvenza alla fine (quella di serie, 2 s, è metà del pezzo)
PEAK_RATE = 4000            # campioni al secondo letti per la forma d'onda (mono)
PEAKS_PER_SECOND = 50      # i picchi della forma d'onda: uno ogni 20 ms, fitti abbastanza per lo zoom
MIN_PEAKS = 1200           # un brano corto ne ha comunque tanti da riempire la finestra
AAC_BITRATE = "192k"
FFMPEG_TIMEOUT = 300
FFMPEG_MISSING = ("Per creare una suoneria serve ffmpeg, che il programma non contiene: installalo (per esempio "
                  "winget install ffmpeg) e, se non è nel PATH, scegli il file ffmpeg.exe in Impostazioni → Suonerie.")
LOUDNESS = -11.0            # LUFS: Normalizza alza fin qui i pezzi più piani (la musica recente è già intorno a -9)
MAX_BOOST = 12.0            # dB: quanto Normalizza alza al massimo
LIMIT = 0.95                # il picco massimo quando si alza il volume (alimiter: niente distorsione)
MEASURE_FORMAT = "null"     # ffmpeg: si misura senza scrivere niente
LOUDNESS_LINE = re.compile(r'"input_i"\s*:\s*"(-?[\d.]+|-inf)"')


class RingtoneError(Exception):
    """Un errore con un messaggio leggibile dall'utente (ffmpeg mancante o non riuscito, file non valido)."""


@dataclass
class Effects:
    """Come cambia il suono del pezzo. fade_in, fade_out: dissolvenze in secondi (0 = niente). normalize: alza un
    pezzo registrato piano fino a LOUDNESS (with_normalize; uno già forte resta com'è). gain_db: alza o abbassa il
    volume (oltre 0 con un limitatore, per non distorcere).
    Volume crescente (rise_seconds 0 = niente): parte al rise_from per cento e arriva al 100% dopo rise_seconds
    secondi, a gradini ogni rise_step secondi (0 = senza scatti). Le percentuali sono del volume come si sente: il
    fattore sul segnale è (p/100)², così il 50% suona circa a metà."""
    fade_in: float = 0.0
    fade_out: float = 0.0
    normalize: bool = False
    gain_db: float = 0.0
    rise_from: float = 30.0
    rise_seconds: float = 0.0
    rise_step: float = 0.0


@dataclass
class RingtoneFile:
    """Un .m4r della cartella delle suonerie: il nome (il titolo nei tag, altrimenti il nome del file) e la durata."""
    path: Path
    name: str
    duration_ms: int = 0
    size: int = 0
    error: str = ""


def find_ffmpeg(setting: str = "") -> Optional[Path]:
    """ffmpeg: il file scelto in Impostazioni (o la cartella che lo contiene), altrimenti quello nel PATH; None se
    non c'è."""
    result = None
    text = os.path.expandvars((setting or "").strip().strip('"'))
    if text:
        candidate = Path(text).expanduser()
        if candidate.is_dir():
            candidate = candidate / "ffmpeg.exe"
        if candidate.is_file():
            result = candidate
    else:
        found = shutil.which("ffmpeg")
        if found:
            result = Path(found)
    return result


def _run_ffmpeg(arguments: list, binary: bool = False, messages: bool = False):
    """ffmpeg senza finestra della console; RingtoneError con le ultime righe dell'errore se non riesce. Restituisce
    quello che scrive (binary: i byte), o con messages quello che scrive tra i messaggi (le misure dei filtri)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        completed = subprocess.run(arguments, capture_output=True, timeout=FFMPEG_TIMEOUT, creationflags=flags,
                                   stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RingtoneError(f"ffmpeg non è partito: {exc}") from exc
    if completed.returncode != 0:
        lines = completed.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RingtoneError("ffmpeg non è riuscito: " + (" / ".join(lines[-3:]) if lines else
                                                          f"codice {completed.returncode}"))
    if messages:
        result = completed.stderr.decode("utf-8", "replace")
    elif binary:
        result = completed.stdout
    else:
        result = completed.stdout.decode("utf-8", "replace")
    return result


def measure_loudness(ffmpeg: Path, source: Path, start: float, end: float) -> Optional[float]:
    """Il volume del pezzo start…end in LUFS (il filtro loudnorm di ffmpeg); None se non si misura (silenzio)."""
    text = _run_ffmpeg([str(ffmpeg), "-hide_banner", "-nostats", "-nostdin", "-ss", f"{start:.3f}",
                        "-t", f"{end - start:.3f}", "-i", str(source), "-vn", "-af", "loudnorm=print_format=json",
                        "-f", MEASURE_FORMAT, "-"], messages=True)
    found = LOUDNESS_LINE.findall(text)
    result = float(found[-1]) if found and found[-1] != "-inf" else None
    return result


def normalize_boost(loudness: Optional[float]) -> float:
    """Quanto alzare (dB) un pezzo che suona a loudness LUFS per arrivare a LOUDNESS: mai abbassare, al massimo
    MAX_BOOST, niente per il silenzio."""
    result = 0.0
    if loudness is not None and loudness < LOUDNESS:
        result = round(min(MAX_BOOST, LOUDNESS - loudness), 1)
    return result


def with_normalize(ffmpeg: Path, source: Path, start: float, end: float, effects: Effects) -> Effects:
    """Gli effetti con Normalizza diventato volume: si misura il pezzo e si aggiunge a gain_db quanto serve."""
    result = effects
    if effects.normalize:
        boost = normalize_boost(measure_loudness(ffmpeg, source, start, end))
        result = replace(effects, normalize=False, gain_db=effects.gain_db + boost)
    return result


def peaks_from_pcm(data: bytes, buckets: int) -> list:
    """I picchi (0…1) di audio PCM a 16 bit mono, in buckets gruppi: la forma d'onda da disegnare."""
    samples = array.array("h")
    samples.frombytes(data[:len(data) - len(data) % 2])
    if sys.byteorder != "little":
        samples.byteswap()
    result = []
    count = len(samples)
    if count and buckets > 0:
        index = 0
        while index < buckets:
            start = count * index // buckets
            end = max(start + 1, count * (index + 1) // buckets)
            chunk = samples[start:end]
            peak = max(max(chunk), -min(chunk)) if len(chunk) else 0
            result.append(min(1.0, peak / 32768.0))
            index += 1
    return result


def waveform(ffmpeg: Path, source: Path, buckets: int = 0) -> tuple:
    """(durata in secondi, picchi) del brano, letto da ffmpeg in mono a PEAK_RATE campioni al secondo; buckets 0:
    PEAKS_PER_SECOND picchi al secondo (almeno MIN_PEAKS), per vedere i dettagli anche con lo zoom."""
    data = _run_ffmpeg([str(ffmpeg), "-v", "error", "-nostdin", "-i", str(source), "-vn", "-ac", "1",
                        "-ar", str(PEAK_RATE), "-f", "s16le", "-"], binary=True)
    seconds = (len(data) // 2) / PEAK_RATE
    if seconds <= 0:
        raise RingtoneError(f"{source.name}: ffmpeg non ha letto audio")
    count = buckets if buckets > 0 else max(MIN_PEAKS, int(seconds * PEAKS_PER_SECOND))
    result = (seconds, peaks_from_pcm(data, count))
    return result


def clamp_selection(start: float, end: float, total: float) -> tuple:
    """Inizio e fine validi: dentro il brano, fine dopo l'inizio, al massimo MAX_SECONDS (si accorcia la fine)."""
    begin = min(max(0.0, start), max(0.0, total - 0.1))
    finish = min(max(begin + 0.1, end), total)
    if finish - begin > MAX_SECONDS:
        finish = begin + MAX_SECONDS
    result = (round(begin, 2), round(finish, 2))
    return result


def alert_selection(start: float, total: float) -> tuple:
    """Il pezzo di Avviso breve: ALERT_SECONDS da start; se il brano finisce prima, l'inizio torna indietro."""
    begin = min(start, max(0.0, total - ALERT_SECONDS))
    result = clamp_selection(begin, begin + ALERT_SECONDS, total)
    return result


def _rise_filter(effects: Effects) -> str:
    """Il filtro del volume crescente: la percentuale p sale da rise_from a 100 in rise_seconds (a gradini ogni
    rise_step secondi, o senza scatti); il segnale si moltiplica per p². "" se non c'è."""
    result = ""
    if effects.rise_seconds > 0:
        first = min(max(effects.rise_from, 0.0), 100.0) / 100
        climb = 1 - first
        seconds = effects.rise_seconds
        if effects.rise_step > 0:
            step = effects.rise_step
            elapsed = f"floor(t/{step:.2f})*{step:.2f}"
        else:
            elapsed = "t"
        result = f"volume='pow(min(1,{first:.3f}+{climb:.3f}*{elapsed}/{seconds:.2f}),2)':eval=frame"
    return result


def _filters(length: float, effects: Effects) -> list:
    """I filtri di ffmpeg per un pezzo lungo length secondi, in quest'ordine: volume (con il limitatore se si alza),
    volume crescente, dissolvenze. Normalizza qui non c'è: with_normalize lo trasforma prima in volume."""
    result = []
    if effects.gain_db:
        result.append(f"volume={effects.gain_db:+.1f}dB")
    if effects.gain_db > 0:
        result.append(f"alimiter=limit={LIMIT:g}:level=false")
    rise = _rise_filter(effects)
    if rise:
        result.append(rise)
    if effects.fade_in > 0:
        result.append(f"afade=t=in:st=0:d={min(effects.fade_in, length):.2f}")
    if effects.fade_out > 0:
        duration = min(effects.fade_out, length)
        result.append(f"afade=t=out:st={max(0.0, length - duration):.2f}:d={duration:.2f}")
    return result


def rise_levels(effects: Effects) -> list:
    """I gradini del volume crescente: [(secondo, percentuale)], dall'inizio fino al 100% (senza gradini: inizio e
    fine della salita). [] se non c'è."""
    result = []
    if effects.rise_seconds > 0:
        first = min(max(effects.rise_from, 0.0), 100.0)
        if effects.rise_step > 0:
            moment = 0.0
            level = first
            while level < 100:
                level = min(100.0, first + (100 - first) * moment / effects.rise_seconds)
                result.append((round(moment, 2), round(level)))
                moment += effects.rise_step
        else:
            result = [(0.0, round(first)), (round(effects.rise_seconds, 2), 100)]
    return result


def ringtone_command(ffmpeg: Path, source: Path, target: Path, start: float, end: float, effects: Effects,
                     title: str) -> list:
    """Il comando di ffmpeg per il pezzo start…end (secondi) in AAC dentro un .m4r, con il titolo nei tag; -n: se
    il file c'è già ffmpeg non lo sovrascrive."""
    length = end - start
    result = [str(ffmpeg), "-v", "error", "-nostdin", "-n", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
              "-i", str(source), "-vn", "-map_metadata", "-1"]
    filters = _filters(length, effects)
    if filters:
        result += ["-af", ",".join(filters)]
    result += ["-ac", "2", "-ar", "44100", "-c:a", "aac", "-b:a", AAC_BITRATE, "-metadata", f"title={title}",
               "-movflags", "+faststart", "-f", "ipod", str(target)]
    return result


def preview_command(ffmpeg: Path, source: Path, target: Path, start: float, end: float, effects: Effects) -> list:
    """Il comando per il WAV temporaneo che si ascolta nella finestra: gli stessi filtri della suoneria."""
    length = end - start
    result = [str(ffmpeg), "-v", "error", "-nostdin", "-y", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
              "-i", str(source), "-vn"]
    filters = _filters(length, effects)
    if filters:
        result += ["-af", ",".join(filters)]
    result += ["-ac", "2", "-ar", "44100", "-f", "wav", str(target)]
    return result


def make_preview(ffmpeg: Path, source: Path, start: float, end: float, effects: Effects) -> Path:
    """Il pezzo scelto in un WAV temporaneo (chi chiama lo cancella)."""
    handle, name = tempfile.mkstemp(prefix="myEasyMP3toIPhone_suoneria_", suffix=".wav")
    os.close(handle)
    target = Path(name)
    try:
        sound = with_normalize(ffmpeg, source, start, end, effects)
        _run_ffmpeg(preview_command(ffmpeg, source, target, start, end, sound))
    except RingtoneError:
        target.unlink(missing_ok=True)
        raise
    return target


def cut_wav(source: Path, offset: float) -> Path:
    """Una copia del WAV dal secondo offset alla fine, in un file temporaneo (chi chiama lo cancella): l'ascolto
    riprende da lì senza rifare il lavoro di ffmpeg (winsound non sa partire a metà di un file)."""
    handle, name = tempfile.mkstemp(prefix="myEasyMP3toIPhone_suoneria_", suffix=".wav")
    os.close(handle)
    target = Path(name)
    try:
        with wave.open(str(source), "rb") as reader:
            params = reader.getparams()
            count = reader.getnframes()
            first = min(max(0, int(offset * reader.getframerate())), count)
            reader.setpos(first)
            frames = reader.readframes(count - first)
        with wave.open(str(target), "wb") as writer:
            writer.setparams(params)
            writer.writeframes(frames)
    except (OSError, EOFError, wave.Error) as exc:
        target.unlink(missing_ok=True)
        raise RingtoneError(f"L'ascolto non riparte da quel punto: {exc}") from exc
    return target


def unique_target(folder: Path, title: str) -> Path:
    """Il file nuovo per una suoneria: il titolo come nome, con " (2)", " (3)"… se c'è già."""
    base = safe_name(title, "Suoneria")
    candidate = folder / (base + RINGTONE_SUFFIX)
    counter = 2
    while candidate.exists():
        candidate = folder / f"{base} ({counter}){RINGTONE_SUFFIX}"
        counter += 1
    return candidate


def create_ringtone(ffmpeg: Path, source: Path, folder: Path, start: float, end: float, effects: Effects,
                    title: str) -> Path:
    """Crea la suoneria come file nuovo nella cartella delle suonerie (che si crea se manca) e la restituisce. Il
    brano non cambia (nemmeno quando è una suoneria riaperta per accorciarla); un file con lo stesso nome non si
    sovrascrive mai."""
    if end - start > MAX_SECONDS + 0.01 or end <= start:
        raise RingtoneError(f"Una suoneria dura al massimo {MAX_SECONDS:g} secondi.")
    folder.mkdir(parents=True, exist_ok=True)
    target = unique_target(folder, title)
    try:
        sound = with_normalize(ffmpeg, source, start, end, effects)
        _run_ffmpeg(ringtone_command(ffmpeg, source, target, start, end, sound, title.strip()))
    except RingtoneError:
        if target.exists() and target.stat().st_size == 0:
            target.unlink(missing_ok=True)       # un file vuoto lasciato da ffmpeg interrotto
        raise
    result = target
    return result


def read_ringtone(path: Path) -> RingtoneFile:
    """Nome e durata di un .m4r (mutagen); error se non è un AAC leggibile."""
    from mutagen.mp4 import MP4
    name = path.stem
    duration = 0
    size = 0
    error = ""
    try:
        size = path.stat().st_size
        audio = MP4(str(path))
        titles = audio.tags.get("\xa9nam") if audio.tags else None
        if titles and str(titles[0]).strip():
            name = str(titles[0]).strip()
        duration = int(round(audio.info.length * 1000))
        if not str(getattr(audio.info, "codec", "")).startswith("mp4a.40."):
            error = "non è AAC"
    except Exception as exc:  # noqa: BLE001 - mutagen solleva tipi diversi per un file rovinato
        error = f"non si legge ({exc})"
    result = RingtoneFile(path=path, name=name, duration_ms=duration, size=size, error=error)
    return result


def list_folder(folder: Optional[Path]) -> list:
    """I .m4r della cartella delle suonerie (non le sottocartelle), per nome."""
    result = []
    if folder is not None and folder.is_dir():
        paths = []
        for entry in folder.iterdir():
            if entry.is_file() and entry.suffix.lower() == RINGTONE_SUFFIX:
                paths.append(entry)
        paths.sort(key=lambda item: item.name.casefold())
        for path in paths:
            result.append(read_ringtone(path))
    return result


def in_folder(path: Path, folder: Optional[Path]) -> bool:
    """Il file sta direttamente nella cartella delle suonerie (le sole dove Rinomina e Cestino sono ammessi)."""
    result = (folder is not None and path.suffix.lower() == RINGTONE_SUFFIX
              and path_key(path.parent) == path_key(folder))
    return result


def rename_ringtone(path: Path, folder: Optional[Path], new_name: str) -> Path:
    """Rinomina un .m4r della cartella delle suonerie (il nome nuovo senza estensione); mai sopra un altro file."""
    if not in_folder(path, folder):
        raise RingtoneError("Si rinominano solo le suonerie della cartella delle suonerie.")
    target = path.with_name(safe_name(new_name, path.stem) + RINGTONE_SUFFIX)
    if target.exists() and path_key(target) != path_key(path):
        raise RingtoneError(f"C'è già un file {target.name}.")
    path.rename(target)
    result = target
    return result


def same_ringtone(name: str, duration_ms: int, other_name: str, other_ms: int) -> bool:
    """Una suoneria del PC e una dell'iPhone sono la stessa: stesso nome (maiuscole a parte) e durata entro 1 s
    (la durata dell'iPhone può mancare)."""
    same_name = name.strip().casefold() == other_name.strip().casefold()
    close = not duration_ms or not other_ms or abs(duration_ms - other_ms) <= 1000
    result = same_name and close
    return result


def format_ms(duration_ms: int) -> str:
    total = int(round(duration_ms / 1000))
    result = f"{total // 60}:{total % 60:02d}" if duration_ms > 0 else ""
    return result
