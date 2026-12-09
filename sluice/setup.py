"""Per-user setup for Sluice: the parts a package manager can't do.

Each step asks first (terminal: ``sluice-setup``; window: the first-run
dialog). Nothing here needs root: PipeWire and the routing engine run as
your user.

    sluice-setup            ask about each step
    sluice-setup --yes      do every step without asking
    sluice-setup --status   show what is set up
    sluice-setup --undo     remove the virtual devices, engine and tray entry
"""

import json
import os
import shutil
import subprocess
import sys
import time

from . import __version__

HOME = os.path.expanduser("~")
CONFIG = os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config")
DEVICES_CONF = os.path.join(CONFIG, "pipewire", "pipewire.conf.d",
                            "10-sluice-virtual-devices.conf")
AUTOSTART = os.path.join(CONFIG, "autostart", "io.sluice.Mixer-tray.desktop")
MARKER = os.path.join(CONFIG, "sluice", "setup.json")
SERVICE = "sluice-engine.service"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIRS = [os.path.join(HERE, "..", "data"), "/usr/share/sluice"]


def data_file(name):
    for d in DATA_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return os.path.normpath(p)
    raise FileNotFoundError(name)


def run(argv, check=False):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        if check:
            raise RuntimeError(f"{argv[0]}: {e}")
        return None
    if check and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or f"{argv[0]} failed").strip())
    return r


def sink_names():
    r = run(["pactl", "list", "short", "sinks"])
    return [line.split("\t")[1] for line in (r.stdout if r else "").splitlines()
            if "\t" in line]


def sluice_command():
    exe = shutil.which("sluice")
    return exe or "/usr/bin/sluice"


# ------------------------------------------------------------------- steps

def devices_done():
    return os.path.exists(DEVICES_CONF)


def devices_apply():
    os.makedirs(os.path.dirname(DEVICES_CONF), exist_ok=True)
    shutil.copyfile(data_file("10-sluice-virtual-devices.conf"), DEVICES_CONF)
    # PipeWire reads its config at start; this is a ~2 second silence
    run(["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"],
        check=True)
    for _ in range(40):
        if "virtual_input_1" in sink_names():
            return
        time.sleep(0.25)
    raise RuntimeError("PipeWire restarted but the virtual devices did not appear")


def devices_undo():
    if os.path.exists(DEVICES_CONF):
        os.remove(DEVICES_CONF)
        run(["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"])


def engine_done():
    r = run(["systemctl", "--user", "is-enabled", SERVICE])
    return bool(r) and r.stdout.strip() == "enabled"


def engine_apply():
    run(["systemctl", "--user", "daemon-reload"])
    run(["systemctl", "--user", "enable", "--now", SERVICE], check=True)


def engine_undo():
    run(["systemctl", "--user", "disable", "--now", SERVICE])


def tray_done():
    return os.path.exists(AUTOSTART)


def tray_apply():
    os.makedirs(os.path.dirname(AUTOSTART), exist_ok=True)
    with open(AUTOSTART, "w") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Sluice (tray)\n"
                "Comment=Sluice mixer quick access in the system tray\n"
                f"Exec={sluice_command()} --tray\nIcon=io.sluice.Mixer\n"
                "Terminal=false\nX-KDE-autostart-phase=2\n")


def tray_undo():
    if os.path.exists(AUTOSTART):
        os.remove(AUTOSTART)


def default_done():
    r = run(["pactl", "get-default-sink"])
    return bool(r) and r.stdout.strip() == "virtual_input_1"


def default_apply():
    if "virtual_input_1" not in sink_names():
        raise RuntimeError("Virtual A1 doesn't exist yet (set up the virtual devices first)")
    run(["pactl", "set-default-sink", "virtual_input_1"], check=True)


STEPS = [
    dict(id="devices", title="Create the virtual devices",
         detail="Adds Virtual A1–A3 (outputs apps can play into) and Virtual B1–B3 "
                "(microphones apps can record from). Writes one PipeWire config file "
                "in your home folder and restarts the audio system: about 2 seconds "
                "of silence.",
         done=devices_done, apply=devices_apply, undo=devices_undo),
    dict(id="engine", title="Run the routing engine",
         detail="Starts sluice-engine now and at every login, as your user (no admin "
                "rights). It does the actual routing, also with the window closed.",
         done=engine_done, apply=engine_apply, undo=engine_undo),
    dict(id="tray", title="Show Sluice in the system tray at login",
         detail="Adds a quick-access tray icon when you log in.",
         done=tray_done, apply=tray_apply, undo=tray_undo),
    dict(id="default", title="Make Virtual A1 the default output",
         detail="New sound from apps then goes through Sluice. You can change this "
                "any time in Plasma's audio settings.",
         done=default_done, apply=default_apply, undo=None),
]


def pending_steps():
    return [s for s in STEPS if not s["done"]()]


def mark_done(choices):
    os.makedirs(os.path.dirname(MARKER), exist_ok=True)
    with open(MARKER, "w") as f:
        json.dump({"version": 1, "time": int(time.time()), "choices": choices}, f)


def needs_first_run():
    """True when Sluice hasn't been set up (or offered) for this user yet."""
    return not os.path.exists(MARKER) and bool(pending_steps())


def apply_steps(ids, report=print):
    """Run the chosen steps in order; returns {id: error or None}."""
    results = {}
    for s in STEPS:
        if s["id"] not in ids:
            continue
        report(f"{s['title']}…")
        try:
            s["apply"]()
            results[s["id"]] = None
        except Exception as e:   # report and continue with the next step
            results[s["id"]] = str(e)
            report(f"  failed: {e}")
    mark_done(sorted(ids))
    return results


# ------------------------------------------------------------------ terminal

def ask(question, default=True):
    hint = "[Y/n]" if default else "[y/N]"
    while True:
        try:
            a = input(f"{question} {hint} ").strip().lower()
        except EOFError:
            return default
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    for c in ("pactl", "systemctl", "pw-loopback"):
        if not shutil.which(c):
            print(f"Sluice needs '{c}'. On Arch: sudo pacman -S pipewire pipewire-pulse "
                  "wireplumber libpulse", file=sys.stderr)
            return 1
    if "--status" in argv:
        for s in STEPS:
            print(("✔ " if s["done"]() else "✘ ") + s["title"])
        return 0
    if "--undo" in argv:
        for s in reversed(STEPS):
            if s["undo"] and s["done"]() and ("--yes" in argv or ask(f"Undo: {s['title']}?")):
                s["undo"]()
                print(f"  undone: {s['title']}")
        if os.path.exists(MARKER):
            os.remove(MARKER)
        return 0

    print(f"Sluice {__version__} setup for {os.environ.get('USER', 'you')}")
    print("Nothing here needs admin rights; everything runs as your user.\n")
    chosen = []
    for s in STEPS:
        if s["done"]():
            print(f"✔ {s['title']} (already done)")
            continue
        print(f"• {s['title']}\n  {s['detail']}")
        if "--yes" in argv or ask("  Do this?"):
            chosen.append(s["id"])
        print()
    if not chosen:
        print("Nothing to do.")
        mark_done([])
        return 0
    results = apply_steps(chosen)
    failed = {k: v for k, v in results.items() if v}
    print("\nDone." if not failed else "\nFinished with problems; see above.")
    print("Open 'Sluice' from the app menu to start mixing.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
