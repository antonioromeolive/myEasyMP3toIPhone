# Copyright (c) 2026 Antonio Romeo <antonioromeo@ilve.it>
# Author: Antonio Romeo (with Claude Code et al.)
# SPDX-License-Identifier: MIT (see the LICENSE file for the full terms)

"""Pezzi dell'interfaccia usati nelle due schede:

- FlowLayout: i widget uno dopo l'altro, e a capo quando la riga è piena (i filtri a pulsanti);
- ChipBar: i filtri a pulsanti ("chip") con il conteggio, uno solo scelto; si usa come una casella a tendina
  (currentIndex, setCurrentIndex, count, findText, itemText, currentIndexChanged), così fa anche da legenda;
- ActionBar: la riga delle azioni sopra la tabella dei brani, che cambia con la scelta: "N brani scelti", i pulsanti
  [(testo, attiva, funzione)] e una nota grigia a destra;
- CornerDot e Flasher: il pallino giallo nell'angolo di un pulsante (azioni da fare) e il breve lampeggio giallo
  quando se ne aggiunge una (Applica);
- SideSwitch: un interruttore a due lati, per scegliere tra due cose (Suoneria / Avviso)."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QDialogButtonBox, QFrame, QLabel, QLayout, QMenu, QPushButton, QSizePolicy, QTextEdit,
    QVBoxLayout, QWidget,
)

from ..i18n import tr
from .icons import icon

ICON_COLOR = "#2f6fb3"          # le icone dei pulsanti neutri (su quelli verdi e rossi sono bianche)
# l'icona di ogni azione della barra (le chiavi di ActionBar)
ACTION_ICONS = {"copy": "plus", "replace": "swap", "whole": "swap", "cover": "swap", "refile": "swap", "tags": "tag", "delete": "trash", "dedupe": "trash", "keep": "trash", "edit": "pencil",
                "export": "export", "save": "save", "link": "link"}
DOT_SIZE = 12                   # pixel: il pallino nell'angolo di un pulsante
DOT_MARGIN = 3
FLASH_MS = 220                  # il lampeggio: acceso e spento ogni 220 ms
FLASH_STEPS = 6                 # tre volte acceso, poi resta com'era


class TrashDialog(QDialog):
    """La conferma prima del Cestino di Windows: tutti i file in un elenco che scorre e si copia (niente «… e altri
    N»), in grassetto quelli che ci sono solo in questa copia dell'album; Annulla è il pulsante predefinito."""

    def __init__(self, parent, question: str, paths: list, detail: str = "", unique=()) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Sposta nel cestino"))
        self.resize(760, 480)
        layout = QVBoxLayout(self)
        label = QLabel(tr(question))
        label.setWordWrap(True)
        layout.addWidget(label)
        self.files = QTextEdit()
        self.files.setReadOnly(True)
        self.files.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.files.setAccessibleName(tr("File da spostare nel Cestino"))
        lines = []
        if detail:
            lines.append(escape(tr(detail)) + "<br>")
        marked = set(unique)
        for path in paths:
            line = escape(str(path))
            if path in marked:
                line = "<b>" + tr("Solo in questa copia") + ": " + line + "</b>"
            lines.append(line)
        self.files.setHtml("<br>".join(lines))
        layout.addWidget(self.files, 1)
        layout.addWidget(QLabel(tr("Si recuperano dal Cestino. Sull'iPhone non cambia niente.")))
        buttons = QDialogButtonBox()
        move = buttons.addButton(tr("Sposta nel cestino"), QDialogButtonBox.DestructiveRole)
        move.setAutoDefault(False)
        move.clicked.connect(self.accept)
        cancel = buttons.addButton(tr("Annulla"), QDialogButtonBox.RejectRole)
        cancel.setDefault(True)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class CornerDot(QObject):
    """Un pallino nell'angolo in alto a destra di un pulsante: ON pieno, MUTED smorzato, OFF nascosto (i colori in
    theme.STYLE_SHEET, QLabel#cornerDot). Segue il pulsante quando cambia larghezza; non prende i clic."""

    OFF = ""
    MUTED = "muted"
    ON = "on"

    def __init__(self, button: QPushButton) -> None:
        super().__init__(button)
        self._button = button
        self.label = QLabel(button)
        self.label.setObjectName("cornerDot")
        self.label.setFixedSize(DOT_SIZE, DOT_SIZE)
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.label.hide()
        self.state = self.OFF
        button.installEventFilter(self)
        self._place()

    def eventFilter(self, watched, event) -> bool:
        if watched is self._button and event.type() == QEvent.Resize:
            self._place()
        result = False
        return result

    def _place(self) -> None:
        self.label.move(self._button.width() - DOT_SIZE - DOT_MARGIN, DOT_MARGIN)

    def set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.label.setProperty("state", state)
            self.label.style().unpolish(self.label)
            self.label.style().polish(self.label)
        self.label.setVisible(bool(state))
        self.label.raise_()


