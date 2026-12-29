"""The public API: D-Bus interface io.sluice.Api1, documented in docs/API.md.

Other programs build on this, so within Api1 things are only ever added.
(io.sluice.Engine1 is the window's private channel and may change any time.)
Unlike that channel, a call here either does what was asked or returns an
error that says what was wrong.
"""

import json
import math

from gi.repository import GLib

from . import __version__
from . import common as C

API_VERSION = 1
ERROR = "io.sluice.Api.Error"

XML = f"""
<node>
  <interface name="{C.API_INTERFACE}">
    <property name="ApiVersion" type="u" access="read"/>
    <property name="SluiceVersion" type="s" access="read"/>
    <method name="GetState">
      <arg type="s" name="state" direction="out"/>
    </method>
    <method name="SetStrip">
      <arg type="s" name="strip" direction="in"/>
      <arg type="a{{sv}}" name="changes" direction="in"/>
    </method>
    <method name="SetBus">
      <arg type="s" name="bus" direction="in"/>
      <arg type="a{{sv}}" name="changes" direction="in"/>
    </method>
    <method name="SetRoute">
      <arg type="s" name="strip" direction="in"/>
      <arg type="s" name="bus" direction="in"/>
      <arg type="b" name="on" direction="in"/>
    </method>
    <method name="MoveApp">
      <arg type="s" name="app" direction="in"/>
      <arg type="s" name="device" direction="in"/>
    </method>
    <method name="MuteApp">
      <arg type="s" name="app" direction="in"/>
      <arg type="b" name="mute" direction="in"/>
    </method>
    <signal name="StateChanged">
      <arg type="s" name="state"/>
    </signal>
  </interface>
</node>
"""


class ApiError(Exception):
    pass


def _one_of(value, allowed, what):
    if value not in allowed:
        raise ApiError(f"no {what} {value!r}; there is: {', '.join(allowed) or 'none'}")
    return value


