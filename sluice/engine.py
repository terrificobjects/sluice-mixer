"""Sluice routing engine.

Runs in the background (systemd user service) and is the only part of Sluice
that changes PipeWire. It:

* starts one small `pw-loopback` per strip and per bus. A strip's loopback is
  its gain stage (fader + mute); a bus's loopback is where the strips routed
  to it are mixed, with the bus fader and mute on its output;
* links sources -> strips -> buses -> output devices to match the saved state,
  and keeps them that way when devices come and go;
* links the window's level-meter node, when the window is open;
* lists the programs playing sound and moves them to another output on
  request (the same way Volume Control / `pactl move-sink-input` does, so
  WirePlumber remembers the choice per program);
* saves the state to ~/.config/sluice/state.json;
* answers the window on D-Bus (io.sluice.Engine1) and every other program
  through the public API (io.sluice.Api1, see api.py).

Links it owns: anything into a Sluice node's input, anything out of a Sluice
node's output, anything out of a virtual input strip's loopback output (e.g.
"Virtual A1"), and anything out of the old loopbacks listed in
state["legacy_unlink"]. Everything else in the graph is left alone.
"""

import json
import os
import re
import signal
import subprocess
import sys
import time

from gi.repository import Gio, GLib

from . import __version__
from . import api as API
from . import apprules as AR
from . import common as C
from . import sandbox
from .graph import Graph

DBUS_XML = f"""
<node>
  <interface name="{C.ENGINE_INTERFACE}">
    <method name="GetSnapshot">
      <arg type="s" name="snapshot" direction="out"/>
    </method>
    <method name="Update">
      <arg type="s" name="patch" direction="in"/>
    </method>
    <signal name="Changed">
      <arg type="s" name="snapshot"/>
    </signal>
  </interface>
</node>
"""

PENDING_SECONDS = 2.0
STRIP_LABEL_MAX = 40
MAX_ABSENT = 32        # virtual devices to remember while they don't exist


def spa_props(d):
    """Format a dict as SPA-JSON for pw-loopback --*-props."""
    parts = []
    for k, v in d.items():
        if isinstance(v, bool):
            parts.append(f"{k} = {'true' if v else 'false'}")
        elif isinstance(v, (list, tuple)):
            parts.append(f"{k} = [ {' '.join(v)} ]")
        else:
            parts.append(f"{k} = {json.dumps(str(v))}")
    return "{ " + " ".join(parts) + " }"


def map_ports(src, dst):
    """Pair output ports with input ports, stereo-first.
    Mono sources feed both sides; extra channels are ignored."""
    if not src or not dst:
        return set()
    if len(dst) == 1:
        return {(s.id, dst[0].id) for s in src[:2]}
    stereo = [p for p in dst if p.channel in ("FL", "FR")] or dst[:2]
    if len(src) == 1:
        return {(src[0].id, d.id) for d in stereo}
    by_ch = {p.channel: p for p in src}
    pairs = set()
    for i, d in enumerate(stereo):
        s = by_ch.get(d.channel) or src[min(i, len(src) - 1)]
        pairs.add((s.id, d.id))
    return pairs


class Child:
    """One pw-loopback process: the gain stage of one strip or bus."""

    def __init__(self, key, description):
        self.key = key                      # "strip.hw1" or "bus.A1"
        self.out_name = C.NODE_PREFIX + key
        self.in_name = self.out_name + ".in"
        self.description = description
        self.proc = None
        self.next_start = 0.0
        self.failures = 0

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        common = {
            "node.autoconnect": False,
            "node.dont-reconnect": True,
            "stream.dont-remix": True,
            "state.restore-props": False,
            "state.restore-target": False,
            "audio.position": ["FL", "FR"],
        }
        cap = dict(common, **{
            "node.name": self.in_name,
            "node.description": f"{self.description} (in)",
            "media.name": f"{self.description} (in)",
        })
        play = dict(common, **{
            "node.name": self.out_name,
            "node.description": self.description,
            "media.name": self.description,
        })
        argv = ["pw-loopback", "-n", self.out_name, "-c", "2", "-m", "[ FL FR ]",
                "--capture-props", spa_props(cap),
                "--playback-props", spa_props(play)]
        self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL,
                                     preexec_fn=C.die_with_parent)
        self.started = time.monotonic()

    def stop(self):
        if self.alive():
            self.proc.terminate()
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


