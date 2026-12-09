"""Sluice mixer window for KDE Plasma (Qt 6 / PySide6).

A port of the GTK 4 window. Like the original it is only a remote control:
every change goes to the routing engine (sluice-engine.service) over D-Bus,
and the window redraws from the engine's snapshots. Closing the window keeps
the routing running; the tray icon (Plasma system tray) stays for quick
access: where each app plays, strip routes/mute, bus mute.

Qt on Linux runs on the GLib main loop, so the engine's Gio D-Bus API and the
GLib-based meter helper are used as-is.
"""

import json
import os
import shutil
import subprocess
import sys
import time

from gi.repository import Gio, GLib
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QIcon,
                           QPainter, QPalette)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMenu, QMessageBox, QPushButton, QScrollArea,
                               QSizePolicy, QSlider, QSpinBox,
                               QSystemTrayIcon, QToolButton, QVBoxLayout,
                               QWidget)

from . import __version__
from . import common as C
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
STRIP_W = ROUTE_COLS * BTN_W + (ROUTE_COLS - 1) * BTN_GAP + 2 * STRIP_MARGIN + 2  # +2: 1px frame border

STYLE = """
QMainWindow, QDialog { background: #15171c; }
QWidget { color: #dfe3ea; font-size: 10pt; }
QFrame#section { background: #1c1f26; border: 1px solid #2a2f3a; border-radius: 8px; }
QLabel#sectionTitle { color: #8a93a6; font-weight: 600; letter-spacing: 1px; font-size: 8.5pt; }
QFrame#strip { background: #232733; border: 1px solid #303644; border-radius: 6px; }
QFrame#strip[kind="virtual"] { background: #232a33; border-color: #2f4152; }
QFrame#bus { background: #262331; border: 1px solid #3a3350; border-radius: 6px; }
QLineEdit#stripTitle { background: transparent; border: none; font-weight: 600;
    qproperty-alignment: AlignCenter; }
QLineEdit#stripTitle:focus { background: #11131a; border: 1px solid #4b84d6; }
QLabel#stripSub { color: #8a93a6; font-size: 8.5pt; }
QLabel#stripSub[apps="true"] { color: #7fd69a; }
QLabel#busName { font-weight: 700; font-size: 12pt; }
QLabel#busDev, QLabel#dbReadout { color: #9aa3b5; font-size: 8.5pt; }
QToolButton { background: #2d3240; border: 1px solid #3b4252; border-radius: 4px;
    padding: 0px; font-size: 10pt; }
QToolButton:hover { background: #363c4c; }
QToolButton#busA:checked { background: #2e7d4f; border-color: #44b072; color: white; }
QToolButton#busB:checked { background: #2c5f9e; border-color: #4b84d6; color: white; }
QToolButton#mute:checked { background: #b23a3a; border-color: #e05555; color: white; }
QToolButton#mute[soloMuted="true"] { border: 2px solid #e05555; }
QToolButton#solo:checked { background: #b8932a; border-color: #e3bd4a; color: #111; }
QComboBox { background: #2d3240; border: 1px solid #3b4252; border-radius: 4px; padding: 2px 6px; }
QComboBox QAbstractItemView { background: #232733; selection-background-color: #3b5f99; }
QSlider::groove:vertical { background: #0e1015; width: 6px; border-radius: 3px; }
QSlider::handle:vertical { background: #c9ced8; border: 1px solid #6d7484; height: 22px;
    margin: 0 -9px; border-radius: 3px; }
QSlider::handle:vertical:hover { background: #ffffff; }
QLabel#banner { background: #5a2a1f; color: #ffd9cf; padding: 6px 10px; border-radius: 6px; }
QPushButton { background: #2d3240; border: 1px solid #3b4252; border-radius: 4px; padding: 4px 10px; }
QPushButton:hover { background: #363c4c; }
"""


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


def output_targets(snap):
    """(sink name, label) for every output an app can go to: the virtual
    devices (Sluice strips) first, then hardware ("direct")."""
    st, lay, inv = snap["state"], snap["layout"], snap["inventory"]
    out = []
    for sid in lay["virtual_strips"]:
        s = st["strips"].get(sid, {})
        if s.get("sink"):
            out.append((s["sink"], s.get("label") or s["sink"]))
    for d in inv["hw_sinks"]:
        out.append((d["name"], f"{d['description']} (direct)"))
    return out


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
        p.fillRect(self.rect(), QColor(10, 13, 18))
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

