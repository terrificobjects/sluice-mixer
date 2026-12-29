"""Sluice mixer window for KDE Plasma (Qt 6 / PySide6).

A port of the GTK 4 window. Like the original it is only a remote control:
every change goes to the routing engine (sluice-engine.service) over D-Bus,
and the window redraws from the engine's snapshots. Closing the window keeps
the routing running; the tray icon (Plasma system tray) stays for quick
access: where each app plays, strip routes/mute, bus mute.

Qt on Linux runs on the GLib main loop, so the engine's Gio D-Bus API and the
GLib-based meter helper are used as-is.
"""

import html
import json
import os
import shutil
import subprocess
import sys
import time

from gi.repository import Gio, GLib
import shiboken6
from PySide6.QtCore import QPointF, QProcess, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QIcon,
                           QPainter, QPalette)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QTabWidget,
                               QMenu, QMessageBox, QPushButton, QScrollArea,
                               QSizePolicy, QSlider, QSpinBox,
                               QSystemTrayIcon, QToolButton, QVBoxLayout,
                               QWidget)

from . import __version__
from . import apprules as AR
from . import setup as SETUP
from . import common as C
from . import usbreset as USB
from .flyout import Flyout
from .trayicon import TrayIcon
from .meters import MeterHelper

HERE = os.path.dirname(os.path.abspath(__file__))
METER_FLOOR_DB = -60.0
METER_CEIL_DB = 6.0
LOCAL_EDIT_HOLD = 0.6
SEND_INTERVAL_MS = 33
SCALE = 10  # slider units per dB
BTN_W = 34   # route button width (A1, B2, ...)
BTN_H = 26   # height of every small button (routes, M, S, Mute)
BTN_GAP = 6  # space between route buttons
ROUTE_COLS = 3
STRIP_MARGIN = 10
COMBO_W = 260  # app output/input pickers
STRIP_W = ROUTE_COLS * BTN_W + (ROUTE_COLS - 1) * BTN_GAP + 2 * STRIP_MARGIN + 2  # +2: 1px frame border

THEMES = {
    "dark": dict(
        window="#15171c", text="#dfe3ea", section="#1c1f26", section_border="#2a2f3a",
        muted="#8a93a6", faint="#6b7486", strip="#232733", strip_border="#303644",
        vstrip="#232a33", vstrip_border="#2f4152", bus="#262331", bus_border="#3a3350",
        base="#11131a", focus="#4b84d6", button="#2d3240", button_border="#3b4252",
        button_hover="#363c4c", groove="#0e1015", handle="#c9ced8", handle_border="#6d7484",
        handle_hover="#ffffff", winrow="#1e222c", winrow_border="#343b4b",
        banner_bg="#5a2a1f", banner_fg="#ffd9cf", highlight="#3b5f99",
        good="#7fd69a", warn="#d6b35a", bad="#e05555", ok_dot="#44b072",
        busA="#7fd69a", busB="#7fb0f0", meter_bg="#0a0d12", tooltip="#232733"),
    "light": dict(
        window="#eef0f4", text="#1d2230", section="#f8f9fb", section_border="#cfd4de",
        muted="#5b6475", faint="#8a92a3", strip="#ffffff", strip_border="#cdd3dd",
        vstrip="#f3f7fc", vstrip_border="#b9cbe0", bus="#f6f3fb", bus_border="#cdc3e2",
        base="#ffffff", focus="#3a74c9", button="#e4e7ee", button_border="#bfc6d3",
        button_hover="#d7dce6", groove="#c9ced8", handle="#fdfdfe", handle_border="#7d8597",
        handle_hover="#ffffff", winrow="#f1f3f7", winrow_border="#c3c9d5",
        banner_bg="#f8dcd3", banner_fg="#6b1d0d", highlight="#7aa5e6",
        good="#1f8a4c", warn="#9a6b00", bad="#c62f2f", ok_dot="#2e9d5a",
        busA="#1f8a4c", busB="#2f68b8", meter_bg="#1b1f27", tooltip="#ffffff"),
}
T = dict(THEMES["dark"])   # the active theme; SluiceApp.apply_theme() swaps it

STYLE = """
QMainWindow, QDialog {{ background: {window}; }}
QWidget {{ color: {text}; font-size: 10pt; }}
QFrame#section {{ background: {section}; border: 1px solid {section_border}; border-radius: 8px; }}
QLabel#sectionTitle {{ color: {muted}; font-weight: 600; letter-spacing: 1px; font-size: 8.5pt; }}
QFrame#strip {{ background: {strip}; border: 1px solid {strip_border}; border-radius: 6px; }}
QFrame#strip[kind="virtual"] {{ background: {vstrip}; border-color: {vstrip_border}; }}
QFrame#bus {{ background: {bus}; border: 1px solid {bus_border}; border-radius: 6px; }}
QLineEdit#stripTitle {{ background: transparent; border: none; font-weight: 600;
    qproperty-alignment: AlignCenter; }}
QLineEdit#stripTitle:focus {{ background: {base}; border: 1px solid {focus}; }}
QLineEdit#stripTitle[missing="true"] {{ color: {faint}; }}
QLabel#stripSub {{ color: {muted}; font-size: 8.5pt; }}
QLabel#stripSub[apps="true"] {{ color: {good}; }}
QLabel#busName {{ font-weight: 700; font-size: 12pt; }}
QLabel#busName[bank="A"] {{ color: {busA}; }}
QLabel#busName[bank="B"] {{ color: {busB}; }}
QLabel#busDev, QLabel#dbReadout {{ color: {muted}; font-size: 8.5pt; }}
QLabel[tone="muted"] {{ color: {muted}; }}
QLabel[tone="faint"] {{ color: {faint}; }}
QLabel[tone="good"] {{ color: {good}; }}
QLabel[tone="warn"] {{ color: {warn}; }}
QLabel[tone="busA"] {{ color: {busA}; font-weight: 700; min-width: 26px; }}
QLabel[small="true"] {{ font-size: 8.5pt; }}
QLabel[bold="true"] {{ font-weight: 600; }}
QLabel#engineDot[up="true"] {{ color: {ok_dot}; }}
QLabel#engineDot[up="false"] {{ color: {bad}; }}
QLabel#arrow {{ color: {faint}; font-size: 13pt; }}
QToolButton {{ background: {button}; border: 1px solid {button_border}; border-radius: 4px;
    padding: 0px; font-size: 10pt; }}
QToolButton:hover {{ background: {button_hover}; }}
QToolButton#busA:checked {{ background: #2e7d4f; border-color: #44b072; color: white; }}
QToolButton#busB:checked {{ background: #2c5f9e; border-color: #4b84d6; color: white; }}
QToolButton#mute:checked {{ background: #b23a3a; border-color: #e05555; color: white; }}
QToolButton#mute[soloMuted="true"] {{ border: 2px solid #e05555; }}
QToolButton#solo:checked {{ background: #b8932a; border-color: #e3bd4a; color: #111; }}
QComboBox {{ background: {button}; border: 1px solid {button_border}; border-radius: 4px; padding: 2px 6px; }}
QComboBox QAbstractItemView {{ background: {strip}; selection-background-color: {highlight}; }}
QSlider::groove:vertical {{ background: {groove}; width: 6px; border-radius: 3px; }}
QSlider::handle:vertical {{ background: {handle}; border: 1px solid {handle_border}; height: 22px;
    margin: 0 -9px; border-radius: 3px; }}
QSlider::handle:vertical:hover {{ background: {handle_hover}; }}
QFrame#windowRow {{ background: {winrow}; border: 1px dashed {winrow_border}; border-radius: 6px; }}
QLabel#banner {{ background: {banner_bg}; color: {banner_fg}; padding: 6px 10px; border-radius: 6px; }}
QPushButton {{ background: {button}; border: 1px solid {button_border}; border-radius: 4px; padding: 4px 10px; }}
QPushButton:hover {{ background: {button_hover}; }}
QListWidget#appList {{ background: {base}; border: 1px solid {section_border}; }}
QListWidget#appList::item {{ padding: 5px; }}
QToolTip {{ background: {tooltip}; color: {text}; border: 1px solid {section_border}; }}
"""


def set_tone(w, tone=None, small=None, bold=None):
    """Color a label by role so it follows light/dark mode."""
    if tone is not None:
        w.setProperty("tone", tone)
    if small is not None:
        w.setProperty("small", small)
    if bold is not None:
        w.setProperty("bold", bold)
    w.style().unpolish(w)
    w.style().polish(w)



def fmt_db(db):
    if db <= C.GAIN_MIN_DB:
        return "-inf"
    return f"{db:+.1f}" if abs(db) >= 0.05 else "0.0"


def app_icon():
    icon = QIcon.fromTheme(C.APP_ID)
    if icon.isNull():
        path = os.path.join(HERE, "..", "data", "icons", "hicolor", "scalable",
                            "apps", f"{C.APP_ID}.svg")
        icon = QIcon(path)
    if icon.isNull():
        icon = QIcon.fromTheme("audio-volume-high")
    return icon


# ===================================================================== meter