class Engine:
    def __init__(self, loop):
        self.loop = loop
        self.state, existed = C.load_state()
        self.need_import = not self.state.get("imported")
        self.children = {}
        self.pending = {}
        # node ids of gain stages that have shown the wanted gain at least once;
        # only those get linked, so a new stage never blips at full volume
        self.armed = set()
        self.vol_sent = {}
        self.vol_inflight = set()
        self.conn = None
        self.last_snapshot = ""
        self.save_timer = 0
        self.reconcile_queued = False
        self.layout = {"hw_strips": [], "virtual_strips": [], "hw_buses": [],
                       "virtual_buses": []}
        self.inventory = {}
        self.node_status = {}
        self.apps = []
        self.app_info_cache = {}
        self.enforced = {}        # stream node id -> device we moved it to
        self.rules_checked = 0.0
        self.app_status = {}
        self.unlisted = []
        self.guess_cache = {}
        self.windows = {}         # rid -> {row id: window} (not saved: windows come and go)
        self.window_seq = 0
        self.dismissed = set()    # streams whose row the user removed
        self.overridden = set()   # streams moved by a per-window choice
        self.first_seen = {}
        self.mem_dirty = set()    # (rule, dir) whose WirePlumber memory holds an override
        self.app_windows = {}
        self.state.setdefault("settings", {}).setdefault("window_linger_s", 30)
        self.state.setdefault("app_rules", {})
        self.state["app_rules"] = {rid: AR.normalise_rule(r)
                                   for rid, r in self.state["app_rules"].items()}
        self.api = API.Api(self)
        self.graph = Graph(self.queue_reconcile, self.on_pipewire_gone)
        GLib.timeout_add(1000, self.tick)
        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.shutdown)
        self.node_info = Gio.DBusNodeInfo.new_for_xml(DBUS_XML)
        Gio.bus_own_name(Gio.BusType.SESSION, C.ENGINE_BUS_NAME,
                         Gio.BusNameOwnerFlags.NONE, self.on_bus_acquired,
                         None, self.on_name_lost)
        if existed:
            C.log(f"loaded state from {C.STATE_FILE}")

    # ------------------------------------------------------------ lifecycle

    def on_bus_acquired(self, conn, name):
        self.conn = conn
        conn.register_object(C.ENGINE_OBJECT_PATH, self.node_info.interfaces[0],
                             self.on_method_call, None, None)
        conn.register_object(C.API_OBJECT_PATH,
                             Gio.DBusNodeInfo.new_for_xml(API.XML).interfaces[0],
                             self.api.on_call, self.api.on_get, None)

    def on_name_lost(self, conn, name):
        C.log("another Sluice engine already runs; exiting")
        self.loop.quit()

    def on_pipewire_gone(self):
        self.shutdown(exit_code=1)

    def shutdown(self, exit_code=0):
        self.exit_code = exit_code
        self.loop.quit()
        C.log("stopping")
        if self.save_timer:
            GLib.source_remove(self.save_timer)
            self.save_timer = 0
        if self.state.get("imported"):
            C.save_state(self.state)
        for ch in self.children.values():
            ch.stop()
        self.graph.close()
        return False

    def tick(self):
        now = time.monotonic()
        before = len(self.pending)
        self.pending = {k: t for k, t in self.pending.items() if t > now}
        died = len(self.pending) != before   # something expired: check again
        for ch in self.children.values():
            if ch.proc is not None and ch.proc.poll() is not None:
                C.log(f"{ch.key}: pw-loopback exited ({ch.proc.returncode}); restarting")
                ch.proc = None
                ch.failures += 1
                ch.next_start = now + min(30, 2 ** ch.failures)
                died = True
            elif ch.alive() and now - getattr(ch, "started", now) > 10:
                ch.failures = 0
        if died or self.windows or any(ch.proc is None and ch.next_start <= now
                                       for ch in self.children.values()):
            self.queue_reconcile()   # (windows: count down and expire their rows)
        return True

    # -------------------------------------------------------------- D-Bus

    def on_method_call(self, conn, sender, path, iface, method, params, inv):
        try:
            if method == "GetSnapshot":
                inv.return_value(GLib.Variant("(s)", (self.snapshot_json(),)))
            elif method == "Update":
                patch = json.loads(params.unpack()[0])
                self.apply_patch(patch)
                inv.return_value(None)
            else:
                inv.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod",
                                      method)
        except Exception as e:  # report, never crash the engine on bad input
            C.log(f"D-Bus {method} failed: {e!r}")
            inv.return_dbus_error("io.sluice.Engine.Error", str(e))

    def apply_patch(self, patch):
        for kind in ("strips", "buses"):
            for cid, cp in (patch.get(kind) or {}).items():
                if isinstance(cp, dict):
                    keys = {k: v for k, v in cp.items()
                            if k in ("routes", "device", "source", "sink", "mute", "solo")}
                    if keys:
                        C.log(f"change {kind[:-1]} {cid}: {json.dumps(keys)}")
        if patch.get("reset"):
            self.reset_channels(patch["reset"])
        rules_changed = self.patch_app_rules(patch)
        rules_changed = self.patch_windows(patch) or rules_changed
        moves = patch.get("move_apps")
        if isinstance(moves, dict):
            for key, sink in moves.items():
                self.move_app(str(key), str(sink))
        mutes = patch.get("mute_apps")
        if isinstance(mutes, dict):
            for key, mute in mutes.items():
                self.mute_app(str(key), bool(mute))
        st = self.state
        clean = {}
        if "hw_strip_count" in patch:
            clean["hw_strip_count"] = int(patch["hw_strip_count"])
        if "hw_bus_count" in patch:
            clean["hw_bus_count"] = int(patch["hw_bus_count"])
        for sid, sp in (patch.get("strips") or {}).items():
            if sid not in st["strips"] or not isinstance(sp, dict):
                continue
            c = {}
            if "label" in sp:
                c["label"] = str(sp["label"])[:STRIP_LABEL_MAX]
            if "gain_db" in sp:
                c["gain_db"] = C.clamp(float(sp["gain_db"]), C.GAIN_MIN_DB, C.GAIN_MAX_DB)
            for k in ("mute", "solo"):
                if k in sp:
                    c[k] = bool(sp[k])
            if "routes" in sp:
                c["routes"] = sorted({str(r) for r in sp["routes"]})
            if "source" in sp and sid.startswith("hw"):
                c["source"] = None if sp["source"] is None else str(sp["source"])
            clean.setdefault("strips", {})[sid] = c
        for bid, bp in (patch.get("buses") or {}).items():
            if not isinstance(bp, dict) or not re.fullmatch(r"[AB]\d+", bid):
                continue
            if bid not in st["buses"]:
                continue
            c = {}
            if "gain_db" in bp:
                c["gain_db"] = C.clamp(float(bp["gain_db"]), C.GAIN_MIN_DB, C.GAIN_MAX_DB)
            if "mute" in bp:
                c["mute"] = bool(bp["mute"])
            if "device" in bp and bid.startswith("A"):
                c["device"] = None if bp["device"] is None else str(bp["device"])
            clean.setdefault("buses", {})[bid] = c
        present = {C.virtual_strip_id(e["name"])
                   for e in self.inventory.get("virtual_sinks", [])}
        forgot = False
        for sid in patch.get("forget_strips") or []:
            if sid.startswith("v-") and sid in st["strips"] and sid not in present:
                del st["strips"][sid]
                forgot = True
        if not clean and not forgot:
            if rules_changed:
                self.schedule_save()
                self.reconcile()
            return
        C.deep_merge(st, clean)
        C.normalise_state(st)
        self.schedule_save()
        self.reconcile()

    def schedule_save(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
        self.save_timer = GLib.timeout_add(400, self._save_now)

    def _save_now(self):
        self.save_timer = 0
        try:
            C.save_state(self.state)
        except OSError as e:
            C.log(f"could not save state: {e}")
        return False

    def snapshot_json(self):
        return json.dumps({
            "state": self.state,
            "inventory": self.inventory,
            "layout": self.layout,
            "nodes": self.node_status,
            "apps": self.apps,
            "app_status": self.app_status,
            "app_windows": self.app_windows,
            "unlisted": self.unlisted,
            "engine": {"version": __version__, "pid": os.getpid()},
        }, sort_keys=True)

    def emit_if_changed(self):
        snap = self.snapshot_json()
        if snap == self.last_snapshot:
            return
        self.last_snapshot = snap
        if self.conn is not None:
            self.conn.emit_signal(None, C.ENGINE_OBJECT_PATH, C.ENGINE_INTERFACE,
                                  "Changed", GLib.Variant("(s)", (snap,)))
            self.api.emit_if_changed(self.conn)

    # ----------------------------------------------------------- discovery

    def scan_inventory(self):
        g = self.graph
        hw_sources, hw_sinks, v_sinks, v_sources = [], [], [], []
        for nid, n in g.nodes().items():
            p = n["info"].get("props", {})
            name = p.get("node.name", "")
            if not name or name.startswith(C.NODE_PREFIX):
                continue
            mc = p.get("media.class", "")
            desc = p.get("node.description") or p.get("node.nick") or name
            hw = "device.id" in p
            e = {"name": name, "description": desc}
            if mc == "Audio/Sink":
                (hw_sinks if hw else v_sinks).append(e)
            elif mc == "Audio/Source" and hw:
                hw_sources.append(e)
            elif mc in ("Audio/Source", "Audio/Source/Virtual") and not hw:
                v_sources.append(e)
        hw_sources.sort(key=lambda e: e["description"].lower())
        hw_sinks.sort(key=lambda e: e["description"].lower())
        v_sinks.sort(key=lambda e: e["name"])
        v_sources.sort(key=lambda e: e["name"])
        return {"hw_sources": hw_sources, "hw_sinks": hw_sinks,
                "virtual_sinks": v_sinks, "virtual_sources": v_sources}

    def forget_old_devices(self, inv):
        """Programs can create devices under ever new names; without a limit
        the settings would grow for as long as they do."""
        st = self.state
        sinks = {C.virtual_strip_id(e["name"]) for e in inv["virtual_sinks"]}
        sources = {e["name"] for e in inv["virtual_sources"]}
        strips = [s for s in st["strips"] if s.startswith("v-") and s not in sinks]
        buses = [b for b, v in st["buses"].items()
                 if b.startswith("B") and v.get("device") not in sources]
        old = 0
        for kind, gone in (("strips", strips), ("buses", buses)):
            for key in gone[:max(0, len(gone) - MAX_ABSENT)]:
                del st[kind][key]
                old += 1
        return old > 0

    def adopt_virtual_devices(self, inv):
        """Give each virtual sink a strip and each virtual source a B bus."""
        st = self.state
        changed = self.forget_old_devices(inv)
        for v in inv["virtual_sinks"]:
            sid = C.virtual_strip_id(v["name"])
            if sid not in st["strips"]:
                s = C.default_strip(v["description"])
                s["sink"] = v["name"]
                st["strips"][sid] = s
                changed = True
        mapped = {b.get("device") for bid, b in st["buses"].items()
                  if bid.startswith("B")}
        for v in inv["virtual_sources"]:
            if v["name"] in mapped:
                continue
            bid = None
            m = (re.search(r"\bB\s*(\d+)\b", v["description"])
                 or re.search(r"b(\d+)$", v["name"]))
            if m and f"B{int(m.group(1))}" not in st["buses"]:
                bid = f"B{int(m.group(1))}"
            n = 1
            while bid is None:
                if f"B{n}" not in st["buses"]:
                    bid = f"B{n}"
                n += 1
            st["buses"][bid] = {"device": v["name"], "gain_db": 0.0, "mute": False}
            mapped.add(v["name"])
            changed = True
        if changed:
            C.normalise_state(st)
        return changed

    def loopback_partner(self, node_id, want_class="Stream/Output/Audio"):
        """The other half of a loopback module (same link group)."""
        g = self.graph
        p = g.props(node_id)
        group = p.get("node.link-group") or p.get("node.group")
        if not group or not str(group).startswith("loopback"):
            return None
        for nid, n in g.nodes().items():
            if nid == node_id:
                continue
            q = n["info"].get("props", {})
            if (q.get("node.link-group") or q.get("node.group")) == group \
                    and q.get("media.class") == want_class:
                return nid
        return None

    # ---------------------------------------------------------------- apps

    def app_info(self, p):
        """Display name and icon for a playback stream's program. A Flatpak's
        own app id or a matching .desktop file gives the name people know
        (Greenlight's streams call themselves "Chromium")."""
        app_name = p.get("application.name") or p.get("node.description") \
            or p.get("node.name") or "Unknown"
        app_id = p.get("pipewire.access.portal.app_id") or ""
        binary = p.get("application.process.binary") or ""
        key = f"{app_name}|{app_id or binary}"
        cached = self.app_info_cache.get(key)
        if cached:
            return cached
        if len(self.app_info_cache) > 300:   # apps choose their own names
            self.app_info_cache.clear()
        name, icon = app_name, p.get("application.icon_name") or ""
        candidates = [app_id, binary, app_name.lower().replace(" ", "-")]
        for cand in candidates:
            if not cand:
                continue
            try:
                info = Gio.DesktopAppInfo.new(f"{cand}.desktop")
            except (TypeError, GLib.Error):
                info = None
            if info is not None:
                name = info.get_name() or name
                gicon = info.get_icon()
                icon = icon or (gicon.to_string() if gicon else "")
                break
        out = {"key": key, "name": name, "app_name": app_name,
               "icon": icon or binary or ""}
        if len(self.app_info_cache) > 200:
            self.app_info_cache.clear()
        self.app_info_cache[key] = out
        return out

    def scan_apps(self):
        """Programs with a playback stream, grouped per program, and the
        output device(s) each one is linked to right now."""
        g = self.graph
        nodes = g.nodes()
        sinks = {}
        for nid, n in nodes.items():
            p = n["info"].get("props", {})
            if p.get("media.class") == "Audio/Sink":
                sinks[nid] = p.get("node.name")
        linked = {}
        for link in g.links():
            if link["in_node"] in sinks:
                linked.setdefault(link["out_node"], set()).add(sinks[link["in_node"]])
        apps = {}
        for nid, n in nodes.items():
            p = n["info"].get("props", {})
            if p.get("media.class") != "Stream/Output/Audio":
                continue
            if p.get("node.name", "").startswith(C.NODE_PREFIX):
                continue
            group = str(p.get("node.link-group") or p.get("node.group") or "")
            if group.startswith("loopback"):   # half of a virtual device
                continue
            info = self.app_info(p)
            a = apps.setdefault(info["key"], dict(info, streams=[], sinks=set(), muted=False))
            a["streams"].append({"id": nid, "serial": p.get("object.serial")})
            a["sinks"] |= linked.get(nid, set())
            a["muted"] |= bool(g.node_volume(nid)[1])   # by the desktop or the app itself
        out = []
        for a in apps.values():
            a["streams"].sort(key=lambda s: s["id"])
            a["sinks"] = sorted(a["sinks"])
            out.append(a)
        out.sort(key=lambda a: (a["name"].lower(), a["key"]))
        return out

    # ------------------------------------------------------- per-app rules

    def patch_app_rules(self, patch):
        """add_apps: [{desktop_id, stream?}], app_rules: {rid: {output, input} | None}"""
        rules = self.state.setdefault("app_rules", {})
        changed = False
        for item in patch.get("add_apps") or []:
            did = str((item or {}).get("desktop_id") or "")
            rid = AR.rule_id(did)
            if not did or rid in rules:
                continue
            r = AR.rule_for_desktop(did)
            if r is None:
                C.log(f"add app: {did!r} is not installed")
                continue
            nid = item.get("stream")
            if isinstance(nid, int) and nid in self.graph.nodes():
                p = self.graph.props(nid)
                AR.learn(r, p)
                cur = self._stream_devices().get(nid, set())
                if len(cur) == 1:
                    key = "output" if p.get("media.class") == "Stream/Output/Audio" else "input"
                    r[key] = next(iter(cur))
            rules[rid] = AR.normalise_rule(r)
            C.log(f"app list: added {r['name']} ({did})")
            changed = True
        for rid, rp in (patch.get("app_rules") or {}).items():
            if rid not in rules:
                continue
            if rp is None:
                C.log(f"app list: removed {rules[rid]['name']}")
                del rules[rid]
                changed = True
                continue
            if not isinstance(rp, dict):
                continue
            for k in ("output", "input"):
                if k in rp:
                    rules[rid][k] = None if not rp[k] else str(rp[k])
                    changed = True
        if changed:
            self.enforced.clear()   # apply the new choices to running streams too
        return changed

    def _stream_devices(self):
        """{stream node id: set of device names it is linked to}"""
        g = self.graph
        devs = {}
        for nid, n in g.nodes().items():
            p = n["info"].get("props", {})
            if p.get("media.class") in ("Audio/Sink", "Audio/Source", "Audio/Source/Virtual"):
                devs[nid] = p.get("node.name")
        out = {}
        for link in g.links():
            if link["in_node"] in devs and link["out_node"] not in devs:
                out.setdefault(link["out_node"], set()).add(devs[link["in_node"]])
            elif link["out_node"] in devs and link["in_node"] not in devs:
                out.setdefault(link["in_node"], set()).add(devs[link["out_node"]])
        return out

    def _guess(self, p):
        key = (p.get("pipewire.access.portal.app_id"), p.get("application.process.binary"),
               p.get("application.name"))
        if key not in self.guess_cache:
            if len(self.guess_cache) > 300:
                self.guess_cache.clear()
            did = AR.guess_desktop_id(p)
            info = AR.rule_for_desktop(did) if did else None
            self.guess_cache[key] = (did, info)
        return self.guess_cache[key]

    def handle_app_rules(self, inv):
        st = self.state
        rules = st.setdefault("app_rules", {})
        now = time.monotonic()
        if now - self.rules_checked > 10:
            self.rules_checked = now
            gone = [rid for rid, r in rules.items() if not AR.is_installed(r["desktop_id"])]
            for rid in gone:
                C.log(f"app list: {rules[rid]['name']} is no longer installed; removed")
                del rules[rid]
                self.windows.pop(rid, None)
            if gone:
                self.schedule_save()
        out_ok = {e["name"] for e in inv["hw_sinks"] + inv["virtual_sinks"]}
        in_ok = {e["name"] for e in inv["hw_sources"] + inv["virtual_sources"]}
        devices = self._stream_devices()
        status = {rid: {"playing": False, "recording": False, "muted": False,
                        "outputs": [], "inputs": []}
                  for rid in rules}
        listed = {r["desktop_id"] for r in rules.values()}
        unlisted = {}
        live = set()
        streams = {}   # rid -> [stream dict]
        for nid, n in self.graph.nodes().items():
            p = n["info"].get("props", {})
            mc = p.get("media.class")
            if mc not in ("Stream/Output/Audio", "Stream/Input/Audio"):
                continue
            if p.get("node.name", "").startswith(C.NODE_PREFIX):
                continue
            if str(p.get("node.link-group") or p.get("node.group") or "").startswith("loopback"):
                continue
            live.add(nid)
            out = mc == "Stream/Output/Audio"
            cur = devices.get(nid, set())
            rid = next((rid for rid, r in rules.items() if AR.matches(r, p)), None)
            if rid is None:
                did, info = self._guess(p)
                if did and did not in listed and info:
                    u = unlisted.setdefault(did, {"desktop_id": did, "name": info["name"],
                                                  "icon": info["icon"], "stream": nid,
                                                  "playing": False, "recording": False})
                    u["playing" if out else "recording"] = True
                continue
            corked = str(p.get("pulse.corked", "false")).lower() == "true"
            first = self.first_seen.setdefault(nid, now)
            # a stream that just opened counts as playing before it reaches "running"
            active = not corked and (n["info"].get("state") == "running" or now - first < 3)
            streams.setdefault(rid, []).append({
                "nid": nid, "dir": "out" if out else "in", "props": p, "cur": cur,
                "active": active, "media": str(p.get("media.name") or "")})
            s = status[rid]
            s["playing" if out else "recording"] = True
            s["muted"] |= out and bool(self.graph.node_volume(nid)[1])
            bucket = s["outputs" if out else "inputs"]
            bucket.extend(d for d in cur if d not in bucket)

        self.windows = {rid: w for rid, w in self.windows.items() if rid in rules}
        self.dismissed &= live
        targets = {}   # nid -> wanted device (or None = leave alone)
        for rid, rule in rules.items():
            wins = self.windows.setdefault(rid, {})
            for d in ("out", "in"):
                default = rule["output" if d == "out" else "input"]
                sl = [x for x in streams.get(rid, []) if x["dir"] == d]
                use_windows = self.update_windows(rid, wins, d, sl, now)
                for x in sl:
                    want, override = default, False
                    if use_windows:
                        w = next((w for w in wins.values() if w["nid"] == x["nid"]), None)
                        if w is not None and w["device"]:
                            want, override = w["device"], True
                    targets[x["nid"]] = (rid, rule["name"], d, want, override)
            if not wins:
                self.windows.pop(rid, None)

        # WirePlumber remembers the last device an app was moved to. After a
        # per-window override, put the app default back into that memory by
        # re-applying it to one of the app's streams that is on the default.
        fixed = set()
        for nid, (rid, name, d, want, override) in targets.items():
            if override or (rid, d) not in self.mem_dirty or (rid, d) in fixed:
                continue
            if any(o and r == rid and dd == d for r, _, dd, _, o in targets.values()):
                continue   # some window still overrides; fix later
            fixed.add((rid, d))
            self.mem_dirty.discard((rid, d))
            if want and want == self.enforced.get(nid) and devices.get(nid) == {want}:
                self.move_stream(nid, want)
            elif not want and nid not in self.overridden:
                self.run(["pw-metadata", str(nid), "target.object", "-1"])
        for nid, (rid, name, d, want, override) in targets.items():
            ok = out_ok if d == "out" else in_ok
            cur = devices.get(nid, set())
            if override:
                self.overridden.add(nid)
                self.mem_dirty.add((rid, d))
            elif not want:
                # app default is "System default": only undo a window override
                if nid not in self.overridden:
                    continue
                self.overridden.discard(nid)
                want = self.default_node("default.audio.sink" if d == "out"
                                         else "default.audio.source")
                if not want:
                    continue
            if want not in ok:
                continue
            if cur == {want}:
                self.enforced[nid] = want
                continue
            if self.enforced.get(nid) == want:
                continue   # moved once already; it is on its way (or the user moved it)
            self.enforced[nid] = want
            C.log(f"app rule: {name} {'output' if d == 'out' else 'input'} "
                  f"(stream {nid}) -> {want}")
            self.move_stream(nid, want)
        self.enforced = {k: v for k, v in self.enforced.items() if k in live}
        self.overridden &= live
        self.first_seen = {k: v for k, v in self.first_seen.items() if k in live}
        self.app_status = status
        self.unlisted = sorted(unlisted.values(), key=lambda u: u["name"].lower())
        self.app_windows = self.windows_snapshot(now)

    # ---------------------------------------------------- per-window rows

    def linger(self):
        return float(self.state.get("settings", {}).get("window_linger_s", 30))

    def update_windows(self, rid, wins, d, sl, now):
        """Keep the window sub-rows of one app and direction up to date.
        Returns True while per-window choices apply (two or more playing)."""
        mine = {k: w for k, w in wins.items() if w["dir"] == d}
        by_nid = {w["nid"]: w for w in mine.values() if w["nid"] is not None}
        cand = [x for x in sl if x["nid"] not in self.dismissed]
        # a window that was re-opened (Chromium closes a paused tab's stream)
        # takes back its row: same title, row not bound to a live stream
        live_ids = {x["nid"] for x in sl}
        for w in mine.values():
            if w["nid"] is not None and w["nid"] not in live_ids:
                w["nid"] = None
        for x in cand:
            if x["nid"] in by_nid:
                continue
            free = [w for w in mine.values() if w["nid"] is None and w["media"] == x["media"]]
            if free:
                w = min(free, key=lambda w: w["seq"])
                w["nid"] = x["nid"]
                by_nid[x["nid"]] = w
        active = [x for x in cand if x["active"]]
        if mine or len(active) >= 2:
            for x in cand:
                if x["nid"] not in by_nid:
                    self.window_seq += 1
                    k = f"{d}{self.window_seq}"
                    w = wins[k] = mine[k] = {
                        "dir": d, "nid": x["nid"], "media": x["media"], "device": None,
                        "seq": self.window_seq, "last_active": now}
                    by_nid[x["nid"]] = w
        act_ids = {x["nid"] for x in active}
        for k, w in list(mine.items()):
            if w["nid"] in act_ids:
                w["last_active"] = now
            elif now - w["last_active"] > self.linger():
                del wins[k], mine[k]
        if len(mine) < 2:          # one window left: back to the app's own choice
            for k in list(mine):
                del wins[k]
            return False
        return sum(1 for w in mine.values() if w["nid"] in act_ids) >= 2

    def windows_snapshot(self, now):
        out = {}
        devs = self._stream_devices()
        generic = {"", "playback", "audio stream", "audiostream", "output", "record",
                   "recording", "capture", "audio capture", "pulseaudio"}
        for rid, wins in self.windows.items():
            rows = []
            for d in ("out", "in"):
                mine = sorted((w for w in wins.values() if w["dir"] == d), key=lambda w: w["seq"])
                medias = [w["media"] for w in mine]
                for i, (k, w) in enumerate(((k, w) for w in mine
                                            for k, ww in wins.items() if ww is w), 1):
                    m = w["media"]
                    label = m if m.lower() not in generic and medias.count(m) == 1 \
                        else f"Window {i}"
                    active = w["nid"] is not None and \
                        self.graph.nodes().get(w["nid"], {}).get("info", {}).get("state") == "running"
                    left = None if active else max(0, int(self.linger() - (now - w["last_active"])))
                    rows.append({"id": k, "dir": d, "label": label, "media": m,
                                 "device": w["device"], "active": active, "expires_in": left,
                                 "current": sorted(devs.get(w["nid"], set()))
                                 if w["nid"] is not None else []})
            if rows:
                out[rid] = rows
        return out

    def patch_windows(self, patch):
        changed = False
        for rid, wp in (patch.get("app_windows") or {}).items():
            wins = self.windows.get(rid, {})
            for k, v in (wp or {}).items():
                w = wins.get(k)
                if w is None:
                    continue
                if v is None:      # remove the row: that window follows the app again
                    if w["nid"] is not None:
                        self.dismissed.add(w["nid"])
                    del wins[k]
                elif isinstance(v, dict) and "device" in v:
                    w["device"] = None if not v["device"] else str(v["device"])
                changed = True
        sp = patch.get("settings")
        if isinstance(sp, dict) and "window_linger_s" in sp:
            st = self.state.setdefault("settings", {})
            st["window_linger_s"] = int(C.clamp(int(sp["window_linger_s"]), 5, 3600))
            changed = True
            self.schedule_save()
        if changed:
            self.enforced.clear()
        return changed

    # ------------------------------------------------------------- reset

    def reset_channels(self, req):
        """Unstick strips/buses: close and reopen the device (like replugging
        it) and restart Sluice's own gain stage for that channel."""
        st = self.state
        jobs = []   # (kind, device name, child key)
        for sid in req.get("strips") or []:
            s = st["strips"].get(sid)
            if not s:
                continue
            if s.get("sink"):
                jobs.append(("sink", s["sink"], f"strip.{sid}"))
            else:
                src = s.get("source") or self.default_node("default.audio.source")
                jobs.append(("source", src, f"strip.{sid}"))
        for bid in req.get("buses") or []:
            b = st["buses"].get(bid)
            if not b:
                continue
            jobs.append(("sink" if bid.startswith("A") else "source", b.get("device"), f"bus.{bid}"))
        for kind, dev, key in jobs:
            C.log(f"reset {key}" + (f" (device {dev})" if dev else ""))
            if dev:
                self.suspend(dev, True)
            ch = self.children.get(key)
            if ch is not None:
                ch.stop()
                ch.next_start = time.monotonic() + 1.0

        def resume():
            for kind, dev, _ in jobs:
                if dev:
                    self.suspend(dev, False)
            self.queue_reconcile()
            return False
        if jobs:
            GLib.timeout_add(1000, resume)

    def move_stream(self, nid, device):
        """What pactl does too: set the stream's target in the "default"
        metadata. WirePlumber moves it and remembers it per program. Not with
        pactl itself: a sandboxed program must not reach the PulseAudio
        server, which can create files and open network ports for it."""
        serial = self.graph.props(self.graph.node_id(device)).get("object.serial")
        if serial is not None:
            self.run(["pw-metadata", str(nid), "target.object", str(serial), "Spa:Id"])

    def suspend(self, device, on):
        nid = self.graph.node_id(device)
        if nid is not None:
            self.run(["pw-cli", "send-command", str(nid), "Suspend" if on else "Start", "{}"])

    def move_app(self, key, sink):
        """Send every playback stream of one program to the sink `sink`."""
        inv = self.inventory
        # skip (not fail) bad requests: a move can share a batched patch
        # with fader changes that must still go through
        if sink not in {e["name"] for e in inv.get("hw_sinks", []) + inv.get("virtual_sinks", [])}:
            C.log(f"move: no output device named {sink!r}")
            return
        app = next((a for a in self.apps if a["key"] == key), None)
        if app is None:
            C.log(f"move: no program {key!r} is playing")
            return
        C.log(f"moving {app['name']} ({len(app['streams'])} stream(s)) to {sink}")
        for s in app["streams"]:
            self.move_stream(s["id"], sink)

    def mute_app(self, key, mute):
        """The app's own mute, which the desktop can set too. It comes before
        the strips. WirePlumber remembers it for the app's next streams."""
        app = next((a for a in self.apps if a["key"] == key), None)
        if app is None:
            C.log(f"mute: no program {key!r} is playing")
            return
        C.log(f"{'muting' if mute else 'unmuting'} {app['name']}")
        for s in app["streams"]:
            if bool(self.graph.node_volume(s["id"])[1]) != mute:
                self.run(["pw-cli", "set-param", str(s["id"]), "Props",
                          f"{{ mute: {'true' if mute else 'false'} }}"])

    def strip_source_ports(self, sid):
        g = self.graph
        s = self.state["strips"][sid]
        if sid.startswith("hw"):
            nid = g.node_id(s.get("source")) if s.get("source") else None
            return g.ports(nid, "output", monitor=False) if nid else []
        nid = g.node_id(s.get("sink"))
        if nid is None:
            return []
        partner = self.loopback_partner(nid)
        if partner is not None:
            return g.ports(partner, "output", monitor=False)
        return g.ports(nid, "output", monitor=True)

    def default_node(self, key):
        for o in self.graph.objects.values():
            if o.get("type") != "PipeWire:Interface:Metadata":
                continue
            if o.get("props", {}).get("metadata.name") != "default" and \
                    (o.get("info") or {}).get("props", {}).get("metadata.name") != "default":
                continue
            for item in o.get("metadata", []) or []:
                if item.get("key") == key:
                    val = item.get("value")
                    if isinstance(val, dict):
                        return val.get("name")
        return None

    # ---------------------------------------------- first-run wiring import

    def import_existing_wiring(self, inv):
        """Read how the virtual devices are wired today and copy that into
        strip routes, so taking over changes nothing you can hear."""
        g = self.graph
        st = self.state
        hw_sinks = {e["name"] for e in inv["hw_sinks"]}
        legacy = set()
        a_order = []
        reached_by = {}
        for v in inv["virtual_sinks"]:
            nid = g.node_id(v["name"])
            reached = self.trace_to_hardware(nid, hw_sinks, legacy)
            reached_by[C.virtual_strip_id(v["name"])] = reached
            for name in reached:
                if name not in a_order:
                    a_order.append(name)
        if not a_order:
            dflt = self.default_node("default.audio.sink")
            if dflt in hw_sinks:
                a_order.append(dflt)
            elif inv["hw_sinks"]:
                a_order.append(inv["hw_sinks"][0]["name"])
        if len(a_order) > st["hw_bus_count"]:
            st["hw_bus_count"] = min(len(a_order), C.MAX_HW_BUSES)
            C.normalise_state(st)
        for i, name in enumerate(a_order[:st["hw_bus_count"]], 1):
            st["buses"][f"A{i}"]["device"] = name
        for sid, reached in reached_by.items():
            routes = [f"A{a_order.index(n) + 1}" for n in reached
                      if a_order.index(n) < st["hw_bus_count"]]
            st["strips"][sid]["routes"] = sorted(routes)
        src = self.default_node("default.audio.source")
        hw_src = {e["name"] for e in inv["hw_sources"]}
        if src in hw_src:
            st["strips"]["hw1"]["source"] = src
        elif inv["hw_sources"]:
            st["strips"]["hw1"]["source"] = inv["hw_sources"][0]["name"]
        st["legacy_unlink"] = sorted(legacy)
        st["imported"] = True
        C.log("imported existing wiring: " + json.dumps({
            "A buses": {f"A{i}": n for i, n in enumerate(a_order, 1)},
            "routes": {sid: st["strips"][sid]["routes"] for sid in reached_by},
            "legacy loopbacks": sorted(legacy)}))
        C.save_state(st)

    def trace_to_hardware(self, start, hw_sinks, legacy):
        g = self.graph
        reached, seen, queue = [], set(), [start]
        while queue:
            nid = queue.pop(0)
            if nid is None or nid in seen:
                continue
            seen.add(nid)
            mc = g.props(nid).get("media.class", "")
            if mc == "Audio/Sink":
                ports = g.ports(nid, "output", monitor=True)
                partner = self.loopback_partner(nid)
                if partner is not None:
                    ports += g.ports(partner, "output", monitor=False)
            elif mc == "Stream/Output/Audio":
                ports = g.ports(nid, "output", monitor=False)
            else:
                continue
            port_ids = {p.id for p in ports}
            for link in g.links():
                if link["out_port"] not in port_ids:
                    continue
                tgt = link["in_node"]
                tp = g.props(tgt)
                tname = tp.get("node.name", "")
                tmc = tp.get("media.class", "")
                if tname.startswith(C.NODE_PREFIX):
                    continue
                if tmc == "Audio/Sink":
                    if tname in hw_sinks:
                        if tname not in reached:
                            reached.append(tname)
                    else:
                        queue.append(tgt)
                elif tmc == "Stream/Input/Audio":
                    partner = self.loopback_partner(tgt)
                    if partner is not None:
                        legacy.add(g.props(partner).get("node.name"))
                        queue.append(partner)
        return reached

    # ------------------------------------------------------------ reconcile

    def queue_reconcile(self):
        if not self.reconcile_queued:
            self.reconcile_queued = True
            GLib.idle_add(self._reconcile_idle)

    def _reconcile_idle(self):
        self.reconcile_queued = False
        self.reconcile()
        return False

    def is_pending(self, key):
        return self.pending.get(key, 0) > time.monotonic()

    def mark_pending(self, key):
        self.pending[key] = time.monotonic() + PENDING_SECONDS

    def reconcile(self):
        g = self.graph
        if not g.ready:
            return
        st = self.state
        inv = self.scan_inventory()
        if self.adopt_virtual_devices(inv):
            self.schedule_save()
        if self.need_import:
            self.import_existing_wiring(inv)
            self.need_import = False
        self.inventory = inv
        self.apps = self.scan_apps()
        self.handle_app_rules(inv)

        present_sinks = {e["name"] for e in inv["virtual_sinks"]}
        present_vsrc = {e["name"] for e in inv["virtual_sources"]}
        hw_strips = C.hw_strip_ids(st)
        v_strips = [C.virtual_strip_id(n) for n in sorted(present_sinks)]
        hw_buses = C.hw_bus_ids(st)
        v_buses = sorted((bid for bid, b in st["buses"].items()
                          if bid.startswith("B") and b.get("device") in present_vsrc),
                         key=lambda b: int(b[1:]))
        self.layout = {"hw_strips": hw_strips, "virtual_strips": v_strips,
                       "hw_buses": hw_buses, "virtual_buses": v_buses}

        # which gain stages should exist
        wanted = {}
        for sid in hw_strips:
            if st["strips"][sid].get("source"):
                wanted[f"strip.{sid}"] = f"Sluice strip {sid.upper()}"
        for sid in v_strips:
            sink = st["strips"][sid]["sink"]
            desc = next((e["description"] for e in inv["virtual_sinks"]
                         if e["name"] == sink), sink)
            wanted[f"strip.{sid}"] = f"Sluice strip {desc}"
        for bid in hw_buses + v_buses:
            if st["buses"][bid].get("device"):
                wanted[f"bus.{bid}"] = f"Sluice bus {bid}"
        self.sync_children(wanted)

        # gains and mutes; a stage is "ready" once PipeWire shows our values
        active_strips = [k[6:] for k in wanted if k.startswith("strip.")]
        mutes = C.effective_mutes(st, active_strips)
        ready = {}
        status = {}
        for key, ch in self.children.items():
            nid = g.node_id(ch.out_name)
            in_id = g.node_id(ch.in_name)
            if key.startswith("strip."):
                sid = key[6:]
                gain, mute = st["strips"][sid]["gain_db"], mutes.get(sid, False)
            else:
                b = st["buses"][key[4:]]
                gain, mute = b["gain_db"], b["mute"]
            ok = False
            if nid is not None and in_id is not None:
                if self.apply_volume(nid, gain, mute):
                    self.armed.add(nid)
                ok = nid in self.armed
            ready[key] = ok
            status[key] = {"present": nid is not None and in_id is not None,
                           "ready": ok}
        live = set(g.nodes())
        self.armed &= live
        self.vol_sent = {k: v for k, v in self.vol_sent.items() if k in live}
        self.node_status = status

        self.sync_links(inv, ready, active_strips)
        self.emit_if_changed()

    def sync_children(self, wanted):
        now = time.monotonic()
        for key in list(self.children):
            if key not in wanted:
                self.children.pop(key).stop()
        for key, desc in wanted.items():
            ch = self.children.get(key)
            if ch is None:
                ch = self.children[key] = Child(key, desc)
            if C.DRY_RUN:
                continue  # never create real nodes next to a live engine's
            if not ch.alive() and ch.proc is None and ch.next_start <= now:
                C.log(f"starting {ch.out_name}")
                ch.start()

    def apply_volume(self, nid, gain_db, mute):
        vols, cur_mute = self.graph.node_volume(nid)
        lin = C.db_to_linear(gain_db)
        if vols:
            same = all(abs(v - lin) <= 1e-4 + 1e-3 * lin for v in vols) \
                and bool(cur_mute) == bool(mute)
            if same:
                return True
        n = len(vols) if vols else 2
        if C.DRY_RUN:
            return True
        # resend only if we have not just asked for exactly this; a different
        # value sent in between (mute, unmute, mute...) must not block it
        # One pw-cli per node at a time, so changes can't land out of order;
        # while one runs, newer values wait and only the latest is sent.
        if nid in self.vol_inflight:
            return False
        want = (round(lin, 6), bool(mute))
        last = self.vol_sent.get(nid)
        now = time.monotonic()
        if last is None or last[0] != want or now - last[1] > PENDING_SECONDS:
            self.vol_sent[nid] = (want, now)
            vol_list = ", ".join(f"{lin:.6f}" for _ in range(n))
            proc = self.run(["pw-cli", "set-param", str(nid), "Props",
                             f"{{ mute: {'true' if mute else 'false'}, "
                             f"channelVolumes: [ {vol_list} ] }}"])
            if proc is not None:
                self.vol_inflight.add(nid)
                proc.wait_async(None, self._volume_done, nid)
        return False

    def _volume_done(self, proc, res, nid):
        try:
            proc.wait_finish(res)
        except GLib.Error:
            pass
        self.vol_inflight.discard(nid)
        self.queue_reconcile()

    def meter_targets(self):
        """{('strip'|'bus', id, 'L'|'R'): meter input Port}"""
        g = self.graph
        out = {}
        meter_nodes = []
        for nid, n in g.nodes().items():
            name = n["info"].get("props", {}).get("node.name", "")
            if name.startswith(C.METER_NODE_PREFIX):
                meter_nodes.append(nid)
                for p in g.ports(nid, "input"):
                    parts = p.name.split(".")
                    if len(parts) == 3 and parts[0] in ("strip", "bus") \
                            and parts[2] in ("L", "R"):
                        out[(parts[0], parts[1], parts[2])] = p
        return out, meter_nodes

    def sync_links(self, inv, ready, active_strips):
        g = self.graph
        st = self.state
        meters, meter_nodes = self.meter_targets()

        def node_ports(name, direction):
            nid = g.node_id(name)
            if nid is None:
                return []
            return g.ports(nid, direction, monitor=False if direction == "output" else None)

        def meter_pairs(kind, ident, out_ports):
            pairs = set()
            for i, side in enumerate(("L", "R")):
                mp = meters.get((kind, ident, side))
                if mp is not None and out_ports:
                    want_ch = "FL" if side == "L" else "FR"
                    src = next((p for p in out_ports if p.channel == want_ch),
                               out_ports[min(i, len(out_ports) - 1)])
                    pairs.add((src.id, mp.id))
            return pairs

        want = set()
        bus_fed = set()
        for sid in active_strips:
            key = f"strip.{sid}"
            if not ready.get(key):
                continue
            s_out = node_ports(C.strip_node(sid), "output")
            s_in = node_ports(C.strip_node(sid) + ".in", "input")
            routed = False
            for bid in st["strips"][sid]["routes"]:
                if not ready.get(f"bus.{bid}"):
                    continue
                pairs = map_ports(s_out, node_ports(C.bus_node(bid) + ".in", "input"))
                if pairs:
                    want |= pairs
                    routed = True
                    bus_fed.add(bid)
            mp = meter_pairs("strip", sid, s_out)
            want |= mp
            if routed or mp:
                want |= map_ports(self.strip_source_ports(sid), s_in)

        for key in self.children:
            if not key.startswith("bus.") or not ready.get(key):
                continue
            bid = key[4:]
            b_out = node_ports(C.bus_node(bid), "output")
            if bid in bus_fed:
                dev = g.node_id(st["buses"][bid].get("device"))
                if dev is not None:
                    want |= map_ports(b_out, g.ports(dev, "input"))
            want |= meter_pairs("bus", bid, b_out)

        # which existing links are ours to keep or remove
        managed_in = set(meter_nodes)
        managed_out = set()
        for ch in self.children.values():
            for name, bucket in ((ch.in_name, managed_in), (ch.out_name, managed_out)):
                nid = g.node_id(name)
                if nid is not None:
                    bucket.add(nid)
        for sid in active_strips:
            if sid.startswith("v-"):
                nid = g.node_id(st["strips"][sid].get("sink"))
                partner = self.loopback_partner(nid) if nid is not None else None
                if partner is not None:
                    managed_out.add(partner)
        for name in st.get("legacy_unlink", []):
            nid = g.node_id(name)
            if nid is not None:
                managed_out.add(nid)

        current = {}
        for link in g.links():
            if link["in_node"] in managed_in or link["out_node"] in managed_out:
                current[(link["out_port"], link["in_port"])] = link["id"]

        for pair in want - current.keys():
            key = ("link",) + pair
            if not self.is_pending(key):
                self.mark_pending(key)
                self.run(["pw-link", str(pair[0]), str(pair[1])])
        for pair, link_id in current.items():
            if pair in want:
                continue
            key = ("unlink", link_id)
            if not self.is_pending(key):
                self.mark_pending(key)
                self.run(["pw-link", "-d", str(link_id)])

    def run(self, argv):
        if C.DRY_RUN:
            C.log("DRY RUN would run: " + " ".join(self.describe_arg(a) for a in argv))
            return
        try:
            return Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_SILENCE
                                      | Gio.SubprocessFlags.STDERR_SILENCE)
        except GLib.Error as e:
            C.log(f"{argv[0]} failed: {e.message}")
            return None


    def describe_arg(self, a):
        """For dry-run logs: show port/link ids with their names."""
        if not a.isdigit():
            return a
        o = self.graph.objects.get(int(a))
        if not o:
            return a
        info = o.get("info") or {}
        if o["type"].endswith("Port"):
            pp = info.get("props", {})
            node = self.graph.props(pp.get("node.id")).get("node.name", "?")
            return f"{a}[{node}:{pp.get('port.name')}]"
        if o["type"].endswith("Link"):
            return f"{a}[{self.describe_arg(str(info.get('output-port-id')))} -> " \
                   f"{self.describe_arg(str(info.get('input-port-id')))}]"
        return a


def main():
    sandbox.enter_engine()   # before anything can start a thread
    loop = GLib.MainLoop()
    engine = Engine(loop)
    engine.exit_code = 0
    C.log(f"Sluice engine {__version__} running (pid {os.getpid()})")
    loop.run()
    sys.exit(engine.exit_code)


if __name__ == "__main__":
    main()
