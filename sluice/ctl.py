"""sluicectl: control Sluice from a terminal, a script or a keyboard shortcut."""

import argparse
import json
import sys

from gi.repository import GLib

from . import __version__
from .client import Sluice, SluiceError

EXAMPLES = """examples:
  sluicectl status
  sluicectl volume "Virtual A1" -6      set to -6 dB
  sluicectl volume A1 +2                2 dB louder
  sluicectl mute hw1 toggle
  sluicectl route "Virtual A2" B1 on
  sluicectl move Firefox "Virtual A2"

STRIP, BUS, APP and DEVICE take an id or a name, as shown by "sluicectl status".
"""


def find(items, text, what):
    """An item by id or name; upper and lower case don't matter."""
    for key in ("id", "name"):
        hits = [i for i in items if i.get(key, "").lower() == text.lower()]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise SluiceError(f"more than one {what} is called {text!r}; use its id: "
                              + ", ".join(i["id"] for i in hits))
    raise SluiceError(f"no {what} {text!r}; there is: "
                      + (", ".join(i["id"] for i in items) or "none"))


def channel(st, text):
    """(is it a strip?, item). A strip's name wins over nothing; ids never clash."""
    item = find(st["strips"] + st["buses"], text, "strip or bus")
    return item in st["strips"], item


def onoff(word, now):
    return {"on": True, "off": False, "toggle": not now}[word]


def show(st):
    def db(x):
        return f"{x['gain_db']:+.1f} dB" + ("  muted" if x["mute"] else "")
    names = {d["id"]: d["name"] for group in st["devices"].values() for d in group}
    print("Strips")
    for s in st["strips"]:
        print(f"  {s['id']:<18} {s['name']:<16} {db(s)}{'  solo' if s['solo'] else ''}"
              f"  -> {', '.join(s['routes']) or 'nothing'}")
    print("Buses")
    for b in st["buses"]:
        dev = names.get(b["device"], b["device"]) or "no device"
        print(f"  {b['id']:<18} {dev:<16} {db(b)}")
    if st["apps"]:
        print("Playing now")
        for a in st["apps"]:
            print(f"  {a['id']:<18} {a['name']:<16} on "
                  + (", ".join(names.get(d, d) for d in a["devices"]) or "nothing")
                  + ("  muted" if a.get("muted") else ""))


def parser():
    p = argparse.ArgumentParser(prog="sluicectl", description="Control the Sluice mixer.",
                                epilog=EXAMPLES,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"Sluice {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    c = sub.add_parser("status", help="show strips, buses and apps")
    c.add_argument("--json", action="store_true", help="everything, for scripts")
    c = sub.add_parser("volume", help="set a fader (-60 to 12), or change it with +N / -N dB")
    c.add_argument("channel", metavar="STRIP|BUS")
    c.add_argument("db", metavar="DB")
    c.add_argument("--by", action="store_true", help="DB is a change, also when negative")
    for name, what in (("mute", "STRIP|BUS"), ("solo", "STRIP")):
        c = sub.add_parser(name, help=f"{name} on, off or toggle")
        c.add_argument("channel", metavar=what)
        c.add_argument("to", choices=("on", "off", "toggle"), nargs="?", default="toggle")
    c = sub.add_parser("route", help="connect or disconnect a strip and a bus")
    c.add_argument("strip", metavar="STRIP")
    c.add_argument("bus", metavar="BUS")
    c.add_argument("to", choices=("on", "off", "toggle"), nargs="?", default="toggle")
    c = sub.add_parser("move", help="move a playing app to another output")
    c.add_argument("app", metavar="APP")
    c.add_argument("device", metavar="DEVICE")
    c = sub.add_parser("mute-app", help="mute or unmute a playing app itself")
    c.add_argument("app", metavar="APP")
    c.add_argument("to", choices=("on", "off", "toggle"), nargs="?", default="toggle")
    sub.add_parser("watch", help="print the state as one line of JSON after every change")
    return p


def run(a):
    s = Sluice()
    st = s.state()
    if a.cmd == "status":
        print(json.dumps(st, indent=2)) if a.json else show(st)
    elif a.cmd == "volume":
        strip, ch = channel(st, a.channel)
        try:
            db = float(a.db)
        except ValueError:
            raise SluiceError(f"{a.db!r} is not a number") from None
        if a.by or a.db.startswith("+"):
            db = max(-60.0, min(12.0, ch["gain_db"] + db))
        (s.set_strip if strip else s.set_bus)(ch["id"], gain_db=db)
    elif a.cmd == "mute":
        strip, ch = channel(st, a.channel)
        (s.set_strip if strip else s.set_bus)(ch["id"], mute=onoff(a.to, ch["mute"]))
    elif a.cmd == "solo":
        ch = find(st["strips"], a.channel, "strip")
        s.set_strip(ch["id"], solo=onoff(a.to, ch["solo"]))
    elif a.cmd == "route":
        ch, bus = find(st["strips"], a.strip, "strip"), find(st["buses"], a.bus, "bus")
        s.set_route(ch["id"], bus["id"], onoff(a.to, bus["id"] in ch["routes"]))
    elif a.cmd == "move":
        app = find(st["apps"], a.app, "playing app")
        dev = find(st["devices"]["virtual_inputs"] + st["devices"]["outputs"], a.device, "output")
        s.move_app(app["id"], dev["id"])
    elif a.cmd == "mute-app":
        app = find(st["apps"], a.app, "playing app")
        s.mute_app(app["id"], onoff(a.to, app["muted"]))
    elif a.cmd == "watch":
        s.watch(lambda new: print(json.dumps(new), flush=True))
        print(json.dumps(st), flush=True)
        GLib.MainLoop().run()


def main():
    try:
        run(parser().parse_args())
    except SluiceError as e:
        print(f"sluicectl: {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, BrokenPipeError):
        sys.stderr.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
