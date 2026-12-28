"""The tray icon, spoken to Plasma directly (StatusNotifierItem over D-Bus).

Qt's own tray icon always gives Plasma a menu, and Plasma then shows that for
a right click. This one has no menu, so both clicks come to us.
"""

import os

from gi.repository import Gio, GLib

from . import common as C

WATCHER = "org.kde.StatusNotifierWatcher"
PATH = "/StatusNotifierItem"
XML = """
<node><interface name="org.kde.StatusNotifierItem">
  <property name="Category" type="s" access="read"/>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/>
  <property name="Menu" type="o" access="read"/>
  <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
  <method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
</interface></node>
"""


class TrayIcon:
    def __init__(self, on_click, on_menu):
        self.on_click, self.on_menu = on_click, on_menu
        self.conn = None
        self.registered = self.watch = 0

    def show(self):
        if self.watch:
            return
        try:
            self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self.registered = self.conn.register_object(
                PATH, Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0],
                self._on_call, self._on_get, None)
        except GLib.Error as e:
            C.log(f"tray icon: {e.message}")
            return
        # again each time Plasma's tray (re)starts
        self.watch = Gio.bus_watch_name_on_connection(
            self.conn, WATCHER, Gio.BusNameWatcherFlags.NONE, self._on_tray, None)

    def hide(self):
        if self.watch:
            Gio.bus_unwatch_name(self.watch)
            self.conn.unregister_object(self.registered)
            self.watch = 0

    def _on_tray(self, conn, name, owner):
        conn.call(owner, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                  GLib.Variant("(s)", (conn.get_unique_name(),)), None,
                  Gio.DBusCallFlags.NONE, 3000, None, self._on_registered)

    @staticmethod
    def _on_registered(conn, res):
        try:
            conn.call_finish(res)
        except GLib.Error as e:
            C.log(f"tray icon: {e.message}")

    def _on_get(self, conn, sender, path, iface, prop):
        return {
            "Category": GLib.Variant("s", "Hardware"),
            "Id": GLib.Variant("s", "sluice"),
            "Title": GLib.Variant("s", "Sluice"),
            "Status": GLib.Variant("s", "Active"),
            "IconName": GLib.Variant("s", C.APP_ID),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", (
                C.APP_ID, [], "Sluice", "Click for the mixer, right-click for Quick Access")),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", "/NO_DBUSMENU"),
        }.get(prop)

    def _on_call(self, conn, sender, path, iface, method, params, invocation):
        invocation.return_value(None)
        if method == "ProvideXdgActivationToken":
            os.environ["XDG_ACTIVATION_TOKEN"] = params.unpack()[0]   # lets a window come to the front
        elif method == "Activate":
            self.on_click()
        elif method in ("ContextMenu", "SecondaryActivate"):
            self.on_menu()