class Flasher(QObject):
    """Il breve lampeggio giallo di un pulsante (la proprietà flash, colori in theme.STYLE_SHEET): tre volte, poi
    resta com'era. Un nuovo lampeggio mentre lampeggia riparte da capo."""

    def __init__(self, button: QPushButton) -> None:
        super().__init__(button)
        self._button = button
        self._steps = 0
        self._timer = QTimer(self)
        self._timer.setInterval(FLASH_MS)
        self._timer.timeout.connect(self._step)

    @property
    def flashing(self) -> bool:
        result = self._timer.isActive()
        return result

    def flash(self) -> None:
        self._steps = FLASH_STEPS
        self._set(True)
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._steps = 0
        self._set(False)

    def _step(self) -> None:
        self._steps -= 1
        if self._steps <= 0:
            self.stop()
        else:
            self._set(self._steps % 2 == 0)

    def _set(self, on: bool) -> None:
        self._button.setProperty("flash", on)
        self._button.style().unpolish(self._button)
        self._button.style().polish(self._button)


class FlowLayout(QLayout):
    """I widget in fila, a capo quando non ci stanno (come le parole di un testo)."""

    def __init__(self, parent=None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        result = len(self._items)
        return result

    def itemAt(self, index: int):
        result = self._items[index] if 0 <= index < len(self._items) else None
        return result

    def takeAt(self, index: int):
        result = self._items.pop(index) if 0 <= index < len(self._items) else None
        return result

    def expandingDirections(self):
        result = Qt.Orientation(0)
        return result

    def hasHeightForWidth(self) -> bool:
        result = True
        return result

    def heightForWidth(self, width: int) -> int:
        result = self._place(QRect(0, 0, width, 0), False)
        return result

    def setGeometry(self, rect) -> None:
        super().setGeometry(rect)
        self._place(rect, True)

    def sizeHint(self) -> QSize:
        result = self.minimumSize()
        return result

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        result = size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return result

    def _place(self, rect, apply: bool) -> int:
        """Mette i widget nella riga (apply) e restituisce l'altezza che serve."""
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = area.x()
        y = area.y()
        line_height = 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._spacing
            if next_x - self._spacing > area.right() + 1 and line_height > 0:
                x = area.x()
                y = y + line_height + self._spacing
                next_x = x + hint.width() + self._spacing
                line_height = 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())
        result = y + line_height - rect.y() + margins.bottom()
        return result