class LevelMeter(QWidget):
    """Two vertical bars (L/R) with peak hold."""

    ZONES = [(-60.0, -12.0, QColor(56, 199, 107)),
             (-12.0, -3.0, QColor(227, 199, 74)),
             (-3.0, METER_CEIL_DB, QColor(240, 84, 79))]

    def __init__(self, width=16):
        super().__init__()
        self.setFixedWidth(width)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.target = [METER_FLOOR_DB] * 2
        self.shown = [METER_FLOOR_DB] * 2
        self.hold = [METER_FLOOR_DB] * 2
        self.hold_t = [0.0, 0.0]
        self.dimmed = False

    def set_peaks(self, left, right):
        now = time.monotonic()
        for i, v in enumerate((left, right)):
            db = C.linear_to_db(v) if v > 0 else METER_FLOOR_DB
            db = max(METER_FLOOR_DB, min(METER_CEIL_DB, db))
            self.target[i] = db
            if db >= self.hold[i]:
                self.hold[i] = db
                self.hold_t[i] = now

    def step(self, dt):
        changed = False
        now = time.monotonic()
        for i in range(2):
            t, s = self.target[i], self.shown[i]
            new = t if t > s else max(t, s - 26.0 * dt)
            if abs(new - s) > 0.05:
                changed = True
            self.shown[i] = new
            if now - self.hold_t[i] > 1.2:
                h = max(METER_FLOOR_DB, self.hold[i] - 18.0 * dt)
                if h != self.hold[i]:
                    changed = True
                self.hold[i] = h
            self.target[i] = max(METER_FLOOR_DB, t - 40.0 * dt)
        return changed

    @staticmethod
    def _frac(db):
        return (db - METER_FLOOR_DB) / (METER_CEIL_DB - METER_FLOOR_DB)

    def paintEvent(self, _ev):
        p = QPainter(self)
        w, h = self.width(), self.height()
        gap = 2
        bw = (w - gap) / 2
        p.fillRect(self.rect(), QColor(T["meter_bg"]))
        alpha = 90 if self.dimmed else 255
        for i in range(2):
            x = i * (bw + gap)
            level = self._frac(self.shown[i])
            for lo, hi, col in self.ZONES:
                y0 = h * (1 - self._frac(hi))
                y1 = h * (1 - self._frac(lo))
                top = max(y0, h * (1 - level))
                unlit = QColor(col)
                unlit.setAlpha(22)
                p.fillRect(QRectF(x, y0, bw, max(0, min(y1, h * (1 - level)) - y0)), unlit)
                if top < y1:
                    c = QColor(col)
                    c.setAlpha(alpha)
                    p.fillRect(QRectF(x, top, bw, y1 - top), c)
            hold = self._frac(self.hold[i])
            if hold > 0.01:
                p.fillRect(QRectF(x, h * (1 - hold) - 1, bw, 2),
                           QColor(242, 245, 250, int(215 * alpha / 255)))
        y = h * (1 - self._frac(0.0))
        p.fillRect(QRectF(0, y, w, 1), QColor(255, 255, 255, 64))
        p.end()


# ===================================================================== fader

class FaderSlider(QSlider):
    def __init__(self):
        super().__init__(Qt.Vertical)
        self.setRange(int(C.GAIN_MIN_DB * SCALE), int(C.GAIN_MAX_DB * SCALE))
        self.setSingleStep(5)
        self.setPageStep(30)
        self.setMinimumHeight(160)
        self.setToolTip("Gain. Double-click or Ctrl+click for 0 dB; "
                        "scroll for fine steps (Shift = bigger)")

    def mouseDoubleClickEvent(self, ev):
        self.setValue(0)

    def mousePressEvent(self, ev):
        if ev.modifiers() & Qt.ControlModifier:
            self.setValue(0)
            return
        super().mousePressEvent(ev)

    def wheelEvent(self, ev):
        steps = ev.angleDelta().y() / 120.0
        step = 3.0 if ev.modifiers() & Qt.ShiftModifier else 0.5
        self.setValue(int(round(self.value() + steps * step * SCALE)))
        ev.accept()


class Fader(QWidget):
    def __init__(self, on_change):
        super().__init__()
        self.on_change = on_change
        self.updating = False
        self.last_local = 0.0
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addStretch(1)
        self.meter = LevelMeter()
        lay.addWidget(self.meter)
        self.slider = FaderSlider()
        lay.addWidget(self.slider)
        lay.addStretch(1)
        self.value_label = QLabel("0.0")
        self.value_label.setObjectName("dbReadout")
        self.value_label.setAlignment(Qt.AlignCenter)
        self.slider.valueChanged.connect(self._on_value)

    def db(self):
        return self.slider.value() / SCALE

    def _on_value(self, v):
        db = round(v / SCALE, 1)
        self.value_label.setText(fmt_db(db))
        if not self.updating:
            self.last_local = time.monotonic()
            self.on_change(db)

    def set_from_engine(self, db):
        if time.monotonic() - self.last_local < LOCAL_EDIT_HOLD:
            return
        if abs(self.db() - db) < 0.05:
            return
        self.updating = True
        self.slider.setValue(int(round(db * SCALE)))
        self.updating = False


# ============================================================ device picker

