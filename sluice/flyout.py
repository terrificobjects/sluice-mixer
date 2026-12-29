"""Quick Access: the graphical panel that the tray icon opens.

Drawn with the same QML controls as the desktop widgets (plasma/ui). It needs
KDE's layer-shell module to sit next to the tray on Wayland; without it
`Flyout.create` returns None and the tray keeps its plain menu.
"""

import json
import os
import time
from urllib.parse import unquote

from gi.repository import Gio, GLib
from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickImageProvider

from . import common as C

UI = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "plasma", "ui")
EMPTY_APPS = {"rules": [], "outputs": [], "inputs": []}

# Asks Plasma where the tray is, so that the panel opens next to it
WHERE = """
var r = null;
panels().forEach(function(p) {
    if (r === null && p.widgets().some(function(w) { return w.type == "org.kde.plasma.systemtray"; })) {
        var g = screenGeometry(p.screen);
        r = {edge: p.location, x: g.x, y: g.y};
    }
});
print(JSON.stringify(r));
"""


class Icons(QQuickImageProvider):
    def __init__(self, icon_from):
        super().__init__(QQuickImageProvider.Pixmap)
        self.icon_from = icon_from

    def requestPixmap(self, name, size, wanted):
        side = wanted.width() if wanted.width() > 0 else 22
        pm = self.icon_from(unquote(name)).pixmap(side, side)
        size.setWidth(pm.width())
        size.setHeight(pm.height())
        return pm


class Backend(QObject):
    """What the QML can see and do. Everything goes through the same channel
    as the main window's own controls."""

    stateChanged = Signal()
    appsChanged = Signal()
    runningChanged = Signal()
    darkChanged = Signal()
    levelsChanged = Signal()

    def __init__(self, app, choices, commands):
        super().__init__()
        self.app, self.choices, self.commands = app, choices, commands
        self.flyout = None
        self.snap = None
        self.ids = {}
        self._state, self._apps = "{}", json.dumps(EMPTY_APPS)
        self._running, self._dark, self._levels = False, True, {}
        self._level_time = 0.0

    stateText = Property(str, lambda s: s._state, notify=stateChanged)
    appsText = Property(str, lambda s: s._apps, notify=appsChanged)
    running = Property(bool, lambda s: s._running, notify=runningChanged)
    dark = Property(bool, lambda s: s._dark, notify=darkChanged)
    levels = Property("QVariantMap", lambda s: s._levels, notify=levelsChanged)

    def _set(self, name, value, signal):
        if getattr(self, name) != value:
            setattr(self, name, value)
            signal.emit()

    def set_dark(self, dark):
        self._set("_dark", dark, self.darkChanged)

    def set_running(self, up):
        self._set("_running", up, self.runningChanged)

    def update(self, snap):
        self.snap = snap
        st, lay, inv = snap["state"], snap["layout"], snap["inventory"]
        self.ids = {st["strips"][s].get("sink") or s: s
                    for s in lay["hw_strips"] + lay["virtual_strips"] if s in st["strips"]}
        buses = lay["hw_buses"] + lay["virtual_buses"]

        def devices(kind):
            return [{"id": d["name"], "name": d["description"]} for d in inv[kind]]
        strips = []
        for pid, sid in self.ids.items():
            s, hw = st["strips"][sid], sid in lay["hw_strips"]
            strips.append({"id": pid, "name": s["label"], "kind": "hardware" if hw else "virtual",
                           "device": s.get("source") if hw else s.get("sink"),
                           "gain_db": s["gain_db"], "mute": s["mute"], "solo": s["solo"],
                           "routes": [b for b in buses if b in s["routes"]]})
        self._set("_state", json.dumps({
            "strips": strips,
            "buses": [{"id": b, "kind": "hardware" if b in lay["hw_buses"] else "virtual",
                       "device": st["buses"][b].get("device"), "gain_db": st["buses"][b]["gain_db"],
                       "mute": st["buses"][b]["mute"]} for b in buses],
            "apps": [{"id": a["key"], "name": a["name"], "devices": a["sinks"],
                      "muted": bool(a.get("muted"))} for a in snap.get("apps", [])],
            "devices": {"outputs": devices("hw_sinks"), "inputs": devices("hw_sources"),
                        "virtual_outputs": devices("virtual_sources")},
        }), self.stateChanged)

        def listed(kind):
            return [{"id": n or "", "name": label} for n, label in self.choices(snap, kind)]
        rules, status = st.get("app_rules", {}), snap.get("app_status", {})
        self._set("_apps", json.dumps({
            "outputs": listed("out"), "inputs": listed("in"),
            "rules": [{
                "id": rid, "name": r["name"], "icon": r.get("icon") or "",
                "output": r.get("output"), "input": r.get("input"),
                "playing": bool(status.get(rid, {}).get("playing")),
                "recording": bool(status.get(rid, {}).get("recording")),
                "windows": [{"id": w["id"], "name": w["label"], "device": w["device"],
                             "input": w["dir"] != "out"}
                            for w in snap.get("app_windows", {}).get(rid, [])],
            } for rid, r in sorted(rules.items(), key=lambda kv: kv[1]["name"].lower())],
        }), self.appsChanged)

    def update_levels(self, peaks):
        """Only while it is open. Fast up, slow down, like the main window."""
        now = time.monotonic()
        fall = min(1.0, (now - self._level_time) * 0.4)
        self._level_time = now
        keys = {pid: f"strip.{sid}" for pid, sid in self.ids.items()}
        if self.snap:
            lay = self.snap["layout"]
            keys.update((b, f"bus.{b}") for b in lay["hw_buses"] + lay["virtual_buses"])
        out = {}
        for pid, key in keys.items():
            peak = max(peaks.get(key + ".L", 0.0), peaks.get(key + ".R", 0.0))
            level = (C.linear_to_db(peak) + 60) / 66 if peak > 0 else 0.0
            out[pid] = max(0.0, min(1.0, level), self._levels.get(pid, 0.0) - fall)
        self._levels = out
        self.levelsChanged.emit()

    # ------------------------------------------------- called from the QML

    @Slot(str, str, str)
    def change(self, kind, pid, changes):
        c = json.loads(changes)
        if kind == "strips":
            pid = self.ids.get(pid)
            if pid is None:
                return
            if "device" in c:
                c["source"] = c.pop("device") or None
        elif "device" in c:
            c["device"] = c["device"] or None
        self.app.win.send({kind: {pid: c}})

    @Slot(str, str, bool)
    def route(self, pid, bus, on):
        sid = self.ids.get(pid)
        if sid is None:
            return
        # what is still on its way to the engine counts too
        waiting = self.app.win.outbox.get("strips", {}).get(sid, {}).get("routes")
        routes = set(self.snap["state"]["strips"][sid]["routes"] if waiting is None else waiting)
        (routes.add if on else routes.discard)(bus)
        self.app.win.send({"strips": {sid: {"routes": sorted(routes)}}})

    @Slot(str)
    def unmuteApp(self, key):
        self.app.win.send({"mute_apps": {key: False}})

    @Slot(str, str, str)
    def rule(self, rid, field, device):
        self.app.win.send({"app_rules": {rid: {field: device or None}}})

    @Slot(str, str, str)
    def window(self, rid, wid, device):
        self.app.win.send({"app_windows": {rid: {wid: {"device": device or None}}}})

    @Slot(str)
    def run(self, what):
        # after the panel is gone, so that a new window gets the focus
        QTimer.singleShot(0, self.commands[what])

    @Slot()
    def close(self):
        if self.flyout is not None:
            self.flyout.hide()