class ChipBar(QWidget):
    """I filtri a pulsanti: (testo) con il conteggio a fianco, uno solo scelto. Si usa come una QComboBox."""

    currentIndexChanged = Signal(int)
    scopeReset = Signal()          # Cerca in tutti (set_outside)

    def __init__(self, texts: list, parent=None) -> None:
        super().__init__(parent)
        self._texts = list(texts)
        self._buttons = []
        self._counts = [None] * len(texts)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        layout = FlowLayout(self)
        for index, text in enumerate(self._texts):
            button = QPushButton(tr(text))
            button.setCheckable(True)
            button.setProperty("role", "chip")
            button.setCursor(Qt.PointingHandCursor)
            button.setFocusPolicy(Qt.TabFocus)
            self._group.addButton(button, index)
            layout.addWidget(button)
            self._buttons.append(button)
        self._buttons[0].setChecked(True)
        self._group.idToggled.connect(self._toggled)
        # quando un filtro nasconde dei brani lo si dice, con Mostra tutti: senza, una tabella vuota sembra un errore
        self._note = QLabel()
        self._note.setObjectName("chipNote")
        self._reset = QPushButton("Mostra tutti")
        self._reset.setToolTip("Torna al filtro Tutti")
        self._reset.clicked.connect(lambda: self.setCurrentIndex(0))
        layout.addWidget(self._note)
        layout.addWidget(self._reset)
        self._note.setVisible(False)
        self._reset.setVisible(False)
        # lo stesso quando la ricerca trova brani fuori dall'artista o album scelto negli elenchi (una scelta
        # dimenticata): Cerca in tutti toglie la scelta (chi usa la barra collega scopeReset)
        self._scope_note = QLabel()
        self._scope_note.setObjectName("chipNote")
        self._scope_reset = QPushButton("Cerca in tutti")
        self._scope_reset.setToolTip("Toglie la scelta negli elenchi Artisti e Album: la ricerca vale per tutta la "
                                     "musica")
        self._scope_reset.clicked.connect(self.scopeReset.emit)
        layout.addWidget(self._scope_note)
        layout.addWidget(self._scope_reset)
        self._scope_note.setVisible(False)
        self._scope_reset.setVisible(False)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

    def set_outside(self, chosen: str, outside: int) -> None:
        """La ricerca trova outside brani fuori dalla scelta degli elenchi (chosen, in parole): lo si dice, con Cerca
        in tutti; 0 la nasconde."""
        if outside == 1:
            self._scope_note.setText(f"Cerchi solo in «{chosen}»: la ricerca trova un altro brano fuori dalla scelta")
        elif outside > 1:
            self._scope_note.setText(f"Cerchi solo in «{chosen}»: la ricerca trova altri {outside} brani fuori dalla "
                                     "scelta")
        self._scope_note.setVisible(outside > 0)
        self._scope_reset.setVisible(outside > 0)

    def set_shown(self, shown: int, total: int) -> None:
        """Quanti brani si vedono con il filtro scelto, su quanti si vedrebbero con Tutti (stessa ricerca, stesso
        artista o album): se il filtro ne nasconde, la nota e Mostra tutti."""
        hidden = self.currentIndex() > 0 and shown < total
        if hidden:
            self._note.setText(f"Filtro «{tr(self._texts[self.currentIndex()])}»: si vedono {shown} di {total} brani")
        self._note.setVisible(hidden)
        self._reset.setVisible(hidden)

    def _toggled(self, index: int, checked: bool) -> None:
        if checked:
            self.currentIndexChanged.emit(index)

    def currentIndex(self) -> int:
        result = max(0, self._group.checkedId())
        return result

    def setCurrentIndex(self, index: int) -> None:
        if 0 <= index < len(self._buttons):
            self._buttons[index].setChecked(True)

    def count(self) -> int:
        result = len(self._buttons)
        return result

    def itemText(self, index: int) -> str:
        result = self._texts[index]
        return result

    def findText(self, text: str) -> int:
        result = self._texts.index(text) if text in self._texts else -1
        return result

    def set_counts(self, counts: list) -> bool:
        """Il numero accanto a ogni filtro (None: senza numero); un filtro con 0 è più tenue. Il filtro scelto che
        arriva a 0 (per esempio "In attesa" dopo Applica) torna da solo su Tutti, senza segnale: restituisce True e
        chi chiama rifà il filtro."""
        self._counts = list(counts)
        current = self.currentIndex()
        reset = 0 < current < len(self._counts) and self._counts[current] == 0
        if reset:
            self._group.blockSignals(True)
            self._buttons[0].setChecked(True)
            self._group.blockSignals(False)
        for index, button in enumerate(self._buttons):
            count = self._counts[index] if index < len(self._counts) else None
            label = tr(self._texts[index])
            button.setText(label if count is None else f"{label}  {count}")
            button.setProperty("empty", count == 0)
            button.style().unpolish(button)
            button.style().polish(button)
        self.updateGeometry()
        return reset

    def set_tips(self, tips: list) -> None:
        for button, tip in zip(self._buttons, tips):
            button.setToolTip(tip)