class NoWheelCombo(QComboBox):
    """Scrolling the window over a dropdown must not change audio routing:
    the wheel only works on a dropdown that has keyboard focus."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, ev):
        if self.hasFocus() and self.view().isVisible():
            super().wheelEvent(ev)
        else:
            ev.ignore()


class DevicePicker(NoWheelCombo):
    """Combo of PipeWire devices; a saved device that is missing stays
    visible as '(unplugged)' so the choice is never lost silently."""

    def __init__(self, on_pick, none_label="— none —"):
        super().__init__()
        self.on_pick = on_pick
        self.none_label = none_label
        self.names = []
        self._sig = None
        self.updating = False
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(10)
        self.currentIndexChanged.connect(self._on_selected)

    def update_devices(self, devices, current):
        names = [None] + [d["name"] for d in devices]
        labels = [self.none_label] + [d["description"] for d in devices]
        if current and current not in names:
            names.append(current)
            labels.append(f"{current} (unplugged)")
        sig = (tuple(names), tuple(labels), current)
        if sig == self._sig:
            return
        self._sig = sig
        self.updating = True
        self.names = names
        self.clear()
        self.addItems(labels)
        idx = names.index(current) if current in names else 0
        self.setCurrentIndex(idx)
        self.setToolTip(plain_tip(labels[idx]))
        self.updating = False

    def _on_selected(self, i):
        if not self.updating and 0 <= i < len(self.names):
            self.on_pick(self.names[i])


# ===================================================================== strip

def muted_apps(snap):
    return [a for a in (snap or {}).get("apps", []) if a.get("muted")]


def muted_text(apps):
    names = ", ".join(a["name"] for a in apps)
    return (f"{names} {'is' if len(apps) == 1 else 'are'} muted outside the mixer, "
            "so you can't hear " + ("it." if len(apps) == 1 else "them."))


def plain_label(text=""):
    """For text that other programs choose (app names, web page titles):
    shown as it is, never as formatted text."""
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    return w


def plain_tip(text):
    return "<qt>" + html.escape(text).replace("\n", "<br>") + "</qt>" if text else ""


def tool(text, name, tip, checkable=True):
    b = QToolButton()
    b.setText(text)
    b.setObjectName(name)
    b.setCheckable(checkable)
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedHeight(BTN_H)
    return b


def repolish(w):
    w.style().unpolish(w)
    w.style().polish(w)


class Strip(QFrame):
    def __init__(self, win, sid, kind):
        super().__init__()
        self.win, self.sid, self.kind = win, sid, kind
        self.setObjectName("strip")
        self.setProperty("kind", kind)
        self.setFixedWidth(STRIP_W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(STRIP_MARGIN, STRIP_MARGIN, STRIP_MARGIN, STRIP_MARGIN)
        lay.setSpacing(6)

        self.title = QLineEdit()
        self.title.setObjectName("stripTitle")
        self.title.setToolTip("Click to rename")
        self.title.setMaxLength(40)
        self.title.editingFinished.connect(self._on_title)
        lay.addWidget(self.title)

        if kind == "hw":
            self.picker = DevicePicker(lambda n: win.send({"strips": {sid: {"source": n}}}))
            lay.addWidget(self.picker)
        else:
            self.sub = plain_label()
            self.sub.setObjectName("stripSub")
            self.sub.setAlignment(Qt.AlignCenter)
            self.sub.setWordWrap(False)
            lay.addWidget(self.sub)

        self.bus_row = QWidget()
        self.bus_grid = QGridLayout(self.bus_row)
        self.bus_grid.setContentsMargins(0, 0, 0, 0)
        self.bus_grid.setHorizontalSpacing(BTN_GAP)
        self.bus_grid.setVerticalSpacing(BTN_GAP)
        self.bus_grid.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        lay.addWidget(self.bus_row)
        self.bus_buttons = {}
        self.bus_ids = ()

        self.fader = Fader(lambda v: win.send({"strips": {sid: {"gain_db": v}}}))
        lay.addWidget(self.fader, 1)
        lay.addWidget(self.fader.value_label)

        row = QHBoxLayout()
        row.setSpacing(BTN_GAP)
        self.mute = tool("M", "mute", "Mute")
        self.solo = tool("S", "solo", "Solo: silence every strip that isn't soloed")
        self.mute.toggled.connect(lambda on: self._on_toggle("mute", on))
        self.solo.toggled.connect(lambda on: self._on_toggle("solo", on))
        self.reset = tool("⟳", "reset", "<b>Reset</b><br>Reopens this channel's device and restarts its "
                          "audio path. Use it when the channel goes silent.", checkable=False)
        self.reset.clicked.connect(lambda: win.reset({"strips": [sid]}))
        for b in (self.mute, self.solo, self.reset):
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row.addWidget(b)
        lay.addLayout(row)
        self.updating = False
        self.routes = set()

    def _on_title(self):
        text = self.title.text().strip()
        if text:
            self.win.send({"strips": {self.sid: {"label": text}}})
        self.title.clearFocus()

    def _on_toggle(self, field, on):
        if not self.updating:
            self.win.send({"strips": {self.sid: {field: on}}})

    def _on_bus(self, bid, on):
        if self.updating:
            return
        routes = set(self.routes)
        (routes.add if on else routes.discard)(bid)
        self.routes = routes
        self.win.send({"strips": {self.sid: {"routes": sorted(routes)}}})

    def set_buses(self, bus_ids):
        if tuple(bus_ids) == self.bus_ids:
            return
        self.bus_ids = tuple(bus_ids)
        while self.bus_grid.count():
            w = self.bus_grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.bus_buttons = {}
        a = [b for b in bus_ids if b.startswith("A")]
        b = [b for b in bus_ids if b.startswith("B")]
        row = 0
        for group in (a, b):   # A buses on their own row(s), then B
            for i, bid in enumerate(group):
                btn = tool(bid, "busA" if bid.startswith("A") else "busB",
                           f"Send this strip to bus {bid}")
                btn.setFixedSize(BTN_W, BTN_H)
                btn.toggled.connect(lambda on, x=bid: self._on_bus(x, on))
                self.bus_buttons[bid] = btn
                self.bus_grid.addWidget(btn, row + i // ROUTE_COLS, i % ROUTE_COLS)
            if group:
                row += (len(group) + ROUTE_COLS - 1) // ROUTE_COLS

    def update_from(self, s, snap, bus_ids, eff_mute):
        self.updating = True
        if not self.title.hasFocus() and self.title.text() != s["label"]:
            self.title.setText(s["label"])
        self.set_buses(bus_ids)
        self.routes = set(s["routes"])
        for bid, btn in self.bus_buttons.items():
            if btn.isChecked() != (bid in self.routes):
                btn.setChecked(bid in self.routes)
        self.mute.setChecked(s["mute"])
        self.solo.setChecked(s["solo"])
        self.fader.set_from_engine(s["gain_db"])
        self.fader.value_label.setText(fmt_db(self.fader.db()))
        inv = snap["inventory"]
        if self.kind == "hw":
            self.picker.update_devices(inv["hw_sources"], s.get("source"))
            present = bool(s.get("source")) and any(
                d["name"] == s.get("source") for d in inv["hw_sources"])
        else:
            sink = s.get("sink", "")
            apps = [("Muted: " if a.get("muted") else "") + a["name"]
                    for a in snap.get("apps", []) if sink in a["sinks"]]
            if apps:
                text = "▶ " + ", ".join(apps)
                self.sub.setToolTip(plain_tip("Playing here: " + ", ".join(apps)
                                              + f"\nPipeWire device: {sink}"))
            else:
                text = sink
                self.sub.setToolTip(plain_tip(f"Nothing is playing here\nPipeWire device: {sink}"))
            self.sub.setText(self.sub.fontMetrics().elidedText(text, Qt.ElideRight, 110))
            if self.sub.property("apps") != bool(apps):
                self.sub.setProperty("apps", bool(apps))
                repolish(self.sub)
            present = True
        self.title.setProperty("missing", not present)
        repolish(self.title)
        self.fader.meter.dimmed = eff_mute
        solo_muted = bool(eff_mute and not s["mute"])
        if self.mute.property("soloMuted") != solo_muted:
            self.mute.setProperty("soloMuted", solo_muted)
            repolish(self.mute)
        self.updating = False


class BusStrip(QFrame):
    def __init__(self, win, bid):
        super().__init__()
        self.win, self.bid = win, bid
        self.setObjectName("bus")
        self.setMinimumWidth(72)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        self.name = plain_label(bid)
        self.name.setObjectName("busName")
        self.name.setAlignment(Qt.AlignCenter)
        self.name.setProperty("bank", bid[0])
        lay.addWidget(self.name)
        self.dev = plain_label()
        self.dev.setObjectName("busDev")
        self.dev.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.dev)
        self.fader = Fader(lambda v: win.send({"buses": {bid: {"gain_db": v}}}))
        lay.addWidget(self.fader, 1)
        lay.addWidget(self.fader.value_label)
        self.mute = tool("Mute", "mute", "Mute this bus")
        self.mute.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.mute.toggled.connect(self._on_mute)
        self.reset = tool("⟳", "reset", "<b>Reset</b><br>Reopens this bus's device and restarts its "
                          "audio path. Use it when the bus goes silent.", checkable=False)
        self.reset.setFixedWidth(BTN_W)
        self.reset.clicked.connect(lambda: win.reset({"buses": [bid]}))
        row = QHBoxLayout()
        row.setSpacing(BTN_GAP)
        row.addWidget(self.mute, 1)
        row.addWidget(self.reset)
        lay.addLayout(row)
        self.updating = False

    def _on_mute(self, on):
        if not self.updating:
            self.win.send({"buses": {self.bid: {"mute": on}}})

    def update_from(self, b, snap):
        self.updating = True
        self.fader.set_from_engine(b["gain_db"])
        self.fader.value_label.setText(fmt_db(self.fader.db()))
        self.mute.setChecked(b["mute"])
        inv = snap["inventory"]
        dev = b.get("device")
        pool = inv["hw_sinks"] if self.bid.startswith("A") else inv["virtual_sources"]
        desc = next((d["description"] for d in pool if d["name"] == dev), None)
        text = "not assigned" if dev is None else (desc or "unplugged")
        self.dev.setText(self.dev.fontMetrics().elidedText(text, Qt.ElideRight, 68))
        self.dev.setToolTip(plain_tip(desc or dev or "Pick a device under Hardware Out"))
        self.fader.meter.dimmed = b["mute"]
        self.updating = False


# ================================================================ apps panel

def icon_from(name, fallback="application-x-executable"):
    if name and os.path.isabs(name) and os.path.exists(name):
        return QIcon(name)
    icon = QIcon.fromTheme(name or "")
    return icon if not icon.isNull() else QIcon.fromTheme(fallback)


def device_choices(snap, kind):
    """[(node name or None, label)] for an app's output ('out') or input ('in')."""
    st, lay, inv = snap["state"], snap["layout"], snap["inventory"]
    out = [(None, "System default")]
    if kind == "out":
        for sid in lay["virtual_strips"]:
            s = st["strips"].get(sid, {})
            if s.get("sink"):
                out.append((s["sink"], s.get("label") or s["sink"]))
        out += [(d["name"], f"{d['description']} (direct)") for d in inv["hw_sinks"]]
    else:
        out += [(d["name"], d["description"]) for d in inv["virtual_sources"]]
        out += [(d["name"], d["description"]) for d in inv["hw_sources"]]
    return out


def device_label(snap, name):
    inv = snap["inventory"]
    for d in (inv["hw_sinks"] + inv["virtual_sinks"] + inv["hw_sources"]
              + inv["virtual_sources"]):
        if d["name"] == name:
            return d["description"]
    return name


def missing_devices(snap):
    """Names of the hardware devices Sluice is set to use that aren't there."""
    if not snap:
        return []
    st, lay, inv = snap["state"], snap["layout"], snap.get("inventory") or {}
    if "hw_sinks" not in inv or "hw_sources" not in inv:
        return []   # the engine is still starting
    pairs = [(st["buses"].get(b, {}).get("device"), "hw_sinks") for b in lay["hw_buses"]]
    pairs += [(st["strips"].get(s, {}).get("source"), "hw_sources") for s in lay["hw_strips"]]
    out = []
    for name, pool in pairs:
        if name and name not in {d["name"] for d in inv[pool]}:
            # alsa_output.usb-Maker_Model-00.analog-stereo -> Maker Model
            short = name.split(".")[1] if name.count(".") >= 2 else name
            short = short.removeprefix("usb-").rsplit("-", 1)[0].replace("_", " ")
            if short not in out:
                out.append(short)
    return out


class DeviceCombo(NoWheelCombo):
    """Output or input picker for one app; sends the choice to the engine."""

    def __init__(self, on_pick):
        super().__init__()
        self.on_pick = on_pick
        self._sig = None
        self.setFixedWidth(COMBO_W)
        self.activated.connect(lambda i: self.on_pick(self.itemData(i)))

    def update_choices(self, choices, current):
        names = [n for n, _ in choices]
        labels = [lab for _, lab in choices]
        if current and current not in names:
            names.append(current)
            labels.append(f"{current} (unplugged)")
        sig = (tuple(names), tuple(labels), current)
        if sig == self._sig:
            return
        self._sig = sig
        self.blockSignals(True)
        self.clear()
        for n, lab in zip(names, labels):
            self.addItem(lab, n)
        self.setCurrentIndex(names.index(current) if current in names else 0)
        self.blockSignals(False)


class AppRow(QFrame):
    def __init__(self, panel, rid, rule):
        super().__init__()
        self.setObjectName("strip")
        self.rid = rid
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(12)
        ic = QLabel()
        ic.setPixmap(icon_from(rule.get("icon")).pixmap(32, 32))
        ic.setFixedSize(34, 34)
        h.addWidget(ic)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.name = plain_label(rule["name"])
        set_tone(self.name, bold=True)
        names.addWidget(self.name)
        self.status = plain_label()
        set_tone(self.status, "muted", small=True)
        names.addWidget(self.status)
        h.addLayout(names, 1)
        for label, kind in (("Output", "out"), ("Input", "in")):
            col = QVBoxLayout()
            col.setSpacing(2)
            t = QLabel(label.upper())
            t.setObjectName("sectionTitle")
            col.addWidget(t)
            combo = DeviceCombo(lambda dev, k=kind: panel.win.send(
                {"app_rules": {rid: {"output" if k == "out" else "input": dev}}}))
            col.addWidget(combo)
            h.addLayout(col)
            setattr(self, "out_combo" if kind == "out" else "in_combo", combo)
        rm = QToolButton()
        rm.setIcon(QIcon.fromTheme("list-remove"))
        rm.setText("✕")
        rm.setFixedSize(BTN_H + 4, BTN_H + 4)
        rm.setToolTip("Remove from the list (the app itself stays installed)")
        rm.clicked.connect(lambda: panel.win.send({"app_rules": {rid: None}}))
        h.addWidget(rm, 0, Qt.AlignBottom)

    def update_from(self, rule, st, snap):
        bits = []
        if st.get("playing"):
            outs = ", ".join(device_label(snap, d) for d in st.get("outputs", [])) or "…"
            bits.append(f"▶ playing on {outs}")
        if st.get("muted"):
            bits.append("muted by the desktop or the app")
        if st.get("recording"):
            ins = ", ".join(device_label(snap, d) for d in st.get("inputs", [])) or "…"
            bits.append(f"● recording from {ins}")
        self.status.setText("   ".join(bits) if bits else "not playing right now – settings apply when it does")
        set_tone(self.status, "warn" if st.get("muted") else "good" if bits else "muted")
        self.out_combo.update_choices(device_choices(snap, "out"), rule.get("output"))
        self.in_combo.update_choices(device_choices(snap, "in"), rule.get("input"))


