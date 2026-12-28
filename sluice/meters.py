"""Runs the sluice-meter helper and hands its peak readings to the window."""

import os
import subprocess

from gi.repository import GLib

from . import sandbox
from .common import die_with_parent, log

HERE = os.path.dirname(os.path.abspath(__file__))
METER_BIN_CANDIDATES = [
    os.path.join(HERE, "..", "meter", "sluice-meter"),
    os.path.join(HERE, "..", "libexec", "sluice-meter"),
]


def meter_binary():
    for p in METER_BIN_CANDIDATES:
        if os.access(p, os.X_OK):
            return os.path.normpath(p)
    return None


class MeterHelper:
    """One PipeWire node ("sluice.meters.<pid>") with an input port per
    meter channel. The engine links the ports; this reads the peaks."""

    def __init__(self, on_levels):
        self.on_levels = on_levels
        self.ports = []
        self.proc = None
        self.watch = 0
        self.buf = b""
        self.node_name = f"sluice.meters.{os.getpid()}"

    def set_ports(self, ports):
        ports = list(ports)
        if ports == self.ports and self.proc and self.proc.poll() is None:
            return
        self.stop()
        self.ports = ports
        if not ports:
            return
        exe = meter_binary()
        if exe is None:
            log("sluice-meter helper not found; meters disabled")
            return
        rules = sandbox.for_meter(exe)

        def before_start():
            die_with_parent()
            if rules is not None:
                sandbox.enter(rules)
        try:
            self.proc = subprocess.Popen(
                [exe, "--name", self.node_name] + ports,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, bufsize=0, preexec_fn=before_start)
        finally:
            if rules is not None:
                os.close(rules)
        os.set_blocking(self.proc.stdout.fileno(), False)
        self.watch = GLib.io_add_watch(self.proc.stdout.fileno(), GLib.PRIORITY_DEFAULT,
                                       GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                                       self._on_read)

    def _on_read(self, fd, cond):
        if cond & GLib.IO_IN:
            try:
                while True:
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        cond |= GLib.IO_HUP
                        break
                    self.buf += chunk
            except BlockingIOError:
                pass
            if b"\n" in self.buf:
                lines = self.buf.split(b"\n")
                self.buf = lines[-1]
                last = lines[-2]
                try:
                    vals = [float(x) for x in last.split()]
                except ValueError:
                    vals = []
                if len(vals) == len(self.ports):
                    self.on_levels(dict(zip(self.ports, vals)))
        if cond & (GLib.IO_HUP | GLib.IO_ERR):
            self.watch = 0
            return False
        return True

    def stop(self):
        if self.watch:
            GLib.source_remove(self.watch)
            self.watch = 0
        if self.proc is not None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.terminate()
                self.proc.wait(1)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
            self.proc = None
        self.buf = b""
