"""Python client for the Sluice API (docs/API.md).

    from sluice.client import Sluice
    s = Sluice()
    s.set_strip("virtual_input_1", gain_db=-6.0, mute=False)
"""

import json

from gi.repository import Gio, GLib

from . import common as C


class SluiceError(Exception):
    pass


class Sluice:
    def __init__(self):
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as e:
            raise SluiceError(f"no session bus: {e.message}") from None

    def _call(self, method, args=None):
        try:
            r = self.bus.call_sync(C.ENGINE_BUS_NAME, C.API_OBJECT_PATH, C.API_INTERFACE,
                                   method, args, None, Gio.DBusCallFlags.NO_AUTO_START,
                                   5000, None)
        except GLib.Error as e:
            name = Gio.DBusError.get_remote_error(e) or ""
            if name.endswith((".ServiceUnknown", ".NameHasNoOwner")):
                raise SluiceError("the routing engine isn't running") from None
            if name.endswith((".UnknownMethod", ".UnknownObject", ".UnknownInterface")):
                raise SluiceError("the running engine is too old for this; restart it with: "
                                  "systemctl --user restart sluice-engine") from None
            text = e.message.removeprefix(f"GDBus.Error:{name}: ")
            raise SluiceError(text) from None
        return r.unpack()

    @staticmethod
    def _variants(changes):
        out = {}
        for k, v in changes.items():
            kind = ("b" if isinstance(v, bool) else "d" if isinstance(v, (int, float))
                    else "s" if isinstance(v, str) else "as")
            out[k] = GLib.Variant(kind, float(v) if kind == "d" else v)
        return out

    def state(self):
        return json.loads(self._call("GetState")[0])

    def set_strip(self, strip, **changes):
        self._call("SetStrip", GLib.Variant("(sa{sv})", (strip, self._variants(changes))))

    def set_bus(self, bus, **changes):
        self._call("SetBus", GLib.Variant("(sa{sv})", (bus, self._variants(changes))))

    def set_route(self, strip, bus, on=True):
        self._call("SetRoute", GLib.Variant("(ssb)", (strip, bus, on)))

    def move_app(self, app, device):
        self._call("MoveApp", GLib.Variant("(ss)", (app, device)))

    def mute_app(self, app, mute=True):
        self._call("MuteApp", GLib.Variant("(sb)", (app, mute)))

    def watch(self, callback):
        """Call callback(state) after every change. Needs a running GLib main loop."""
        return self.bus.signal_subscribe(
            C.ENGINE_BUS_NAME, C.API_INTERFACE, "StateChanged", C.API_OBJECT_PATH, None,
            Gio.DBusSignalFlags.NONE,
            lambda _c, _s, _p, _i, _n, params: callback(json.loads(params.unpack()[0])))