class DevicePicker(QComboBox):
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
        self.setToolTip(labels[idx])
        self.updating = False

    def _on_selected(self, i):
        if not self.updating and 0 <= i < len(self.names):
            self.on_pick(self.names[i])


# ===================================================================== strip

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
            self.sub = QLabel()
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
        for b in (self.mute, self.solo):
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
            apps = [a["name"] for a in snap.get("apps", []) if sink in a["sinks"]]
            if apps:
                text = "▶ " + ", ".join(apps)
                self.sub.setToolTip("Playing here: " + ", ".join(apps)
                                    + f"\nPipeWire device: {sink}")
            else:
                text = sink
                self.sub.setToolTip(f"Nothing is playing here\nPipeWire device: {sink}")
            self.sub.setText(self.sub.fontMetrics().elidedText(text, Qt.ElideRight, 110))
            if self.sub.property("apps") != bool(apps):
                self.sub.setProperty("apps", bool(apps))
                repolish(self.sub)
            present = True
        self.title.setStyleSheet("" if present else "color: #6b7280;")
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
        self.name = QLabel(bid)
        self.name.setObjectName("busName")
        self.name.setAlignment(Qt.AlignCenter)
        self.name.setStyleSheet("color: #7fd69a;" if bid.startswith("A") else "color: #7fb0f0;")
        lay.addWidget(self.name)
        self.dev = QLabel()
        self.dev.setObjectName("busDev")
        self.dev.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.dev)
        self.fader = Fader(lambda v: win.send({"buses": {bid: {"gain_db": v}}}))
        lay.addWidget(self.fader, 1)
        lay.addWidget(self.fader.value_label)
        self.mute = tool("Mute", "mute", "Mute this bus")
        self.mute.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.mute.toggled.connect(self._on_mute)
        lay.addWidget(self.mute)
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
        self.dev.setToolTip(desc or dev or "Pick a device under Hardware Out")
        self.fader.meter.dimmed = b["mute"]
        self.updating = False


# ================================================================ apps panel