def _gain(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ApiError("gain_db must be a number")
    if not C.GAIN_MIN_DB <= v <= C.GAIN_MAX_DB:
        raise ApiError(f"gain_db must be from {C.GAIN_MIN_DB:g} to {C.GAIN_MAX_DB:g}")
    return float(v)


def _typed(v, kind, key, name):
    if not isinstance(v, kind):
        raise ApiError(f"{key} must be {name}")
    return v


class Api:
    """Translates between the public shape and the engine's own state."""

    def __init__(self, engine):
        self.engine = engine
        self.last = ""

    # ------------------------------------------------------------- reading

    def _strips(self):
        """{public id: engine id} for the strips that exist right now."""
        lay, st = self.engine.layout, self.engine.state
        out = {sid: sid for sid in lay["hw_strips"]}
        out.update((st["strips"][sid]["sink"], sid) for sid in lay["virtual_strips"])
        return out

    def _buses(self):
        return self.engine.layout["hw_buses"] + self.engine.layout["virtual_buses"]

    def _devices(self, kind):
        return [{"id": e["name"], "name": e["description"]}
                for e in self.engine.inventory.get(kind, [])]

    def state(self):
        st, buses = self.engine.state, self._buses()
        strips = []
        for pid, sid in self._strips().items():
            s, hw = st["strips"][sid], sid.startswith("hw")
            strips.append({
                "id": pid, "name": s["label"], "kind": "hardware" if hw else "virtual",
                "device": s.get("source") if hw else s["sink"],
                "gain_db": s["gain_db"], "mute": s["mute"], "solo": s["solo"],
                "routes": [b for b in buses if b in s["routes"]]})
        return {
            "api": API_VERSION,
            "strips": strips,
            "buses": [{"id": b, "kind": "hardware" if b.startswith("A") else "virtual",
                       "device": st["buses"][b]["device"], "gain_db": st["buses"][b]["gain_db"],
                       "mute": st["buses"][b]["mute"]} for b in buses],
            "apps": [{"id": a["key"], "name": a["name"], "devices": a["sinks"],
                      "muted": a["muted"]}
                     for a in self.engine.apps],
            "devices": {"outputs": self._devices("hw_sinks"),
                        "inputs": self._devices("hw_sources"),
                        "virtual_inputs": self._devices("virtual_sinks"),
                        "virtual_outputs": self._devices("virtual_sources")},
        }

    # ------------------------------------------------------------ changing

    def set_strip(self, strip, changes):
        strips = self._strips()
        sid = strips[_one_of(strip, list(strips), "strip")]
        patch = {}
        for k, v in changes.items():
            if k == "gain_db":
                patch[k] = _gain(v)
            elif k in ("mute", "solo"):
                patch[k] = _typed(v, bool, k, "true or false")
            elif k == "name":
                patch["label"] = _typed(v, str, k, "text")
            elif k == "routes":
                patch[k] = [_one_of(b, self._buses(), "bus")
                            for b in _typed(v, list, k, "a list of bus ids")]
            elif k == "device" and sid.startswith("hw"):
                patch["source"] = self._device(v, "hw_sources")
            else:
                raise ApiError(f"a {'hardware' if sid.startswith('hw') else 'virtual'} strip "
                               f"has no setting {k!r}")
        self.engine.apply_patch({"strips": {sid: patch}})

    def set_bus(self, bus, changes):
        _one_of(bus, self._buses(), "bus")
        patch = {}
        for k, v in changes.items():
            if k == "gain_db":
                patch[k] = _gain(v)
            elif k == "mute":
                patch[k] = _typed(v, bool, k, "true or false")
            elif k == "device" and bus.startswith("A"):
                patch[k] = self._device(v, "hw_sinks")
            else:
                raise ApiError(f"bus {bus} has no setting {k!r}")
        self.engine.apply_patch({"buses": {bus: patch}})

    def set_route(self, strip, bus, on):
        strips = self._strips()
        sid = strips[_one_of(strip, list(strips), "strip")]
        _one_of(bus, self._buses(), "bus")
        # start from what is stored: it can hold buses that are hidden just now
        routes = set(self.engine.state["strips"][sid]["routes"])
        (routes.add if on else routes.discard)(bus)
        self.engine.apply_patch({"strips": {sid: {"routes": sorted(routes)}}})

    def move_app(self, app, device):
        _one_of(app, [a["key"] for a in self.engine.apps], "playing app")
        inv = self.engine.inventory
        _one_of(device, [e["name"] for k in ("virtual_sinks", "hw_sinks")
                         for e in inv.get(k, [])], "output device")
        self.engine.apply_patch({"move_apps": {app: device}})

    def mute_app(self, app, mute):
        _one_of(app, [a["key"] for a in self.engine.apps], "playing app")
        self.engine.apply_patch({"mute_apps": {app: mute}})

    def _device(self, v, kind):
        """A device id, or "" for none."""
        if v == "":
            return None
        return _one_of(v, [e["name"] for e in self.engine.inventory.get(kind, [])], "device")

    # --------------------------------------------------------------- D-Bus

    def on_call(self, conn, sender, path, iface, method, params, inv):
        try:
            args = params.unpack()
            if method == "GetState":
                inv.return_value(GLib.Variant("(s)", (json.dumps(self.state()),)))
                return
            {"SetStrip": self.set_strip, "SetBus": self.set_bus,
             "SetRoute": self.set_route, "MoveApp": self.move_app,
             "MuteApp": self.mute_app}[method](*args)
            inv.return_value(None)
        except ApiError as e:
            inv.return_dbus_error(ERROR, str(e))
        except Exception as e:  # noqa: BLE001 - a caller must never stop the engine
            C.log(f"API {method} failed: {e!r}")
            inv.return_dbus_error(ERROR, "Sluice could not do that; see its log")

    def on_get(self, conn, sender, path, iface, prop):
        return {"ApiVersion": GLib.Variant("u", API_VERSION),
                "SluiceVersion": GLib.Variant("s", __version__)}.get(prop)

    def emit_if_changed(self, conn):
        text = json.dumps(self.state())
        if text != self.last:
            self.last = text
            conn.emit_signal(None, C.API_OBJECT_PATH, C.API_INTERFACE, "StateChanged",
                             GLib.Variant("(s)", (text,)))
