# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""I colori del programma: barre dei titoli (intestazioni delle colonne, riquadri, scheda scelta) in blu; i pulsanti
con una gerarchia: neutri di serie (bordo blu al passaggio del mouse), **verdi** per l'azione principale (role="go":
Applica, Copia da PC a iPhone, Avvia…), **rossi** per quelli che cancellano o interrompono (role="danger":
mark_danger), **gialli** con il testo scuro per Pause dell'ascolto delle suonerie (role="pause"), grigi quando non si
possono premere. I filtri a pulsanti (role="chip") sono pillole, blu quando
scelte. Le icone sono in icons.py.

Lo stile Fusion serve perché lo stile nativo di Windows ignora in parte i colori dei pulsanti. I grigi sono
semitrasparenti e il testo sul blu è bianco: si leggono sia con il tema chiaro sia con quello scuro di Windows.

La selezione negli elenchi e nelle tabelle è blu pieno con il testo bianco, uguale anche quando l'elenco non ha il
fuoco (Qt la mostrerebbe grigia: con due elenchi affiancati non si vedeva cosa era scelto). Nelle tabelle dei brani
gli album si distinguono dallo sfondo (album_band): due tinte che si alternano da un album all'altro, ognuna chiara e
scura a righe alterne dentro l'album; le tinte sono semitrasparenti, per il tema chiaro e quello scuro."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QProxyStyle, QStyle

BLUE = "#2f6fb3"
SELECTION = "#1f6fd6"          # lo sfondo della selezione, con il testo bianco
# (chiara, scura) per album: azzurro, poi ambra, poi di nuovo azzurro…
ALBUM_BANDS = ((QColor(47, 111, 179, 34), QColor(47, 111, 179, 70)),
               (QColor(225, 150, 30, 30), QColor(225, 150, 30, 66)))
# il testo bianco sui pulsanti colorati ha sempre almeno 4,5:1 di contrasto (WCAG AA), anche al passaggio del mouse:
# per questo il colore "hover" è un po' più scuro, non più chiaro
BLUE_LIGHT = "#3d82cc"         # solo per i bordi, mai sotto un testo
BLUE_HOVER = "#2a64a3"
BLUE_DARK = "#245a93"
GREEN = "#237a4c"
GREEN_HOVER = "#2a7f50"
GREEN_DARK = "#1a5c38"
RED = "#c0392b"
RED_HOVER = "#b83226"
RED_DARK = "#962d22"
GRAY_BACK = "rgba(128, 128, 128, 0.22)"
GRAY_TEXT = "rgba(128, 128, 128, 0.95)"   # nel foglio di stile; apply_theme lo cambia con note_color()
GRAY_DISABLED = "rgba(128, 128, 128, 0.90)"   # i pulsanti spenti: tenui apposta (WCAG non chiede il contrasto)
# le note e i testi secondari: un grigio solo non arriva a 4,5:1 sia sul chiaro sia sullo scuro, quindi uno per tema
NOTE_ON_LIGHT = "#5f5f5f"
NOTE_ON_DARK = "#a6a6a6"
AMBER_ON_DARK = "#e0a040"
GRAY_BORDER = "rgba(128, 128, 128, 0.35)"
YELLOW = "#ffcc00"             # il pallino e il lampeggio di Applica: ci sono azioni da applicare
YELLOW_DARK = "#967300"
YELLOW_HOVER = "#f2c200"       # Pause (role="pause"), giallo con il testo scuro: al passaggio del mouse
YELLOW_PRESSED = "#e0b400"
YELLOW_MUTED = "#c9a227"       # il pallino a iPhone scollegato: giallo pieno ma più spento (non trasparente: sul verde
                               # o sul grigio diventava color oliva)
AMBER_TEXT = "#8a5200"        # gli avvisi (non sincronizzare con iTunes) sul chiaro; sullo scuro AMBER_ON_DARK
_state = {"dark": False, "style": None}