class WindowRow(QFrame):
    """One playing/recording window of an app, with its own output or input."""

    def __init__(self, panel, rid, row):
        super().__init__()
        self.setObjectName("windowRow")
        self.rid, self.wid, self.dir = rid, row["id"], row["dir"]
        h = QHBoxLayout(self)
        h.setContentsMargins(58, 4, 12, 4)
        h.setSpacing(12)
        arrow = QLabel("↳")
        arrow.setObjectName("arrow")
        h.addWidget(arrow)
        names = QVBoxLayout()
        names.setSpacing(1)
        self.name = plain_label()
        names.addWidget(self.name)
        self.status = plain_label()
        set_tone(self.status, "muted", small=True)
        names.addWidget(self.status)
        h.addLayout(names, 1)
        col = QVBoxLayout()
        col.setSpacing(2)
        t = QLabel("THIS WINDOW'S " + ("OUTPUT" if self.dir == "out" else "INPUT"))
        t.setObjectName("sectionTitle")
        col.addWidget(t)
        self.combo = DeviceCombo(lambda dev: panel.win.send(
            {"app_windows": {rid: {self.wid: {"device": dev}}}}))
        col.addWidget(self.combo)
        h.addLayout(col)
        if self.dir == "out":   # line up under the app row's Output column
            spacer = QWidget()
            spacer.setFixedWidth(COMBO_W)
            h.addWidget(spacer)
        rm = QToolButton()
        rm.setText("✕")
        rm.setFixedSize(BTN_H + 4, BTN_H + 4)
        rm.setToolTip("Remove this row: the window follows the app's own choice again")
        rm.clicked.connect(lambda: panel.win.send({"app_windows": {rid: {self.wid: None}}}))
        h.addWidget(rm, 0, Qt.AlignBottom)

    def update_from(self, row, rule, snap):
        icon = "▶" if self.dir == "out" else "●"
        self.name.setText(f"{icon}  {row['label']}")
        self.name.setToolTip(plain_tip(row.get("media") or ""))
        if row["active"]:
            cur = ", ".join(device_label(snap, d) for d in row["current"]) or "…"
            self.status.setText(("playing on " if self.dir == "out" else "recording from ") + cur)
            set_tone(self.status, "good")
        else:
            self.status.setText(f"stopped – this row closes in {row['expires_in']} s "
                                "unless it plays again")
            set_tone(self.status, "warn")
        kind = "out" if self.dir == "out" else "in"
        default = rule.get("output" if kind == "out" else "input")
        dl = device_label(snap, default) if default else "System default"
        choices = [(None, f"App default ({dl})")] + [
            c for c in device_choices(snap, kind) if c[0] is not None]
        self.combo.update_choices(choices, row.get("device"))


class AddAppDialog(QDialog):
    """Pick installed apps to add to Sluice's app list."""

    def __init__(self, win, exclude):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Add apps to Sluice")
        self.resize(520, 600)
        lay = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search installed apps…")
        self.search.setClearButtonEnabled(True)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setIconSize(QSize(28, 28))
        self.list.setObjectName("appList")
        lay.addWidget(self.list, 1)
        for a in AR.installed_apps():
            if a["desktop_id"] in exclude:
                continue
            it = QListWidgetItem(icon_from(a["icon"]), a["name"])
            it.setData(Qt.UserRole, a["desktop_id"])
            it.setToolTip(plain_tip(f"{a['comment']}\n{a['desktop_id']}".strip()))
            self.list.addItem(it)
        self.search.textChanged.connect(self._filter)
        self.list.itemDoubleClicked.connect(lambda *_: self._add())
        bb = QDialogButtonBox()
        self.add_btn = bb.addButton("Add selected", QDialogButtonBox.AcceptRole)
        bb.addButton(QDialogButtonBox.Cancel)
        bb.accepted.connect(self._add)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.search.setFocus()

    def _filter(self, text):
        t = text.lower().strip()
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(bool(t) and t not in it.text().lower()
                         and t not in it.data(Qt.UserRole).lower())

    def _add(self):
        ids = [it.data(Qt.UserRole) for it in self.list.selectedItems() if not it.isHidden()]
        if ids:
            self.win.send({"add_apps": [{"desktop_id": d} for d in ids]})
            self.win.tabs.setCurrentWidget(self.win.apps_panel)
        self.accept()


class AppsPanel(QWidget):
    """Your app list: installed apps with a chosen output and input each.
    The routing engine applies them whenever the app plays or records, also
    after a restart. Uninstalled apps drop off the list by themselves."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 0)
        outer.setSpacing(10)

        top = QHBoxLayout()
        hint = QLabel("Choose an output and an input for each app. Sluice applies them every "
                      "time the app plays or records, and keeps them after restarts. "
                      "“System default” leaves that side alone.")
        hint.setWordWrap(True)
        set_tone(hint, "muted")
        top.addWidget(hint, 1)
        add = QPushButton("Add app…")
        add.setIcon(QIcon.fromTheme("list-add"))
        add.clicked.connect(self.open_picker)
        top.addWidget(add, 0, Qt.AlignTop)
        outer.addLayout(top)

        self.unlisted_box = QFrame()
        self.unlisted_box.setObjectName("section")
        ul = QVBoxLayout(self.unlisted_box)
        ul.setContentsMargins(10, 8, 10, 10)
        t = QLabel("PLAYING NOW, NOT IN YOUR LIST")
        t.setObjectName("sectionTitle")
        ul.addWidget(t)
        self.unlisted_rows = QHBoxLayout()
        self.unlisted_rows.setSpacing(8)
        ul.addLayout(self.unlisted_rows)
        outer.addWidget(self.unlisted_box)

        sec = QFrame()
        sec.setObjectName("section")
        sl = QVBoxLayout(sec)
        sl.setContentsMargins(10, 8, 10, 10)
        t = QLabel("YOUR APPS")
        t.setObjectName("sectionTitle")
        sl.addWidget(t)
        self.rows_widget = QWidget()
        self.rows = QVBoxLayout(self.rows_widget)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(6)
        self.rows.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(self.rows_widget)
        sl.addWidget(scroll, 1)
        self.empty = QLabel("No apps yet. Click “Add app…” to pick from your installed apps.")
        set_tone(self.empty, "muted")
        self.empty.setContentsMargins(16, 16, 16, 16)
        sl.addWidget(self.empty)
        outer.addWidget(sec, 1)

        self.row_widgets = {}
        self.boxes = {}
        self.win_rows = {}
        self.rule_ids = None
        self.unlisted_sig = None

    def open_picker(self):
        listed = set()
        if self.win.snap:
            listed = {r["desktop_id"] for r in self.win.snap["state"].get("app_rules", {}).values()}
        AddAppDialog(self.win, listed).exec()

    def update_from(self, snap):
        rules = snap["state"].get("app_rules", {})
        order = sorted(rules, key=lambda r: rules[r]["name"].lower())
        if tuple(order) != self.rule_ids:
            self.rule_ids = tuple(order)
            for box in self.boxes.values():
                box.deleteLater()
            self.row_widgets, self.boxes, self.win_rows = {}, {}, {}
            for i, rid in enumerate(order):
                box = QWidget()
                bl = QVBoxLayout(box)
                bl.setContentsMargins(0, 0, 0, 0)
                bl.setSpacing(2)
                w = self.row_widgets[rid] = AppRow(self, rid, rules[rid])
                bl.addWidget(w)
                self.boxes[rid] = box
                self.win_rows[rid] = {}
                self.rows.insertWidget(i, box)
        self.empty.setVisible(not rules)
        status = snap.get("app_status", {})
        windows = snap.get("app_windows", {})
        for rid, w in self.row_widgets.items():
            w.update_from(rules[rid], status.get(rid, {}), snap)
            rows = windows.get(rid, [])
            have = self.win_rows[rid]
            ids = [r["id"] for r in rows]
            if list(have) != ids:
                for wr in have.values():
                    wr.deleteLater()
                have.clear()
                for r in rows:
                    wr = have[r["id"]] = WindowRow(self, rid, r)
                    self.boxes[rid].layout().addWidget(wr)
            for r in rows:
                have[r["id"]].update_from(r, rules[rid], snap)

        unlisted = snap.get("unlisted", [])
        sig = tuple((u["desktop_id"], u["stream"]) for u in unlisted)
        if sig != self.unlisted_sig:
            self.unlisted_sig = sig
            while self.unlisted_rows.count():
                item = self.unlisted_rows.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            for u in unlisted:
                b = QPushButton(f"  {u['name']}   + Add")
                b.setIcon(icon_from(u.get("icon")))
                b.setToolTip("Add to your app list, keeping where it plays now")
                b.clicked.connect(lambda _=False, x=u: self.win.send(
                    {"add_apps": [{"desktop_id": x["desktop_id"], "stream": x["stream"]}]}))
                self.unlisted_rows.addWidget(b)
            self.unlisted_rows.addStretch(1)
        self.unlisted_box.setVisible(bool(unlisted))


class SetupDialog(QDialog):
    """First-run setup: asks before each per-user step (see sluice/setup.py)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Set up Sluice")
        self.setWindowIcon(app_icon())
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        head = QLabel("<b>Welcome to Sluice.</b> Choose what to set up for your user. "
                      "Nothing here needs admin rights.")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.boxes, self.results = {}, {}
        for st in SETUP.STEPS:
            done = st["done"]()
            cb = QCheckBox(st["title"] + ("   ✔ already done" if done else ""))
            cb.setChecked(not done)
            cb.setEnabled(not done)
            f = cb.font()
            f.setBold(True)
            cb.setFont(f)
            lay.addWidget(cb)
            d = QLabel(st["detail"])
            d.setWordWrap(True)
            d.setContentsMargins(24, 0, 0, 0)
            set_tone(d, "muted", small=True)
            lay.addWidget(d)
            r = QLabel()
            r.setContentsMargins(24, 0, 0, 0)
            r.hide()
            lay.addWidget(r)
            self.boxes[st["id"]], self.results[st["id"]] = cb, r
        self.status = plain_label()
        set_tone(self.status, "muted")
        lay.addWidget(self.status)
        bb = QDialogButtonBox()
        self.go = bb.addButton("Set up", QDialogButtonBox.AcceptRole)
        self.later = bb.addButton("Not now", QDialogButtonBox.RejectRole)
        self.go.clicked.connect(self._run)
        self.later.clicked.connect(self.reject)
        lay.addWidget(bb)
        self.bb = bb
        self._queue = []
        self._thread = None
        if not any(cb.isEnabled() for cb in self.boxes.values()):
            self.status.setText("Everything is already set up.")
            self.go.hide()
            self.later.setText("Close")

    def _run(self):
        import threading
        ids = [k for k, cb in self.boxes.items() if cb.isEnabled() and cb.isChecked()]
        if not ids:
            SETUP.mark_done([])
            self.accept()
            return
        for cb in self.boxes.values():
            cb.setEnabled(False)
        self.go.setEnabled(False)
        self.later.setEnabled(False)
        self.status.setText("Working… (the sound may drop for a moment)")

        def work():
            res = SETUP.apply_steps(ids, report=lambda *_: None)
            self._queue.append(res)
        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()
        self._poll = QTimer(self, interval=150)
        self._poll.timeout.connect(self._check)
        self._poll.start()

    def _check(self):
        if not self._queue:
            return
        self._poll.stop()
        res = self._queue.pop()
        failed = False
        for k, err in res.items():
            r = self.results[k]
            r.setText("✔ done" if err is None else f"✘ {err}")
            set_tone(r, "good" if err is None else "warn")
            r.show()
            failed = failed or err is not None
        self.status.setText("Some steps failed; you can retry from ☰ → Setup…" if failed
                            else "All set. Sluice is ready.")
        self.later.setText("Close")
        self.later.setEnabled(True)