class ActionBar(QFrame):
    """La riga delle azioni sopra la tabella: "N brani scelti", i pulsanti (aggiornati con set_entries) e la nota.
    I pulsanti sono quelli dati a build (chiave, ruolo: "go", "danger" o ""); set_entries li riempie da
    {chiave: (testo, attiva, funzione)}; un pulsante senza voce si nasconde."""

    def __init__(self, keys: list, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("actionBar")
        self._who = QLabel()
        self._who.setObjectName("actionWho")
        self._note = QLabel()
        self._note.setObjectName("actionNote")
        self._note.setWordWrap(True)
        self._buttons = {}
        self._slots = {}
        row = FlowLayout(spacing=6)            # i pulsanti vanno a capo se la finestra è stretta
        row.addWidget(self._who)
        for key, role in keys:
            button = QPushButton()
            button.setProperty("role", role)
            if key in ACTION_ICONS:
                button.setIcon(icon(ACTION_ICONS[key], "white" if role in ("go", "danger") else ICON_COLOR))
            button.clicked.connect(lambda _checked=False, name=key: self._run(name))
            self._buttons[key] = button
            row.addWidget(button)
        self.menu_button = QPushButton("Strumenti")
        self.menu_button.setIcon(icon("tools", ICON_COLOR))
        self.menu_button.setVisible(False)
        row.addWidget(self.menu_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(4)
        layout.addLayout(row)
        layout.addWidget(self._note)             # la nota grigia sotto i pulsanti, su tutta la larghezza

    def set_menu(self, menu: QMenu, text: str = "Strumenti") -> None:
        self.menu_button.setText(text)
        self.menu_button.setMenu(menu)
        self.menu_button.setVisible(True)

    def _run(self, key: str) -> None:
        slot = self._slots.get(key)
        if slot is not None:
            slot()

    def set_entries(self, who: str, entries: dict, note: str = "") -> None:
        self._who.setText(who)
        self._note.setText(note)
        self._note.setVisible(bool(note))
        for key, button in self._buttons.items():
            entry = entries.get(key)
            button.setVisible(entry is not None)
            if entry is not None:
                text, enabled, slot = entry
                button.setText(text)
                button.setEnabled(enabled and slot is not None)
                self._slots[key] = slot

    def button(self, key: str) -> QPushButton:
        result = self._buttons[key]
        return result


class SideSwitch(QWidget):
    """Un interruttore a due lati, per una scelta tra due cose (non acceso/spento): «Suoneria (●—) Avviso». La
    levetta sta dalla parte della scelta e il suo nome è in grassetto, nel colore del testo; l'altro è grigio. Un clic
    su un nome sceglie quel lato, un clic sulla levetta passa all'altro; da tastiera Spazio o Invio cambiano lato, le
    frecce scelgono il lato. changed(destra) quando la scelta cambia per mano dell'utente (set_right non lo manda)."""

    changed = Signal(bool)
    TRACK_WIDTH = 40
    TRACK_HEIGHT = 22
    GAP = 8

    def __init__(self, left: str, right: str, parent=None) -> None:
        super().__init__(parent)
        self._texts = [left, right]
        self._right = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAccessibleName(f"{left} / {right}")

    def is_right(self) -> bool:
        result = self._right
        return result

    def set_right(self, right: bool) -> None:
        self._right = bool(right)
        self.setAccessibleDescription(self._texts[1] if self._right else self._texts[0])
        self.update()

    def choose(self, right: bool) -> None:
        """La scelta dell'utente: cambia lato e manda changed, solo se cambia davvero."""
        if bool(right) != self._right:
            self.set_right(right)
            self.changed.emit(self._right)

    def _bold(self):
        font = self.font()
        font.setBold(True)
        return font

    def _areas(self) -> tuple:
        """I rettangoli del nome a sinistra, della levetta e del nome a destra (larghi come il nome in grassetto,
        così nulla si sposta quando cambia la scelta)."""
        metrics = QFontMetrics(self._bold())
        height = self.height()
        left_width = metrics.horizontalAdvance(self._texts[0])
        right_width = metrics.horizontalAdvance(self._texts[1])
        left = QRect(0, 0, left_width, height)
        track = QRect(left_width + self.GAP, (height - self.TRACK_HEIGHT) // 2, self.TRACK_WIDTH, self.TRACK_HEIGHT)
        right = QRect(track.right() + 1 + self.GAP, 0, right_width, height)
        result = (left, track, right)
        return result

    def sizeHint(self) -> QSize:
        metrics = QFontMetrics(self._bold())
        width = (metrics.horizontalAdvance(self._texts[0]) + metrics.horizontalAdvance(self._texts[1])
                 + self.TRACK_WIDTH + 2 * self.GAP + 2)
        result = QSize(width, max(metrics.height(), self.TRACK_HEIGHT) + 8)
        return result

    def paintEvent(self, _event) -> None:
        from .theme import BLUE, GRAY_DISABLED, note_color
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        left, track, right = self._areas()
        enabled = self.isEnabled()
        chosen_color = self.palette().color(QPalette.WindowText) if enabled else QColor(note_color())
        for index, area in enumerate((left, right)):
            chosen = (index == 1) == self._right
            painter.setFont(self._bold() if chosen else self.font())
            painter.setPen(chosen_color if chosen else QColor(note_color()))
            painter.drawText(area, Qt.AlignVCenter | (Qt.AlignRight if index == 0 else Qt.AlignLeft),
                             self._texts[index])
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(BLUE) if enabled else QColor(GRAY_DISABLED))
        radius = track.height() / 2
        painter.drawRoundedRect(QRectF(track), radius, radius)
        knob = track.height() - 6
        x = track.right() - 2 - knob if self._right else track.left() + 3
        painter.setBrush(QColor(255, 255, 255))
        painter.drawEllipse(QRectF(x, track.top() + 3, knob, knob))
        if self.hasFocus():
            painter.setPen(QPen(QColor(BLUE), 1, Qt.DotLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect().adjusted(0, 1, -1, -2)), 4, 4)
        painter.end()

    def mouseReleaseEvent(self, event) -> None:
        if self.isEnabled() and event.button() == Qt.LeftButton:
            left, track, right = self._areas()
            x = event.position().x()
            if x < track.left():
                self.choose(False)
            elif x > track.right():
                self.choose(True)
            else:
                self.choose(not self._right)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.choose(not self._right)
        elif key == Qt.Key_Left:
            self.choose(False)
        elif key == Qt.Key_Right:
            self.choose(True)
        else:
            super().keyPressEvent(event)