class Flyout:
    @classmethod
    def create(cls, app, choices, icon_from, commands):
        if not QGuiApplication.platformName().startswith("wayland"):
            return None
        self = cls()
        self.backend = Backend(app, choices, commands)
        self.backend.flyout = self
        self.engine = QQmlApplicationEngine()
        self.engine.addImageProvider("icon", Icons(icon_from))
        self.engine.setInitialProperties({"backend": self.backend})
        self.engine.load(QUrl.fromLocalFile(os.path.join(UI, "FlyoutWindow.qml")))
        if not self.engine.rootObjects():
            C.log("Quick Access: the panel could not be loaded, using the plain menu")
            return None
        self.window = self.engine.rootObjects()[0]
        self.closed_at = 0.0
        self.opening = False
        return self

    def visible(self):
        return self.window.isVisible()

    def hide(self):
        if self.visible():
            self.closed_at = time.monotonic()
            self.window.hide()

    def toggle(self):
        # a click on the tray icon takes the focus first, which closes the panel
        if self.visible() or time.monotonic() - self.closed_at < 0.3:
            self.hide()
            return
        if self.opening:
            return
        self.opening = True
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call("org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell",
                     "evaluateScript", GLib.Variant("(s)", (WHERE,)), GLib.VariantType("(s)"),
                     Gio.DBusCallFlags.NO_AUTO_START, 700, None, self._found)
        except GLib.Error:
            self._show({})

    def _found(self, bus, res):
        where = {}
        try:
            where = json.loads(bus.call_finish(res).unpack()[0]) or {}
        except (GLib.Error, ValueError):
            pass
        self._show(where if isinstance(where, dict) else {})

    def _show(self, where):
        self.opening = False
        screens = QGuiApplication.screens()
        screen = next((s for s in screens
                       if (s.geometry().x(), s.geometry().y()) == (where.get("x"), where.get("y"))),
                      QGuiApplication.primaryScreen())
        self.window.setScreen(screen)
        self.window.setProperty("atTop", where.get("edge") == "top")
        self.window.setProperty("atLeft", where.get("edge") == "left")
        self.window.show()
        self.window.requestActivate()