STYLE_SHEET = f"""
QPushButton {{
    background-color: rgba(128, 128, 128, 0.10); color: palette(button-text);
    border: 1px solid {GRAY_BORDER}; border-radius: 6px; padding: 5px 12px;
}}
QPushButton:hover {{ background-color: rgba(47, 111, 179, 0.14); border-color: {BLUE}; }}
QPushButton:pressed {{ background-color: rgba(47, 111, 179, 0.28); }}
QPushButton:checked {{ background-color: {BLUE}; color: white; border: 2px solid {BLUE_DARK}; font-weight: 600; }}
QPushButton:checked:hover {{ background-color: {BLUE_DARK}; }}
QPushButton:default {{ border: 1px solid {BLUE}; }}
QPushButton[role="go"] {{ background-color: {GREEN}; color: white; border-color: {GREEN_DARK}; font-weight: 600; }}
QPushButton[role="go"]:hover {{ background-color: {GREEN_HOVER}; }}
QPushButton[role="go"]:pressed {{ background-color: {GREEN_DARK}; }}
QPushButton[role="danger"] {{ background-color: {RED}; color: white; border-color: {RED_DARK}; font-weight: 600; }}
QPushButton[role="danger"]:hover {{ background-color: {RED_HOVER}; }}
QPushButton[role="danger"]:pressed {{ background-color: {RED_DARK}; }}
QPushButton[role="pause"] {{ background-color: {YELLOW}; color: #222222; border-color: {YELLOW_DARK}; font-weight: 600; }}
QPushButton[role="pause"]:hover {{ background-color: {YELLOW_HOVER}; }}
QPushButton[role="pause"]:pressed {{ background-color: {YELLOW_PRESSED}; }}
QPushButton:disabled, QPushButton[role="danger"]:disabled, QPushButton[role="go"]:disabled,
QPushButton[role="pause"]:disabled {{
    background-color: {GRAY_BACK}; color: {GRAY_DISABLED}; border: 1px solid {GRAY_BORDER}; font-weight: normal;
}}
QPushButton[flash="true"], QPushButton[role="go"][flash="true"], QPushButton[role="go"][flash="true"]:hover {{
    background-color: {YELLOW}; color: #222222; border: 1px solid {YELLOW_DARK};
}}
QLabel#cornerDot[state="on"] {{
    background-color: {YELLOW}; border: 1px solid {YELLOW_DARK}; border-radius: 6px;
}}
QLabel#cornerDot[state="muted"] {{
    background-color: {YELLOW_MUTED}; border: 1px solid {YELLOW_DARK}; border-radius: 6px;
}}
QPushButton::menu-indicator {{ subcontrol-position: right center; right: 6px; }}

QHeaderView::section {{
    background-color: {BLUE}; color: white; font-weight: bold;
    padding: 4px 6px; border: none; border-right: 1px solid {BLUE_LIGHT};
}}
QHeaderView::section:hover {{ background-color: {BLUE_HOVER}; }}

QGroupBox {{
    border: 1px solid {BLUE}; border-radius: 5px; margin-top: 16px; padding-top: 10px;
}}
QGroupBox::title {{
    subcontrol-origin: margin; subcontrol-position: top left; left: 8px;
    padding: 2px 10px; background-color: {BLUE}; color: white; border-radius: 3px;
}}

QTabBar::tab {{
    padding: 6px 16px; margin-right: 2px;
    border: 1px solid {GRAY_BORDER}; border-bottom: none;
    border-top-left-radius: 4px; border-top-right-radius: 4px;
    background-color: {GRAY_BACK};
}}
QTabBar::tab:selected {{ background-color: {BLUE}; color: white; border-color: {BLUE_DARK}; }}
QTabBar::tab:hover:!selected {{ background-color: rgba(47, 111, 179, 0.30); }}

QToolBar {{
    background-color: rgba(47, 111, 179, 0.06); border: none; border-bottom: 1px solid rgba(47, 111, 179, 0.25);
    spacing: 2px; padding: 4px 8px;
}}
QToolBar::separator {{ background-color: {GRAY_BORDER}; width: 1px; margin: 6px 8px; }}
QToolButton {{ border-radius: 6px; padding: 4px 10px; }}
QToolButton:hover {{ background-color: rgba(47, 111, 179, 0.25); }}
QToolButton:pressed {{ background-color: rgba(47, 111, 179, 0.40); }}
QToolButton:disabled {{ color: {GRAY_DISABLED}; }}

QAbstractItemView {{ selection-background-color: {SELECTION}; selection-color: white; }}

QPushButton[role="chip"] {{
    background-color: transparent; color: palette(text); font-weight: 600;
    border: 1px solid {GRAY_BORDER}; border-radius: 13px; padding: 3px 12px;
}}
QPushButton[role="chip"]:hover {{ background-color: rgba(47, 111, 179, 0.15); }}
QPushButton[role="chip"]:checked {{ background-color: {BLUE}; color: white; border-color: {BLUE_DARK}; }}
QPushButton[role="chip"][empty="true"] {{ color: {GRAY_TEXT}; }}
QPushButton[role="chip"][empty="true"]:checked {{ color: white; }}

QFrame#actionBar {{
    background-color: rgba(47, 111, 179, 0.07); border: 1px solid rgba(47, 111, 179, 0.25); border-radius: 6px;
}}
QLabel#actionWho {{ font-weight: bold; }}
QLabel#actionNote {{ color: {GRAY_TEXT}; }}
QFrame#deviceCard {{
    background-color: rgba(47, 111, 179, 0.06); border: 1px solid rgba(47, 111, 179, 0.35); border-radius: 8px;
}}
QFrame#checkCard {{
    background-color: rgba(47, 111, 179, 0.04); border: 1px solid rgba(47, 111, 179, 0.30); border-radius: 8px;
}}
QLabel#cardTitle {{ font-size: 15px; font-weight: bold; }}
QLabel#deviceName {{ font-size: 15px; font-weight: bold; }}
QLabel#deviceInfo {{ color: {GRAY_TEXT}; }}
QLabel#warningLine {{ color: {AMBER_TEXT}; }}
QLabel#chipNote {{ color: {AMBER_TEXT}; font-weight: 600; margin-left: 8px; }}
QLabel#helpText {{ background: palette(alternate-base); padding: 8px; border-radius: 4px; }}
QLabel#panelTitle {{ font-weight: bold; }}
"""