class UsbResetDialog(QDialog):
    """Restart a USB controller, for when it died and took the audio devices
    plugged into it along (see sluice/usbreset.py). Needs the admin password."""

    def __init__(self, win):
        super().__init__(win if win.isVisible() else None)
        self.win = win
        self.proc = None
        self.setWindowTitle("Reset USB")
        self.setWindowIcon(app_icon())
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        head = QLabel("If a USB headset or interface is plugged in but shows as "
                      "<i>unplugged</i>, its USB controller may have stopped responding. "
                      "Resetting it is like unplugging everything on it and plugging it "
                      "back in. Your Sluice routing is kept.")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.missing = plain_label()
        self.missing.setWordWrap(True)
        lay.addWidget(self.missing)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.currentRowChanged.connect(self._on_pick)
        lay.addWidget(self.list, 1)
        self.note = plain_label()
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        bb = QDialogButtonBox()
        self.go = bb.addButton("Reset…", QDialogButtonBox.ActionRole)
        self.close_btn = bb.addButton("Close", QDialogButtonBox.RejectRole)
        self.go.clicked.connect(self._run)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.refresh()

    def refresh(self, keep=None):
        self.items = USB.controllers()
        gone = missing_devices(self.win.snap)
        self.missing.setText("Missing now: " + ", ".join(gone) if gone
                             else "All the devices Sluice uses are connected.")
        self.list.clear()
        for c in self.items:
            names = ", ".join(d["name"] for d in c["devices"]) or "nothing connected"
            item = QListWidgetItem(f"Controller {c['addr'][5:]}"
                                   + ("  ⚠ stopped responding" if c["dead"] else "")
                                   + f"\n{names}")
            self.list.addItem(item)
        rows = [i for i, c in enumerate(self.items) if c["addr"] == keep] \
            or [i for i, c in enumerate(self.items) if c["dead"]]
        self.list.setCurrentRow(rows[0] if rows else -1)
        self._on_pick(self.list.currentRow())

    def _on_pick(self, i):
        if USB.root_helper() is None:
            self.go.setEnabled(False)
            self._say("Reset USB isn't set up. Run the Sluice installer again and tick "
                      "“Allow Reset USB”.", "warn")
            return
        self.go.setEnabled(0 <= i < len(self.items) and self.proc is None)
        if not 0 <= i < len(self.items):
            self._say("Pick the controller to reset." if self.items
                      else "No USB controllers found.", "muted")
        elif any(d["input"] for d in self.items[i]["devices"]):
            self._say("⚠ Your keyboard or mouse may be on this controller. It will stop "
                      "for a few seconds, and stay off if the reset fails.", "warn")
        elif self.items[i]["devices"]:
            self._say("Everything listed on it will disconnect for a few seconds.", "muted")
        else:
            self._say("", "muted")

    def _say(self, text, tone):
        self.note.setText(text)
        set_tone(self.note, tone)

    def _run(self):
        i = self.list.currentRow()
        if self.proc is not None or not 0 <= i < len(self.items):
            return
        helper = USB.root_helper()
        if helper is None or not shutil.which("pkexec"):
            self._say("✘ This needs pkexec (package: polkit).", "warn")
            return
        self.addr = self.items[i]["addr"]
        self.go.setEnabled(False)
        self.list.setEnabled(False)
        self.close_btn.setEnabled(False)
        self._say("Waiting for your password, then resetting (up to a minute)…", "muted")
        self.proc = QProcess(self)
        self.proc.finished.connect(self._done)
        self.proc.errorOccurred.connect(self._error)
        self.proc.start("pkexec", ["/usr/bin/python3", "-I", helper,
                                   "--reset", self.addr])

    def _error(self, err):
        if err == QProcess.FailedToStart:
            self._finish("✘ Could not start pkexec.", "warn")

    def _done(self, code, _status):
        out = bytes(self.proc.readAllStandardOutput()).decode(errors="replace").strip()
        if code == 126:
            self._finish("Cancelled. Nothing was changed.", "muted")
        elif code == 127:
            self._finish("✘ Not allowed: the admin password was not accepted.", "warn")
        elif code != 0:
            self._finish("✘ " + (out or "The reset failed."), "warn")
        else:
            # give PipeWire and the engine a moment to pick the devices up again
            self._say("Restarted. Waiting for the audio devices…", "muted")
            self._tries = 0
            self._wait_devices()

    def _wait_devices(self):
        gone = missing_devices(self.win.snap)
        self._tries += 1
        if gone and self._tries < 20:
            QTimer.singleShot(500, self._wait_devices)
        elif gone:
            self._finish("The controller was restarted, but these are still missing: "
                         + ", ".join(gone) + ". Check that they are switched on, or try "
                         "another USB port.", "warn")
        else:
            self._finish("✔ Done. All the devices Sluice uses are connected.", "good")

    def _finish(self, text, tone):
        self.proc = None
        self.list.setEnabled(True)
        self.close_btn.setEnabled(True)
        self.refresh(keep=self.addr)
        self._say(text, tone)
        self.win.check_usb(force=True)

    def reject(self):
        if self.proc is None:   # not halfway through a reset
            super().reject()


class LayoutDialog(QDialog):
    def __init__(self, win, st):
        super().__init__(win)
        self.setWindowTitle("Sluice settings")
        form = QFormLayout(self)
        note = QLabel("Virtual inputs and B buses follow the virtual devices "
                      "PipeWire has. Change those by running the installer again, "
                      "or with <tt>sluice-setup --inputs 4 --outputs 2</tt>.")
        note.setWordWrap(True)
        form.addRow(note)
        hw = QSpinBox()
        hw.setRange(1, C.MAX_HW_STRIPS)
        hw.setValue(st["hw_strip_count"])
        hw.valueChanged.connect(lambda v: win.send({"hw_strip_count": v}))
        form.addRow("Hardware input strips", hw)
        a = QSpinBox()
        a.setRange(1, C.MAX_HW_BUSES)
        a.setValue(st["hw_bus_count"])
        a.valueChanged.connect(lambda v: win.send({"hw_bus_count": v}))
        form.addRow("Hardware out buses (A)", a)
        sep = QLabel("<b>Apps</b>")
        form.addRow(sep)
        linger = QSpinBox()
        linger.setRange(5, 3600)
        linger.setSuffix(" s")
        linger.setValue(int(st.get("settings", {}).get("window_linger_s", 30)))
        linger.setToolTip("When two or more windows of an app play at once, each gets "
                          "its own row. A window that stops keeps its row (and its "
                          "choice) this long, in case it plays again.")
        linger.valueChanged.connect(lambda v: win.send({"settings": {"window_linger_s": v}}))
        form.addRow("Keep a stopped window's row for", linger)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.accept)
        form.addRow(bb)


# ==================================================================== window

