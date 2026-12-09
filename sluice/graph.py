"""A live copy of the PipeWire graph, fed by `pw-dump --monitor`.

pw-dump prints the whole graph as one JSON array, then one array per batch of
changes. Each array starts with "[" and ends with "]" alone on a line, which is
how this splits the stream. Removed objects arrive as {"id": N, "info": null}.
"""

import json
import os
import signal
import subprocess

from gi.repository import GLib

from .common import log

CHANNEL_ORDER = ["MONO", "FL", "FR", "FC", "LFE", "RL", "RR", "SL", "SR"]


class Port:
    __slots__ = ("id", "node_id", "name", "direction", "channel", "monitor")

    def __init__(self, obj):
        info = obj["info"]
        props = info.get("props", {})
        self.id = obj["id"]
        self.node_id = props.get("node.id")
        self.name = props.get("port.name", "")
        self.direction = info.get("direction")
        self.channel = props.get("audio.channel", "")
        self.monitor = bool(props.get("port.monitor", False))

    def sort_key(self):
        ch = self.channel
        idx = CHANNEL_ORDER.index(ch) if ch in CHANNEL_ORDER else 100
        return (idx, self.id)


class Graph:
    def __init__(self, on_change, on_exit=None):
        self.objects = {}
        self.ready = False
        self._on_change = on_change
        self._on_exit = on_exit
        self._lines = []
        self._partial = b""
        self._change_pending = False
        self._index = None
        self.proc = subprocess.Popen(
            ["pw-dump", "--monitor", "--no-colors"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        os.set_blocking(self.proc.stdout.fileno(), False)
        self._watch = GLib.io_add_watch(
            self.proc.stdout.fileno(), GLib.PRIORITY_DEFAULT,
            GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._on_readable)

    def close(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    # ------------------------------------------------------------- reading

    def _on_readable(self, fd, cond):
        if cond & GLib.IO_IN:
            while True:
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    break
                if not chunk:
                    cond |= GLib.IO_HUP
                    break
                self._feed(chunk)
        if cond & (GLib.IO_HUP | GLib.IO_ERR):
            log("pw-dump ended; PipeWire went away")
            if self._on_exit:
                self._on_exit()
            return False
        return True

    def _feed(self, chunk):
        data = self._partial + chunk
        *lines, self._partial = data.split(b"\n")
        for raw in lines:
            line = raw.decode("utf-8", "replace")
            self._lines.append(line)
            if line == "]":
                text = "\n".join(self._lines)
                self._lines = []
                try:
                    batch = json.loads(text)
                except ValueError as e:
                    log(f"could not parse pw-dump output: {e}")
                    continue
                self._apply(batch)

    def _apply(self, batch):
        for obj in batch:
            oid = obj.get("id")
            if obj.get("info") is None:
                self.objects.pop(oid, None)
                continue
            old = self.objects.get(oid)
            if old is not None and old.get("type") == obj.get("type"):
                # keep params that this update did not repeat
                oldp = (old.get("info") or {}).get("params") or {}
                newp = obj["info"].get("params")
                if newp is not None and oldp:
                    merged = dict(oldp)
                    merged.update(newp)
                    obj["info"]["params"] = merged
                elif newp is None and oldp:
                    obj["info"]["params"] = oldp
            self.objects[oid] = obj
        self._index = None
        self.ready = True
        if not self._change_pending:
            self._change_pending = True
            GLib.timeout_add(30, self._emit_change)

    def _emit_change(self):
        self._change_pending = False
        self._on_change()
        return False

    # ------------------------------------------------------------- queries

    def _build_index(self):
        nodes, by_name, ports, links = {}, {}, {}, []
        for oid, o in self.objects.items():
            t = o.get("type", "")
            if t == "PipeWire:Interface:Node":
                nodes[oid] = o
                name = o["info"].get("props", {}).get("node.name")
                if name is not None:
                    by_name.setdefault(name, oid)
            elif t == "PipeWire:Interface:Port":
                p = Port(o)
                ports.setdefault(p.node_id, []).append(p)
            elif t == "PipeWire:Interface:Link":
                info = o["info"]
                links.append({
                    "id": oid,
                    "out_node": info.get("output-node-id"),
                    "out_port": info.get("output-port-id"),
                    "in_node": info.get("input-node-id"),
                    "in_port": info.get("input-port-id"),
                })
        for plist in ports.values():
            plist.sort(key=Port.sort_key)
        self._index = (nodes, by_name, ports, links)

    def _idx(self):
        if self._index is None:
            self._build_index()
        return self._index

    def nodes(self):
        return self._idx()[0]

    def node_id(self, name):
        return self._idx()[1].get(name)

    def props(self, node_id):
        n = self.nodes().get(node_id)
        return n["info"].get("props", {}) if n else {}

    def ports(self, node_id, direction, monitor=None):
        out = []
        for p in self._idx()[2].get(node_id, []):
            if p.direction != direction:
                continue
            if monitor is not None and p.monitor != monitor:
                continue
            out.append(p)
        return out

    def links(self):
        return self._idx()[3]

    def node_volume(self, node_id):
        """(channelVolumes, mute) from the node's Props, or (None, None)."""
        n = self.nodes().get(node_id)
        if not n:
            return None, None
        for p in (n["info"].get("params") or {}).get("Props", []):
            if isinstance(p, dict) and "channelVolumes" in p:
                return p.get("channelVolumes"), p.get("mute")
        return None, None