class ReadableStyle(QProxyStyle):
    """Fusion, con il bordo delle caselle (anche quelle delle tabelle e degli elenchi) visibile sul tema scuro: quello
    di Fusion è quasi nero sul nero, e una casella vuota non si vedeva. Sul chiaro resta quello di Fusion."""

    def drawPrimitive(self, element, option, painter, widget=None) -> None:
        super().drawPrimitive(element, option, painter, widget)
        if element == QStyle.PE_IndicatorCheckBox and _state["dark"]:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.translate(0.5, 0.5)                     # come Fusion: lo stesso rettangolo, solo più chiaro
            painter.setPen(QPen(QColor(NOTE_ON_DARK)))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(option.rect.adjusted(0, 0, -1, -1))
            painter.restore()


def apply_theme(app) -> None:
    """Da chiamare una volta, subito dopo aver creato la QApplication."""
    _state["style"] = ReadableStyle("Fusion")             # tenuto vivo qui: Qt non ne tiene un riferimento Python
    app.setStyle(_state["style"])
    palette = app.palette()
    for group in (QPalette.Active, QPalette.Inactive):     # anche senza fuoco: non grigio su grigio
        palette.setColor(group, QPalette.Highlight, QColor(SELECTION))
        palette.setColor(group, QPalette.HighlightedText, QColor(255, 255, 255))
    app.setPalette(palette)
    _state["dark"] = palette.color(QPalette.Window).lightness() < 128
    app.setStyleSheet(style_sheet(_state["dark"]))


def style_sheet(dark: bool) -> str:
    """Il foglio di stile con i grigi e l'ambra del tema (chiaro o scuro di Windows): almeno 4,5:1 su entrambi."""
    result = STYLE_SHEET.replace(GRAY_TEXT, NOTE_ON_DARK if dark else NOTE_ON_LIGHT)
    if dark:
        result = result.replace(AMBER_TEXT, AMBER_ON_DARK)
    return result


def note_color() -> str:
    """Il colore delle note e dei testi secondari (al posto di "gray", che sul chiaro non arriva a 4,5:1)."""
    result = NOTE_ON_DARK if _state["dark"] else NOTE_ON_LIGHT
    return result


def ok_color() -> str:
    """Il verde dei testi "riuscito" (✔ trovato, l'ultima azione messa in attesa), leggibile sul chiaro e sullo
    scuro."""
    result = "#5cc48a" if _state["dark"] else "#1d6b3f"
    return result


def error_color() -> str:
    """Il rosso dei testi di errore (✖ non trovato, Errore AI)."""
    result = "#ff7b6b" if _state["dark"] else "#a8281e"
    return result


def warn_color() -> str:
    """L'arancione dei testi di avviso (controllo in corso, da fare a mano)."""
    result = AMBER_ON_DARK if _state["dark"] else AMBER_TEXT
    return result


def album_bands(keys: list) -> list:
    """Per ogni riga (la chiave del suo album, nell'ordine mostrato) l'indice in ALBUM_BANDS e 0/1 (chiara/scura):
    la tinta cambia quando cambia l'album rispetto alla riga prima, la chiara e la scura si alternano dentro l'album."""
    result = []
    band = 0
    shade = 0
    previous = None
    for position, key in enumerate(keys):
        if position > 0 and key != previous:
            band = 1 - band
            shade = 0
        elif position > 0:
            shade = 1 - shade
        result.append((band, shade))
        previous = key
    return result


def album_band(band: int, shade: int) -> QColor:
    result = ALBUM_BANDS[band][shade]
    return result


def install_italian(app) -> bool:
    """I pulsanti standard di Qt in italiano (OK, Annulla, Sì, No…): la traduzione di Qt stessa, se c'è."""
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
    translator = QTranslator(app)     # figlio dell'applicazione: resta vivo quanto lei
    loaded = translator.load(QLocale(QLocale.Italian, QLocale.Italy), "qtbase", "_",
                             QLibraryInfo.path(QLibraryInfo.TranslationsPath))
    if loaded:
        app.installTranslator(translator)
    result = loaded
    return result


def set_role(button, role: str) -> None:
    """Il colore di un pulsante: "go" verde (avvia), "danger" rosso (cancella o interrompe), "pause" giallo (Pause
    mentre suona), "" neutro."""
    button.setProperty("role", role)
    button.style().unpolish(button)
    button.style().polish(button)


def mark_danger(button) -> None:
    """Un pulsante che cancella qualcosa: rosso finché si può premere."""
    button.setProperty("role", "danger")
    button.style().unpolish(button)
    button.style().polish(button)