class Section(QFrame):
    def __init__(self, title, vertical=False):
        super().__init__()
        self.setObjectName("section")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 10)
        outer.setSpacing(8)
        t = QLabel(title)
        t.setObjectName("sectionTitle")
        outer.addWidget(t)
        self.box = QVBoxLayout() if vertical else QHBoxLayout()
        self.box.setSpacing(8)
        outer.addLayout(self.box, 1)

    def clear(self):
        while self.box.count():
            item = self.box.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
            elif item.layout():
                lay = item.layout()
                while lay.count():
                    x = lay.takeAt(0).widget()
                    if x:
                        x.deleteLater()


class MixerWindow(QMainWindow):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setWindowTitle("Sluice")
        self.setWindowIcon(app_icon())
        # show tooltips even when the window isn't focused (e.g. opened from the tray)
        self.setAttribute(Qt.WA_AlwaysShowToolTips, True)
        self.resize(1560, 760)
        self.snap = None
        self.layout_sig = None
        self.strips, self.buses, self.hw_out_pickers = {}, {}, {}
        self.outbox = {}
        self.send_timer = QTimer(self, singleShot=True, interval=SEND_INTERVAL_MS)
        self.send_timer.timeout.connect(self._flush)
        self.conn = None
        self.signal_id = 0
        self.quitting = False

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        bar = QHBoxLayout()
        self.add_btn = QPushButton("Add app…")
        self.add_btn.setIcon(QIcon.fromTheme("list-add"))
        self.add_btn.setToolTip("Add an installed app and choose its output and input")
        self.add_btn.clicked.connect(lambda: self.apps_panel.open_picker())
        bar.addWidget(self.add_btn)
        bar.addStretch(1)
        title = QLabel("SLUICE")
        f = QFont()
        f.setBold(True)
        f.setPointSize(13)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 3)
        title.setFont(f)
        bar.addWidget(title)
        bar.addStretch(1)
        self.engine_dot = QLabel("●")
        self.engine_dot.setObjectName("engineDot")
        bar.addWidget(self.engine_dot)
        menu_btn = QToolButton()
        menu_btn.setIcon(QIcon.fromTheme("application-menu"))
        menu_btn.setPopupMode(QToolButton.InstantPopup)
        menu_btn.setObjectName("menu")
        m = QMenu(menu_btn)
        m.addAction("Settings…", self.show_layout_dialog)
        m.addAction("Setup…", lambda: SetupDialog(self).exec())
        m.addAction("Open qpwgraph", self.open_qpwgraph)
        m.addAction("Open Volume Control (pavucontrol)", self.open_pavucontrol)
        m.addAction("Reset all devices", self.reset_all)
        m.addAction("Reset USB…", self.show_usb_reset)
        m.addAction("Restart routing engine", self.restart_engine)
        m.addSeparator()
        m.addAction("About Sluice", self.show_about)
        m.addAction("Quit (routing keeps running)", self.app.quit_app)
        menu_btn.setMenu(m)
        bar.addWidget(menu_btn)
        root.addLayout(bar)

        self.banner = QWidget()
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(0, 0, 0, 0)
        msg = QLabel("The routing engine isn't running, so nothing is routed.")
        msg.setObjectName("banner")
        bl.addWidget(msg, 1)
        start = QPushButton("Start engine")
        start.clicked.connect(self.start_engine)
        bl.addWidget(start)
        root.addWidget(self.banner)

        self.usb_banner = QWidget()
        ul = QHBoxLayout(self.usb_banner)
        ul.setContentsMargins(0, 0, 0, 0)
        self.usb_msg = plain_label()
        self.usb_msg.setObjectName("banner")
        self.usb_msg.setWordWrap(True)
        ul.addWidget(self.usb_msg, 1)
        fix = QPushButton("Reset USB…")
        fix.clicked.connect(self.show_usb_reset)
        ul.addWidget(fix)
        self.usb_banner.hide()
        self.usb_checked = 0.0
        self.usb_gone = None
        root.addWidget(self.usb_banner)

        self.muted_banner = QWidget()
        ml = QHBoxLayout(self.muted_banner)
        ml.setContentsMargins(0, 0, 0, 0)
        self.muted_msg = plain_label()
        self.muted_msg.setObjectName("banner")
        self.muted_msg.setWordWrap(True)
        ml.addWidget(self.muted_msg, 1)
        unmute = QPushButton("Unmute")
        unmute.clicked.connect(lambda: self.unmute_apps(muted_apps(self.snap)))
        ml.addWidget(unmute)
        self.muted_banner.hide()
        root.addWidget(self.muted_banner)

        body = QWidget()
        self.body = QHBoxLayout(body)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(10)
        self.hw_section = Section("HARDWARE INPUTS")
        self.virtual_section = Section("VIRTUAL INPUTS")
        right = QVBoxLayout()
        right.setSpacing(10)
        self.hwout_section = Section("HARDWARE OUT", vertical=True)
        self.master_section = Section("MASTER SECTION")
        right.addWidget(self.hwout_section)
        right.addWidget(self.master_section, 1)
        self.body.addWidget(self.hw_section)
        self.body.addWidget(self.virtual_section)
        self.body.addLayout(right, 1)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setFrameShape(QFrame.NoFrame)
        scroller.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroller.setWidget(body)
        self.apps_panel = AppsPanel(self)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(scroller, QIcon.fromTheme("audio-volume-high"), "Mixer")
        self.tabs.addTab(self.apps_panel, QIcon.fromTheme("applications-multimedia"), "Apps")
        self.tabs.currentChanged.connect(
            lambda i: self.add_btn.setVisible(self.tabs.widget(i) is not self.apps_panel))
        root.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        self.meters = MeterHelper(self.on_levels)
        self.meter_last = time.monotonic()
        self.meter_timer = QTimer(self, interval=33)
        self.meter_timer.timeout.connect(self.tick_meters)
        self.meter_timer.start()

        self.set_engine_up(False)
        self.watch = Gio.bus_watch_name(Gio.BusType.SESSION, C.ENGINE_BUS_NAME,
                                        Gio.BusNameWatcherFlags.NONE,
                                        self.on_engine_up, self.on_engine_down)

    # ------------------------------------------------------------ layout

    def rebuild(self, snap):
        lay = snap["layout"]
        for sec in (self.hw_section, self.virtual_section, self.hwout_section,
                    self.master_section):
            sec.clear()
        self.strips, self.buses, self.hw_out_pickers = {}, {}, {}
        for sid in lay["hw_strips"]:
            w = self.strips[sid] = Strip(self, sid, "hw")
            self.hw_section.box.addWidget(w)
        for sid in lay["virtual_strips"]:
            w = self.strips[sid] = Strip(self, sid, "virtual")
            self.virtual_section.box.addWidget(w)
        if not lay["virtual_strips"]:
            hint = QLabel("No virtual output devices found.\n"
                          "Virtual sinks you create in PipeWire\nshow up here.")
            set_tone(hint, "muted")
            self.virtual_section.box.addWidget(hint)
        for bid in lay["hw_buses"]:
            row = QHBoxLayout()
            lab = QLabel(bid)
            set_tone(lab, "busA")
            row.addWidget(lab)
            picker = DevicePicker(lambda n, b=bid: self.send({"buses": {b: {"device": n}}}))
            picker.setMinimumContentsLength(14)
            row.addWidget(picker, 1)
            self.hw_out_pickers[bid] = picker
            self.hwout_section.box.addLayout(row)
        for bid in lay["hw_buses"] + lay["virtual_buses"]:
            w = self.buses[bid] = BusStrip(self, bid)
            self.master_section.box.addWidget(w, 1)

    def apply_snapshot(self, snap):
        lay = snap["layout"]
        sig = json.dumps(lay, sort_keys=True)
        if sig != self.layout_sig:
            self.layout_sig = sig
            self.rebuild(snap)
        self.snap = snap
        st = snap["state"]
        bus_ids = lay["hw_buses"] + lay["virtual_buses"]
        eff = C.effective_mutes(st, [s for s in self.strips if s in st["strips"]])
        for sid, w in self.strips.items():
            w.update_from(st["strips"][sid], snap, bus_ids, eff.get(sid, False))
        for bid, w in self.buses.items():
            w.update_from(st["buses"][bid], snap)
        n_rules = len(st.get("app_rules", {}))
        self.tabs.setTabText(1, f"Apps ({n_rules})" if n_rules else "Apps")
        self.apps_panel.update_from(snap)
        inv = snap["inventory"]
        for bid, p in self.hw_out_pickers.items():
            p.update_devices(inv["hw_sinks"], st["buses"][bid].get("device"))
        self.update_meter_ports()
        self.app.tray.update_from(snap)
        self.check_muted()
        self.check_usb()

    def update_meter_ports(self):
        # The meters stay connected while Sluice runs, also when the window is
        # hidden: connecting/disconnecting them regroups PipeWire's clocks,
        # which made the devices blip each time the window opened or closed.
        if not self.snap:
            self.meters.stop()
            return
        nodes = self.snap["nodes"]
        ports = []
        for sid in self.strips:
            if f"strip.{sid}" in nodes:
                ports += [f"strip.{sid}.L", f"strip.{sid}.R"]
        for bid in self.buses:
            if f"bus.{bid}" in nodes:
                ports += [f"bus.{bid}.L", f"bus.{bid}.R"]
        self.meters.set_ports(ports)

    # ------------------------------------------------------------ meters

    def on_levels(self, levels):
        self.app.tray.on_levels(levels)
        for sid, w in self.strips.items():
            w.fader.meter.set_peaks(levels.get(f"strip.{sid}.L", 0.0),
                                    levels.get(f"strip.{sid}.R", 0.0))
        for bid, w in self.buses.items():
            w.fader.meter.set_peaks(levels.get(f"bus.{bid}.L", 0.0),
                                    levels.get(f"bus.{bid}.R", 0.0))

    def tick_meters(self):
        if not self.isVisible():
            return
        now = time.monotonic()
        dt, self.meter_last = now - self.meter_last, now
        for w in list(self.strips.values()) + list(self.buses.values()):
            if w.fader.meter.step(dt):
                w.fader.meter.update()

    # ------------------------------------------------------------ engine

    def set_engine_up(self, up):
        self.banner.setVisible(not up)
        if not up:
            self.muted_banner.hide()
        self.engine_dot.setProperty("up", bool(up))
        repolish(self.engine_dot)
        self.engine_dot.setToolTip("Routing engine running" if up
                                   else "Routing engine not running")

    def on_engine_up(self, conn, name, owner):
        self.conn = conn
        self.set_engine_up(True)
        self.signal_id = conn.signal_subscribe(
            owner, C.ENGINE_INTERFACE, "Changed", C.ENGINE_OBJECT_PATH, None,
            Gio.DBusSignalFlags.NONE, self.on_changed_signal)
        conn.call(C.ENGINE_BUS_NAME, C.ENGINE_OBJECT_PATH, C.ENGINE_INTERFACE,
                  "GetSnapshot", None, GLib.VariantType("(s)"),
                  Gio.DBusCallFlags.NONE, 3000, None, self.on_snapshot_reply)

    def on_engine_down(self, conn, name):
        if self.conn is not None and self.signal_id:
            self.conn.signal_unsubscribe(self.signal_id)
        self.signal_id = 0
        self.conn = None
        self.set_engine_up(False)
        self.meters.stop()
        self.app.tray.set_engine_up(False)

    def on_snapshot_reply(self, conn, res):
        try:
            (text,) = conn.call_finish(res).unpack()
        except GLib.Error as e:
            C.log(f"GetSnapshot failed: {e.message}")
            return
        self.apply_snapshot(json.loads(text))
        self.app.tray.set_engine_up(True)

    def on_changed_signal(self, conn, sender, path, iface, signal, params):
        self.apply_snapshot(json.loads(params.unpack()[0]))

    def send(self, patch):
        C.deep_merge(self.outbox, patch)
        if not self.send_timer.isActive():
            self.send_timer.start()

    def _flush(self):
        if not self.outbox or self.conn is None:
            self.outbox = {}
            return
        patch, self.outbox = self.outbox, {}
        self.conn.call(C.ENGINE_BUS_NAME, C.ENGINE_OBJECT_PATH, C.ENGINE_INTERFACE,
                       "Update", GLib.Variant("(s)", (json.dumps(patch),)), None,
                       Gio.DBusCallFlags.NONE, 3000, None, self._on_update_reply)

    def _on_update_reply(self, conn, res):
        try:
            conn.call_finish(res)
        except GLib.Error as e:
            C.log(f"Update failed: {e.message}")

    @staticmethod
    def systemctl(verb):
        subprocess.Popen(["systemctl", "--user", verb, C.ENGINE_UNIT])

    def start_engine(self):
        self.systemctl("start")

    def restart_engine(self):
        self.systemctl("restart")

    # ------------------------------------------------------------- menus

    def reset(self, what):
        self._flush()
        self.send({"reset": what})

    def reset_all(self):
        if not self.snap:
            return
        st = self.snap["state"]
        lay = self.snap["layout"]
        self.reset({"strips": [s for s in lay.get("hw_strips", []) + lay.get("virtual_strips", [])
                               if s in st["strips"]],
                    "buses": [b for b in lay.get("hw_buses", []) + lay.get("virtual_buses", [])
                              if b in st["buses"]]})

    def show_apps(self):
        self.tabs.setCurrentWidget(self.apps_panel)
        self.app.show_window()

    @staticmethod
    def _spawn(*candidates):
        for argv in candidates:
            if shutil.which(argv[0]):
                subprocess.Popen(argv)
                return

    def open_qpwgraph(self):
        self._spawn(["qpwgraph"], ["flatpak", "run", "org.rncbc.qpwgraph"])

    def open_pavucontrol(self):
        self._spawn(["pavucontrol"], ["pavucontrol-qt"])

    def show_about(self):
        QMessageBox.about(
            self, "About Sluice",
            f"<b>Sluice {__version__}</b> (KDE edition)<br><br>"
            "A strip-and-bus audio mixer for PipeWire.<br>"
            "Hardware and virtual inputs, A (hardware) and B (virtual) buses, "
            "faders, mute/solo and live meters.<br><br>"
            "Routing runs in <tt>sluice-engine.service</tt> and keeps working "
            "with this window closed.<br><br>by terrificobjects")

    def check_muted(self):
        """An app muted by the desktop is silent before it gets to a strip."""
        apps = muted_apps(self.snap)
        if apps:
            self.muted_msg.setText(muted_text(apps))
        self.muted_banner.setVisible(bool(apps))

    def unmute_apps(self, apps):
        self.send({"mute_apps": {a["key"]: False for a in apps}})

    def check_usb(self, force=False):
        """Say so when a device is missing because its USB controller died."""
        gone = missing_devices(self.snap)
        now = time.monotonic()
        if gone == self.usb_gone and not force and (not gone or now - self.usb_checked < 30):
            return
        self.usb_gone, self.usb_checked = gone, now
        dead = bool(gone) and any(c["dead"] for c in USB.controllers())
        if dead:
            self.usb_msg.setText("A USB controller stopped responding. Missing: "
                                 + ", ".join(gone) + ".")
        self.usb_banner.setVisible(dead)

    def show_usb_reset(self):
        UsbResetDialog(self).exec()

    def show_layout_dialog(self):
        if self.snap:
            LayoutDialog(self, self.snap["state"]).exec()

    # ------------------------------------------------------------ window

    def showEvent(self, ev):
        super().showEvent(ev)
        self.meter_last = time.monotonic()
        self.update_meter_ports()

    def closeEvent(self, ev):
        if self.send_timer.isActive():
            self.send_timer.stop()
            self._flush()
        if self.quitting or not QSystemTrayIcon.isSystemTrayAvailable():
            self.meters.stop()
            ev.accept()
            return
        # keep running in the tray; the meters stay connected (see update_meter_ports)
        self.hide()
        ev.ignore()