class AppsDialog(QDialog):
    """Like Windows' 'App volume and device preferences': every program
    playing sound, and where it plays."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Sluice – Apps")
        self.resize(560, 320)
        self.lay = QVBoxLayout(self)
        hint = QLabel("Choose where each program plays. Virtual A1–A3 go through "
                      "their Sluice strip; “direct” skips Sluice. WirePlumber "
                      "remembers the choice per program.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #8a93a6;")
        self.lay.addWidget(hint)
        self.rows_box = QVBoxLayout()
        self.lay.addLayout(self.rows_box)
        self.lay.addStretch(1)
        self.keys = None
        self.pickers = {}

    def update_from(self, snap):
        apps = snap.get("apps", [])
        keys = tuple(a["key"] for a in apps)
        targets = output_targets(snap)
        if keys != self.keys:
            self.keys = keys
            while self.rows_box.count():
                w = self.rows_box.takeAt(0).widget()
                if w:
                    w.deleteLater()
            self.pickers = {}
            if not apps:
                lab = QLabel("Nothing is playing sound right now.")
                lab.setStyleSheet("color: #8a93a6; padding: 12px;")
                self.rows_box.addWidget(lab)
            for a in apps:
                row = QFrame()
                row.setObjectName("strip")
                h = QHBoxLayout(row)
                ic = QLabel()
                icon = QIcon.fromTheme(a.get("icon") or "", QIcon.fromTheme("audio-x-generic"))
                ic.setPixmap(icon.pixmap(24, 24))
                h.addWidget(ic)
                names = QVBoxLayout()
                names.addWidget(QLabel(a["name"]))
                if a.get("app_name") and a["app_name"] != a["name"]:
                    sub = QLabel(f"plays as “{a['app_name']}”")
                    sub.setStyleSheet("color: #8a93a6; font-size: 8.5pt;")
                    names.addWidget(sub)
                h.addLayout(names, 1)
                combo = QComboBox()
                combo.setMinimumWidth(240)
                combo.activated.connect(
                    lambda i, k=a["key"], c=combo: self._pick(k, c, i))
                h.addWidget(combo)
                self.pickers[a["key"]] = combo
                self.rows_box.addWidget(row)
        for a in apps:
            combo = self.pickers[a["key"]]
            names = [n for n, _ in targets]
            labels = [lab for _, lab in targets]
            if len(a["sinks"]) == 1 and a["sinks"][0] in names:
                sel = names.index(a["sinks"][0])
            else:
                names.insert(0, None)
                labels.insert(0, "(several)" if a["sinks"] else "— not playing —")
                sel = 0
            sig = (tuple(names), tuple(labels), sel)
            if combo.property("sig") != repr(sig):
                combo.setProperty("sig", repr(sig))
                combo.blockSignals(True)
                combo.clear()
                for n, lab in zip(names, labels):
                    combo.addItem(lab, n)
                combo.setCurrentIndex(sel)
                combo.blockSignals(False)

    def _pick(self, key, combo, i):
        sink = combo.itemData(i)
        if sink:
            self.win.send({"move_apps": {key: sink}})


class LayoutDialog(QDialog):
    def __init__(self, win, st):
        super().__init__(win)
        self.setWindowTitle("Strips and buses")
        form = QFormLayout(self)
        note = QLabel("Virtual inputs (A1–A3) and B buses follow the virtual "
                      "devices PipeWire has, so they are not counted here.")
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
        self.apps_btn = QPushButton("Apps")
        self.apps_btn.setIcon(QIcon.fromTheme("applications-multimedia"))
        self.apps_btn.setToolTip("Choose where each program plays")
        self.apps_btn.clicked.connect(self.show_apps)
        bar.addWidget(self.apps_btn)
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
        bar.addWidget(self.engine_dot)
        menu_btn = QToolButton()
        menu_btn.setIcon(QIcon.fromTheme("application-menu"))
        menu_btn.setPopupMode(QToolButton.InstantPopup)
        menu_btn.setObjectName("menu")
        m = QMenu(menu_btn)
        m.addAction("Strips and buses…", self.show_layout_dialog)
        m.addAction("Open qpwgraph", self.open_qpwgraph)
        m.addAction("Open Volume Control (pavucontrol)", self.open_pavucontrol)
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
        root.addWidget(scroller, 1)
        self.setCentralWidget(central)

        self.apps_dialog = AppsDialog(self)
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
            hint.setStyleSheet("color: #8a93a6;")
            self.virtual_section.box.addWidget(hint)
        for bid in lay["hw_buses"]:
            row = QHBoxLayout()
            lab = QLabel(bid)
            lab.setStyleSheet("font-weight: 700; color: #7fd69a; min-width: 26px;")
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
        n = len(snap.get("apps", []))
        self.apps_btn.setText(f"Apps ({n})" if n else "Apps")
        self.apps_dialog.update_from(snap)
        inv = snap["inventory"]
        for bid, p in self.hw_out_pickers.items():
            p.update_devices(inv["hw_sinks"], st["buses"][bid].get("device"))
        self.update_meter_ports()
        self.app.tray.update_from(snap)

    def update_meter_ports(self):
        if not self.snap or not self.isVisible():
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
        self.engine_dot.setStyleSheet("color: #44b072;" if up else "color: #e05555;")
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

    def show_apps(self):
        if self.snap:
            self.apps_dialog.update_from(self.snap)
        self.apps_dialog.show()
        self.apps_dialog.raise_()
        self.apps_dialog.activateWindow()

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
            "with this window closed.")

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
        # keep running in the tray; stop the meters (they open the mics)
        self.hide()
        self.meters.stop()
        ev.ignore()


# ====================================================================== tray

class Tray(QSystemTrayIcon):
    """Quick access from the Plasma system tray."""

    def __init__(self, app):
        super().__init__(app_icon())
        self.app = app
        self.setToolTip("Sluice mixer")
        self.menu = QMenu()
        self.setContextMenu(self.menu)
        self.activated.connect(self._on_activated)
        self.snap = None
        self.engine_up = False
        self._sig = None
        self._rebuild()

    def _on_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.app.toggle_window()

    def set_engine_up(self, up):
        if up != self.engine_up:
            self.engine_up = up
            self._rebuild()

    def update_from(self, snap):
        self.snap = snap
        self.engine_up = True
        st, lay = snap["state"], snap["layout"]
        sig = json.dumps([lay, snap.get("apps"),
                          {k: (v["label"], v["routes"], v["mute"]) for k, v in st["strips"].items()},
                          {k: v["mute"] for k, v in st["buses"].items()}], sort_keys=True)
        if sig != self._sig and not self.menu.isVisible():
            self._sig = sig
            self._rebuild()

    def _send(self, patch):
        self.app.win.send(patch)

    def _rebuild(self):
        m = self.menu
        m.clear()
        m.addAction(app_icon(), "Open Sluice Mixer", self.app.show_window)
        if not self.engine_up:
            m.addAction(QIcon.fromTheme("media-playback-start"),
                        "Start routing engine (stopped)",
                        self.app.win.start_engine)
        snap = self.snap
        if snap and self.engine_up:
            st, lay = snap["state"], snap["layout"]
            m.addSection("Apps")
            targets = output_targets(snap)
            apps = snap.get("apps", [])
            if not apps:
                a = m.addAction("Nothing is playing")
                a.setEnabled(False)
            for app in apps:
                sub = m.addMenu(QIcon.fromTheme(app.get("icon") or "",
                                                QIcon.fromTheme("audio-x-generic")),
                                app["name"])
                grp = QActionGroup(sub)
                for name, label in targets:
                    act = sub.addAction(label)
                    act.setCheckable(True)
                    act.setChecked(app["sinks"] == [name])
                    grp.addAction(act)
                    act.triggered.connect(
                        lambda _=False, k=app["key"], n=name:
                        self._send({"move_apps": {k: n}}))
            m.addSection("Strips")
            bus_ids = lay["hw_buses"] + lay["virtual_buses"]
            for sid in lay["hw_strips"] + lay["virtual_strips"]:
                s = st["strips"].get(sid)
                if not s or (sid.startswith("hw") and not s.get("source")):
                    continue
                flags = " ".join(s["routes"]) or "—"
                sub = m.addMenu(f"{s['label']}   [{flags}]{'  (muted)' if s['mute'] else ''}")
                for bid in bus_ids:
                    act = sub.addAction(f"Send to {bid}")
                    act.setCheckable(True)
                    act.setChecked(bid in s["routes"])
                    act.toggled.connect(
                        lambda on, x=sid, b=bid, r=tuple(s["routes"]):
                        self._send({"strips": {x: {"routes": sorted(
                            (set(r) | {b}) if on else (set(r) - {b}))}}}))
                sub.addSeparator()
                mute = sub.addAction("Mute")
                mute.setCheckable(True)
                mute.setChecked(s["mute"])
                mute.toggled.connect(lambda on, x=sid: self._send({"strips": {x: {"mute": on}}}))
            m.addSection("Buses")
            for bid in bus_ids:
                b = st["buses"][bid]
                if not b.get("device"):
                    continue
                act = m.addAction(f"Mute {bid}")
                act.setCheckable(True)
                act.setChecked(b["mute"])
                act.toggled.connect(lambda on, x=bid: self._send({"buses": {x: {"mute": on}}}))
        m.addSeparator()
        m.addAction("Restart routing engine", self.app.win.restart_engine)
        m.addAction("Quit tray (routing keeps running)", self.app.quit_app)


# ======================================================================= app

class SluiceApp(QApplication):
    def __init__(self, argv):
        super().__init__(argv)
        self.setApplicationName("Sluice")
        self.setDesktopFileName(C.APP_ID)
        self.setQuitOnLastWindowClosed(False)
        self.setStyle("Fusion")
        pal = QPalette()
        for role, col in ((QPalette.Window, "#15171c"), (QPalette.WindowText, "#dfe3ea"),
                          (QPalette.Base, "#11131a"), (QPalette.AlternateBase, "#1c1f26"),
                          (QPalette.Text, "#dfe3ea"), (QPalette.Button, "#2d3240"),
                          (QPalette.ButtonText, "#dfe3ea"), (QPalette.Highlight, "#3b5f99"),
                          (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, "#232733"),
                          (QPalette.ToolTipText, "#dfe3ea")):
            pal.setColor(role, QColor(col))
        self.setPalette(pal)
        self.setStyleSheet(STYLE)
        self.tray = None
        self.win = MixerWindow(self)
        self.tray = Tray(self)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def show_window(self):
        self.win.show()
        self.win.raise_()
        self.win.activateWindow()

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


def main():
    GLib.set_prgname(C.APP_ID)
    app = SluiceApp(sys.argv)
    # The Tray needs app.win; MixerWindow.apply_snapshot needs app.tray, so the
    # window only starts listening once both exist (bus watch fires async).
    if "--tray" not in sys.argv:
        app.show_window()
    shot = os.environ.get("SLUICE_SCREENSHOT")
    if shot:  # testing aid: save the window as PNG, then quit
        delay = int(float(os.environ.get("SLUICE_SCREENSHOT_DELAY", "3")) * 1000)

        def grab():
            app.win.grab().save(shot)
            if os.environ.get("SLUICE_SCREENSHOT_APPS"):
                app.win.show_apps()
                QTimer.singleShot(500, lambda: (app.win.apps_dialog.grab().save(
                    shot.replace(".png", "-apps.png")), app.quit_app()))
            else:
                app.quit_app()
        QTimer.singleShot(delay, grab)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