# ====================================================================== tray

class Tray(QSystemTrayIcon):
    """Quick access from the Plasma system tray: a graphical panel, or a plain
    menu where the panel can't be shown."""

    def __init__(self, app):
        super().__init__(app_icon())
        self.app = app
        self.setToolTip("Sluice mixer")
        self.menu = QMenu()
        win = app.win
        self.commands = {"open": app.show_window, "start": win.start_engine, "add": app.add_app,
                         "usb": win.show_usb_reset, "restart": win.restart_engine,
                         "quit": app.quit_app}
        self.flyout = Flyout.create(app, device_choices, icon_from, self.commands)
        self.icon = None
        if self.flyout is None:
            self.setContextMenu(self.menu)
        else:
            self.icon = TrayIcon(app.toggle_window, self.flyout.toggle)
        self.set_dark(app.dark)
        self.activated.connect(self._on_activated)
        # One handler for the whole menu, submenus included. The menu is rebuilt
        # often, and a callback per item would stay in memory every time.
        self.menu.triggered.connect(self._on_triggered)
        self.snap = None
        self.engine_up = False
        self._sig = None
        self._rebuild()

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.app.toggle_window()

    def show(self):
        (self.icon or super()).show()

    def hide(self):
        (self.icon or super()).hide()

    def set_dark(self, dark):
        if self.flyout is not None:
            self.flyout.backend.set_dark(dark)

    def on_levels(self, levels):
        if self.flyout is not None and self.flyout.visible():
            self.flyout.backend.update_levels(levels)

    def set_engine_up(self, up):
        if self.flyout is not None:
            self.flyout.backend.set_running(up)
        elif up != self.engine_up:
            self.engine_up = up
            self._rebuild()

    def update_from(self, snap):
        self.snap = snap
        self.engine_up = True
        if self.flyout is not None:
            self.flyout.backend.update(snap)
            self.flyout.backend.set_running(True)
            return
        st, lay = snap["state"], snap["layout"]
        sig = json.dumps([lay, st.get("app_rules"), snap.get("app_status"),
                          [a["key"] for a in muted_apps(snap)],
                          [(r, [(w["id"], w["device"], w["active"]) for w in ws])
                           for r, ws in snap.get("app_windows", {}).items()],
                          {k: (v["label"], v["routes"], v["mute"]) for k, v in st["strips"].items()},
                          {k: v["mute"] for k, v in st["buses"].items()}], sort_keys=True)
        if sig != self._sig and not self.menu.isVisible():
            self._sig = sig
            self._rebuild()

    def _on_triggered(self, act):
        todo = act.data()
        if not todo:
            return
        kind, *rest = json.loads(todo)
        if kind == "send":           # the change to make once switched on / off
            on, off = rest
            self.app.win.send(on if act.isChecked() else off)
        else:
            self.commands[kind]()

    @staticmethod
    def _command(menu, text, what, icon=None):
        act = menu.addAction(text)
        if icon is not None:
            act.setIcon(icon)
        act.setData(json.dumps([what]))

    @staticmethod
    def _choice(menu, text, checked, on, off=None):
        act = menu.addAction(text)
        act.setCheckable(True)
        act.setChecked(checked)
        act.setData(json.dumps(["send", on, on if off is None else off]))
        return act

    def _rebuild(self):
        m = self.menu
        old = m.findChildren(QMenu, options=Qt.FindDirectChildrenOnly)
        m.clear()
        for sub in old:   # clear() leaves submenus behind, and this runs often
            shiboken6.delete(sub)   # PySide never frees all of it with deleteLater()
        self._command(m, "Open Sluice Mixer", "open", app_icon())
        if not self.engine_up:
            self._command(m, "Start routing engine (stopped)", "start",
                          QIcon.fromTheme("media-playback-start"))
        snap = self.snap
        if snap and self.engine_up:
            st, lay = snap["state"], snap["layout"]
            for a in muted_apps(snap):
                patch = {"mute_apps": {a["key"]: False}}
                act = m.addAction(QIcon.fromTheme("audio-volume-muted"), f"Unmute {a['name']}")
                act.setData(json.dumps(["send", patch, patch]))
            m.addSection("Apps")
            rules = st.get("app_rules", {})
            status = snap.get("app_status", {})
            if not rules:
                a = m.addAction("No apps in your list yet")
                a.setEnabled(False)
            for rid in sorted(rules, key=lambda r: rules[r]["name"].lower()):
                r = rules[rid]
                s_ = status.get(rid, {})
                mark = " ▶" if s_.get("playing") else (" ●" if s_.get("recording") else "")
                sub = m.addMenu(icon_from(r.get("icon")), r["name"] + mark)
                for title, kind, field in (("Output", "out", "output"), ("Input", "in", "input")):
                    sub.addSection(title)
                    grp = QActionGroup(sub)
                    for name, label in device_choices(snap, kind):
                        grp.addAction(self._choice(sub, label, r.get(field) == name,
                                                   {"app_rules": {rid: {field: name}}}))
                wrows = snap.get("app_windows", {}).get(rid, [])
                if wrows:
                    sub.addSection("Windows")
                for wr in wrows:
                    kind = wr["dir"]
                    state = "" if wr["active"] else f"  (stopped, {wr['expires_in']} s)"
                    wm = sub.addMenu(("▶ " if kind == "out" else "● ") + wr["label"] + state)
                    grp = QActionGroup(wm)
                    choices = [(None, "App default")] + [
                        c for c in device_choices(snap, kind) if c[0] is not None]
                    for name, label in choices:
                        grp.addAction(self._choice(
                            wm, label, wr.get("device") == name,
                            {"app_windows": {rid: {wr["id"]: {"device": name}}}}))
            self._command(m, "Add app…", "add", QIcon.fromTheme("list-add"))
            m.addSection("Strips")
            bus_ids = lay["hw_buses"] + lay["virtual_buses"]
            for sid in lay["hw_strips"] + lay["virtual_strips"]:
                s = st["strips"].get(sid)
                if not s or (sid.startswith("hw") and not s.get("source")):
                    continue
                flags = " ".join(s["routes"]) or "—"
                sub = m.addMenu(f"{s['label']}   [{flags}]{'  (muted)' if s['mute'] else ''}")
                for bid in bus_ids:
                    routes = set(s["routes"])
                    self._choice(sub, f"Send to {bid}", bid in routes,
                                 {"strips": {sid: {"routes": sorted(routes | {bid})}}},
                                 {"strips": {sid: {"routes": sorted(routes - {bid})}}})
                sub.addSeparator()
                self._choice(sub, "Mute", s["mute"], {"strips": {sid: {"mute": True}}},
                             {"strips": {sid: {"mute": False}}})
            m.addSection("Buses")
            for bid in bus_ids:
                b = st["buses"][bid]
                if not b.get("device"):
                    continue
                self._choice(m, f"Mute {bid}", b["mute"], {"buses": {bid: {"mute": True}}},
                             {"buses": {bid: {"mute": False}}})
        m.addSeparator()
        self._command(m, "Reset USB…", "usb")
        self._command(m, "Restart routing engine", "restart")
        self._command(m, "Quit tray (routing keeps running)", "quit")


# ======================================================================= app

class SluiceApp(QApplication):
    def __init__(self, argv):
        super().__init__(argv)
        self.setApplicationName("Sluice")
        self.setDesktopFileName(C.APP_ID)
        self.setQuitOnLastWindowClosed(False)
        self.setStyle("Fusion")
        self.tray = None
        self.apply_theme()
        self.styleHints().colorSchemeChanged.connect(lambda *_: self.apply_theme())
        self.win = MixerWindow(self)
        self.tray = Tray(self)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def apply_theme(self):
        """Follow the system's light/dark setting (Plasma's color scheme)."""
        dark = self.styleHints().colorScheme() != Qt.ColorScheme.Light
        forced = os.environ.get("SLUICE_THEME")   # testing aid: "light" or "dark"
        if forced in THEMES:
            dark = forced == "dark"
        self.dark = dark
        if self.tray is not None:
            self.tray.set_dark(dark)
        T.clear()
        T.update(THEMES["dark" if dark else "light"])
        pal = QPalette()
        for role, key in ((QPalette.Window, "window"), (QPalette.WindowText, "text"),
                          (QPalette.Base, "base"), (QPalette.AlternateBase, "section"),
                          (QPalette.Text, "text"), (QPalette.Button, "button"),
                          (QPalette.ButtonText, "text"), (QPalette.Highlight, "highlight"),
                          (QPalette.ToolTipBase, "tooltip"), (QPalette.ToolTipText, "text"),
                          (QPalette.PlaceholderText, "faint")):
            pal.setColor(role, QColor(T[key]))
        pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
        self.setPalette(pal)
        self.setStyleSheet(STYLE.format(**T))
        for w in self.allWidgets():
            w.update()

    def show_window(self):
        if self.win.isMinimized():
            self.win.showNormal()
        self.win.show()
        self.win.raise_()
        self.win.activateWindow()

    def add_app(self):
        self.win.tabs.setCurrentWidget(self.win.apps_panel)
        self.show_window()
        self.win.apps_panel.open_picker()

    def toggle_window(self):
        if self.win.isVisible():
            self.win.close()
        else:
            self.show_window()

    def quit_app(self):
        self.win.quitting = True
        self.win.close()
        self.tray.hide()
        self.quit()


class SingleInstance:
    """Only one Sluice window + tray per login. The first one owns a name on
    the session bus; a later launch asks it to show its window and exits."""

    PATH = "/io/sluice/Mixer"
    IFACE = "io.sluice.Mixer1"
    XML = (f"<node><interface name='{IFACE}'><method name='Show'>"
           "<arg type='s' name='activation_token' direction='in'/>"
           "</method></interface></node>")

    def __init__(self):
        self.app = None
        self.wanted = False   # asked to show before the window existed
        try:
            self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as e:
            C.log(f"no session bus ({e.message}); can't check for another Sluice")
            self.conn = None
            return
        # answer calls before owning the name, so none can get lost
        self.conn.register_object(
            self.PATH, Gio.DBusNodeInfo.new_for_xml(self.XML).interfaces[0],
            self._on_call, None, None)

    def acquire(self):
        """True if this is the only Sluice (or if there is no way to tell)."""
        if self.conn is None:
            return True
        try:
            (reply,) = self.conn.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "RequestName", GLib.Variant("(su)", (C.APP_ID, 4)),   # 4: don't queue
                GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 3000, None).unpack()
        except GLib.Error as e:
            C.log(f"RequestName failed: {e.message}")
            return True
        return reply in (1, 4)   # now the owner / already the owner

    def show_other(self):
        """Ask the running Sluice to come to the front."""
        # Wayland only lets a window raise itself with the launcher's token
        token = os.environ.get("XDG_ACTIVATION_TOKEN", "")
        try:
            self.conn.call_sync(C.APP_ID, self.PATH, self.IFACE, "Show",
                                GLib.Variant("(s)", (token,)), None,
                                Gio.DBusCallFlags.NO_AUTO_START, 5000, None)
            return True
        except GLib.Error as e:
            C.log(f"Sluice is already running but didn't answer: {e.message}")
            return False

    def attach(self, app):
        self.app = app
        if self.wanted:
            app.show_window()

    def _on_call(self, conn, sender, path, iface, method, params, invocation):
        (token,) = params.unpack()
        if token:
            os.environ["XDG_ACTIVATION_TOKEN"] = token   # Qt picks it up when raising
        self.wanted = True
        if self.app is not None:
            self.app.show_window()
        invocation.return_value(None)


def main():
    GLib.set_prgname(C.APP_ID)
    single = SingleInstance()
    if not os.environ.get("SLUICE_SCREENSHOT") and not single.acquire():
        ok = "--tray" in sys.argv or single.show_other()
        sys.exit(0 if ok else 1)
    app = SluiceApp(sys.argv)
    single.attach(app)
    # The Tray needs app.win; MixerWindow.apply_snapshot needs app.tray, so the
    # window only starts listening once both exist (bus watch fires async).
    if "--tray" not in sys.argv:
        app.show_window()
    if not os.environ.get("SLUICE_SCREENSHOT") and SETUP.needs_first_run():
        QTimer.singleShot(300, lambda: SetupDialog(app.win if app.win.isVisible() else None).exec())
    shot = os.environ.get("SLUICE_SCREENSHOT")
    if shot:  # testing aid: save the window as PNG, then quit
        delay = int(float(os.environ.get("SLUICE_SCREENSHOT_DELAY", "3")) * 1000)

        def grab():
            app.win.grab().save(shot)
            if os.environ.get("SLUICE_SCREENSHOT_APPS"):
                app.win.show_apps()

                def grab_apps():
                    app.win.grab().save(shot.replace(".png", "-apps.png"))
                    if os.environ.get("SLUICE_SCREENSHOT_PICKER"):
                        listed = {r["desktop_id"] for r in
                                  app.win.snap["state"].get("app_rules", {}).values()}
                        dlg = AddAppDialog(app.win, listed)
                        dlg.show()
                        QTimer.singleShot(600, lambda: (dlg.grab().save(
                            shot.replace(".png", "-picker.png")), app.quit_app()))
                    else:
                        app.quit_app()
                QTimer.singleShot(700, grab_apps)
            else:
                app.quit_app()
        QTimer.singleShot(delay, grab)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
