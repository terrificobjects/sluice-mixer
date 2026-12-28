"""What the Sluice installer does, without any window code.

`detect()` looks at the computer, a `Plan` holds the choices, `describe()`
says in words what will happen, and `steps()` does it. Runs as the normal
user; the few things that need admin rights are one pkexec call (ROOT_SCRIPT).
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
PAYLOAD = os.path.dirname(HERE)
sys.path.insert(0, PAYLOAD)

from sluice import __version__  # noqa: E402
from sluice import common as C  # noqa: E402
from sluice import setup as S  # noqa: E402
from sluice import usbreset as USB  # noqa: E402
from sluice import widgets as W  # noqa: E402

HOME = os.path.expanduser("~")
DATA = os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share")
BINDIR = os.path.join(HOME, ".local", "bin")
UNIT = os.path.join(S.CONFIG, "systemd", "user", S.SERVICE)
DESKTOP = os.path.join(DATA, "applications", "io.sluice.Mixer.desktop")
ICON_REL = "icons/hicolor/scalable/apps/io.sluice.Mixer.svg"
DEFAULT_DIR = os.path.join(DATA, "sluice-mixer")
SYSTEM_DIR = "/opt/sluice-mixer"
MARKER = ".sluice-app"
APP_DIRS = ("sluice", "bin", "meter", "data", "plasma")
APP_FILES = ("README.md", "LICENSE")
COMMANDS = ("sluice", "sluice-engine", "sluice-setup", "sluice-uninstall", "sluicectl")

NEEDED = ("python", "pyside6", "python-gobject", "glib2", "pipewire", "pipewire-pulse",
          "wireplumber", "libpulse", "polkit", "xdg-dbus-proxy")
OLD_SOUND = ("pulseaudio", "pulseaudio-alsa", "pulseaudio-bluetooth", "pulseaudio-equalizer",
             "pulseaudio-jack", "pulseaudio-lirc", "pulseaudio-rtp", "pulseaudio-zeroconf")
PROTECTED = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/root", "/run",
             "/sbin", "/sys", "/tmp", "/usr", "/var")

# $1 app files  $2 folder ("" = not needed)  $3 packages to drop first
# $4 where to put the Reset USB helper ("" = not needed)  rest: packages to install
ROOT_SCRIPT = r"""
set -eu
umask 022
src=$1; dest=$2; old=$3; helper=$4; shift 4
if [ $# -gt 0 ]; then
    # download everything before removing anything
    pacman -Sw --needed --noconfirm -- "$@"
    if [ -n "$old" ]; then pacman -Rdd --noconfirm -- $old; fi
    # --ask 4: say yes to replacing a conflicting package (jack2 -> pipewire-jack)
    pacman -S --needed --noconfirm --ask 4 -- "$@"
elif [ -n "$old" ]; then
    pacman -R --noconfirm -- $old
fi
if [ -n "$dest" ]; then
    if [ -d "$dest" ] && [ ! -e "$dest/.sluice-app" ] && [ -n "$(ls -A "$dest")" ]; then
        echo "$dest is not empty" >&2; exit 1
    fi
    mkdir -p "$dest"
    for f in sluice bin meter data plasma README.md LICENSE .sluice-app; do
        rm -rf "${dest:?}/${f:?}"
        cp -r --no-preserve=ownership "$src/$f" "$dest/$f"
    done
    chown -R root:root "${dest:?}"
    chmod -R u=rwX,go=rX "${dest:?}"
fi
if [ -n "$helper" ]; then
    install -d -o root -g root -m 755 "$(dirname "$helper")"
    install -o root -g root -m 644 "$src/sluice/usbreset.py" "$helper"
fi
"""


class InstallError(Exception):
    pass


def run(argv, check=True, timeout=60, **kw):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, **kw)
    except (OSError, subprocess.TimeoutExpired) as e:
        if check:
            raise InstallError(f"{argv[0]}: {e}")
        return None
    if check and r.returncode != 0:
        raise InstallError((r.stderr or r.stdout or f"{argv[0]} failed").strip())
    return r


# --------------------------------------------------------------- the computer

@dataclass
class Found:
    packages: set = field(default_factory=set)
    server: str = ""             # what `pactl info` calls the sound server
    outputs: list = field(default_factory=list)   # [(node name, description)]
    inputs: list = field(default_factory=list)
    default_output: str = ""
    default_input: str = ""
    app_dir: str = ""            # where Sluice is installed now
    counts: tuple = None         # virtual devices now
    state: dict = None           # existing mixer settings

    @property
    def pipewire(self):
        return "PipeWire" in self.server

    @property
    def pulseaudio(self):
        return "pulseaudio" in self.packages

    @property
    def jack(self):
        return next((p for p in ("pipewire-jack", "jack2", "jack") if p in self.packages), "")


def is_sluice_dir(path):
    """An installed copy, never a source checkout."""
    if os.path.exists(os.path.join(path, ".git")):
        return False
    if os.path.exists(os.path.join(path, MARKER)):
        return True
    return all(os.path.exists(os.path.join(path, f)) for f in   # before 2.3
               ("sluice/qt_gui.py", "bin/sluice-engine", "meter/sluice-meter"))


def installed_dir():
    exe = os.path.realpath(os.path.join(BINDIR, "sluice"))
    path = os.path.dirname(os.path.dirname(exe))
    return path if os.path.exists(exe) and is_sluice_dir(path) else ""


def pactl_devices(kind):
    """Real (not virtual) devices: pactl's 'sinks' or 'sources'."""
    r = run(["pactl", "-f", "json", "list", kind], check=False)
    try:
        found = json.loads(r.stdout) if r and r.returncode == 0 else []
    except ValueError:
        found = []
    return sorted(((d["name"], d.get("description") or d["name"]) for d in found
                   if "device.id" in d.get("properties", {})
                   and d.get("properties", {}).get("device.class") != "monitor"
                   and not d["name"].endswith(".monitor")), key=lambda d: d[1].lower())


def detect():
    f = Found()
    r = run(["pacman", "-Qq"], check=False)
    f.packages = set(r.stdout.split()) if r else set()
    r = run(["pactl", "info"], check=False, env={**os.environ, "LC_ALL": "C"})
    info = dict(line.split(": ", 1) for line in (r.stdout if r else "").splitlines()
                if ": " in line)
    f.server = info.get("Server Name", "")
    if f.pipewire:   # PulseAudio's device names are of no use to PipeWire
        f.outputs, f.inputs = pactl_devices("sinks"), pactl_devices("sources")
        f.default_output = info.get("Default Sink", "")
        f.default_input = info.get("Default Source", "")
    f.app_dir = installed_dir()
    f.counts = S.configured_counts()
    if os.path.exists(C.STATE_FILE):
        try:
            with open(C.STATE_FILE) as fh:
                f.state = C.normalise_state(json.load(fh))
        except (OSError, ValueError, TypeError, AttributeError):
            f.state = None
    return f


# ---------------------------------------------------------------- the choices

@dataclass
class Plan:
    found: Found
    folder: str = ""
    inputs: int = S.DEFAULT_VIRTUAL
    outputs: int = S.DEFAULT_VIRTUAL
    alsa: bool = True
    jack: bool = False           # switch JACK apps to PipeWire
    headphones: str = ""         # A1; only used on a first install
    speakers: str = ""           # A2
    microphone: str = ""
    tray: bool = True
    make_default: bool = True
    qpwgraph: bool = False
    pavucontrol: bool = False
    widgets: bool = True         # the Plasma desktop widgets
    usb_reset: bool = False      # needs a helper that only root can change

    def __post_init__(self):
        f = self.found
        self.pick_devices()
        self.folder = self.folder or f.app_dir or DEFAULT_DIR
        self.usb_reset = os.path.exists(USB.HELPER) or had_open_helper(f.app_dir)
        if f.app_dir and f.state:    # an update keeps what was chosen before
            self.tray = os.path.exists(S.AUTOSTART)
            self.make_default = f.default_output == "virtual_input_1"
            self.widgets = (not os.path.isdir(os.path.join(f.app_dir, "plasma"))   # before 2.9.9
                            or W.installed(W.user_folder()))
        if f.counts:
            self.inputs = min(max(f.counts[0], 1), S.MAX_VIRTUAL)
            self.outputs = min(max(f.counts[1], 1), S.MAX_VIRTUAL)

    def pick_devices(self):
        f = self.found
        outs, ins = [n for n, _ in f.outputs], [n for n, _ in f.inputs]
        self.headphones = f.default_output if f.default_output in outs else (outs + [""])[0]
        self.microphone = f.default_input if f.default_input in ins else (ins + [""])[0]

    @property
    def fresh(self):
        """No mixer settings yet, so there is routing to set up."""
        return self.found.state is None

    def packages(self):
        want = list(NEEDED)
        want += ["pipewire-alsa"] * self.alsa + ["pipewire-jack"] * self.jack
        want += ["qpwgraph"] * self.qpwgraph + ["pavucontrol"] * self.pavucontrol
        return [p for p in want if p not in self.found.packages]

    def dropped(self):
        """Packages that have to go first."""
        gone = [p for p in OLD_SOUND if p in self.found.packages]
        return gone + ["sluice-mixer"] * ("sluice-mixer" in self.found.packages)

    def root_folder(self):
        return not writable(self.folder)

    def needs_admin(self):
        return bool(self.packages() or self.dropped() or self.root_folder()
                    or self.helper_needed())

    def helper_needed(self):
        """In a folder only root can change, the app's own copy will do."""
        if not self.usb_reset or self.root_folder():
            return False
        return not (USB.only_root_can_change(USB.HELPER)
                    and same_file(USB.HELPER, os.path.join(PAYLOAD, "sluice", "usbreset.py")))

    def state(self):
        """The mixer settings Sluice will start with (also drawn as a preview)."""
        if not self.fresh:
            return self.found.state
        st = C.normalise_state(C.default_state())
        st["imported"] = True
        a = [d for d in (self.headphones, self.speakers) if d]
        for i, dev in enumerate(a, 1):
            st["buses"][f"A{i}"]["device"] = dev
        for i, name in enumerate(S.output_names(self.outputs), 1):
            st["buses"][f"B{i}"] = {"device": name, "gain_db": 0.0, "mute": False}
        for i, name in enumerate(S.input_names(self.inputs), 1):
            s = C.default_strip(f"Virtual A{i}")
            s.update(sink=name, routes=["A1"])
            st["strips"][C.virtual_strip_id(name)] = s
        if self.microphone:
            st["strips"]["hw1"].update(source=self.microphone, routes=["B1"])
        return C.normalise_state(st)


def preview(plan):
    """What the mixer will look like: (sources, buses).
    sources: [(id, name, detail, [bus ids])], buses: [(id, name, detail)]"""
    st, f = plan.state(), plan.found
    names = dict(f.outputs + f.inputs)
    shown = [f"A{i}" for i in range(1, st["hw_bus_count"] + 1)]
    by_device = {b.get("device"): bid for bid, b in st["buses"].items() if bid[0] == "B"}
    mics = []
    for i, dev in enumerate(S.output_names(plan.outputs), 1):
        mics.append((by_device.get(dev, f"B{i}"), f"Virtual B{i}"))
    sources = []
    for i, dev in enumerate(S.input_names(plan.inputs), 1):
        s = st["strips"].get(C.virtual_strip_id(dev), {})
        sources.append((f"A{i}", f"Virtual A{i}", "Apps play into this", s.get("routes", [])))
    for i in range(1, st["hw_strip_count"] + 1):
        s = st["strips"].get(f"hw{i}", {})
        if s.get("source"):
            sources.append((f"M{i}", names.get(s["source"], "Not connected"), "Microphone or input",
                            s.get("routes", [])))
    buses = []
    for bid in shown:
        dev = st["buses"].get(bid, {}).get("device")
        if dev:
            buses.append((bid, names.get(dev, "Not connected"), "You hear this"))
        elif bid == "A1" and plan.fresh:
            buses.append((bid, "Your main output", "You hear this"))
    buses += [(bid, name, "Discord, OBS and others record this") for bid, name in mics]
    have = {b[0] for b in buses}
    return [(a, b, c, [r for r in routes if r in have]) for a, b, c, routes in sources], buses


def same_file(a, b):
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            return fa.read() == fb.read()
    except OSError:
        return False


def had_open_helper(app_dir):
    """Before 2.3.2 Reset USB always worked, but ran a file any program could change."""
    try:
        with open(os.path.join(app_dir, "sluice", "usbreset.py")) as f:
            return bool(app_dir) and "HELPER =" not in f.read()
    except OSError:
        return False


def nearest_parent(path):
    while not os.path.lexists(path):
        path = os.path.dirname(path)
    return path


def writable(path):
    return os.access(nearest_parent(path), os.W_OK | os.X_OK)


def check_folder(text):
    """(folder to use, problem or None). A folder with other things in it gets
    a sluice-mixer folder inside, so nothing already there is touched."""
    text = text.strip()
    if not text:
        return "", "Choose a folder."
    path = os.path.expanduser(text)
    if not os.path.isabs(path):
        return path, "Use a full path, starting with / or ~."
    path = os.path.realpath(path)
    if re.search(r"""[\x00-\x1f"'`$%\\]""", path):
        return path, "The folder name can't contain quotes, $, %, ` or \\."
    if path == "/" or any(path == p or path.startswith(p + "/") for p in PROTECTED):
        return path, "That is a system folder. For all of the computer, use /opt/sluice-mixer."
    if os.path.lexists(path) and not os.path.isdir(path):
        return path, "That is a file, not a folder."
    if os.path.isdir(path) and not is_sluice_dir(path):
        try:
            used = path in (HOME, "/opt") or bool(os.listdir(path))
        except OSError:
            return path, "That folder can't be opened."
        if used:
            path = os.path.join(path, "sluice-mixer")
            if os.path.isdir(path) and not is_sluice_dir(path) and os.listdir(path):
                return path, f"{path} already has other files in it."
    parent = nearest_parent(path)
    if not os.path.isdir(parent):
        return path, f"{parent} is a file, not a folder."
    vfs = os.statvfs(parent)
    if vfs.f_flag & os.ST_NOEXEC:
        return path, "Programs aren't allowed to run from that drive."
    if vfs.f_bavail * vfs.f_frsize < 5_000_000:
        return path, "That drive is full."
    return path, None


def count_text(inputs, outputs):
    def n(k, what):
        return f"{k} virtual {what}" + ("" if k == 1 else "s")
    return f"{n(inputs, 'input')}, {n(outputs, 'output')}"


def describe(plan):
    """[(title, text)] for the summary page."""
    f, out = plan.found, []
    where = plan.folder + (" (needs your admin password)" if plan.root_folder() else "")
    if f.app_dir and f.app_dir != plan.folder:
        where += f". The old copy in {f.app_dir} is removed."
    out.append(("App files", where))
    n = count_text(plan.inputs, plan.outputs)
    out.append(("Virtual devices", n + (" (unchanged)" if f.counts == (plan.inputs, plan.outputs)
                                        else "")))
    sound = "PipeWire"
    if f.pulseaudio:
        sound += ", replacing PulseAudio"
    if plan.jack and f.jack != "pipewire-jack":
        sound += ", also for JACK apps" + (f" (replaces {f.jack})" if f.jack else "")
    out.append(("Audio system", sound))
    if plan.packages():
        out.append(("Installs", ", ".join(plan.packages())))
    if plan.dropped():
        out.append(("Removes", ", ".join(plan.dropped())))
    if plan.helper_needed():
        out.append(("Reset USB", f"Adds {USB.HELPER} (needs your admin password)"))
    if not plan.fresh:
        out.append(("Your routing", "Kept as it is"))
    if plan.widgets:
        out.append(("Desktop widgets", "Added to Plasma's widget list, for you only"))
    out.append(("At login", "Routing engine" + (" and tray icon" if plan.tray else "")))
    if plan.make_default:
        out.append(("Default output", "Virtual A1"))
    return out


# ---------------------------------------------------------------- doing it

def write_file(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w") as f:
        f.write(text)
    os.replace(path + ".new", path)


def template(name, folder):
    with open(os.path.join(PAYLOAD, "data", name)) as f:
        text = f.read()
    return text.replace("@BINDIR@", BINDIR).replace("@APPDIR@", folder.replace(" ", "%%20"))


def do_admin(plan, log):
    if not shutil.which("pkexec"):
        raise InstallError("pkexec is missing. Install it with: sudo pacman -S polkit")
    dest = plan.folder if plan.root_folder() else ""
    if dest and is_sluice_dir(dest) and not os.path.exists(os.path.join(dest, MARKER)):
        raise InstallError(f"Remove the older Sluice in {dest} first.")
    log("Waiting for your admin password…")
    p = subprocess.Popen(["pkexec", "/bin/sh", "-c", ROOT_SCRIPT, "sluice-installer",
                          PAYLOAD, dest, " ".join(plan.dropped()),
                          USB.HELPER if plan.helper_needed() else "", *plan.packages()],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace")
    tail = []
    for line in p.stdout:
        line = line.rstrip()
        if line:
            log(line)
            tail = (tail + [line])[-4:]
    code = p.wait()
    if code == 126:
        raise InstallError("The admin password was cancelled. Nothing was changed.")
    if code == 127 and not tail:
        raise InstallError("Admin rights were not granted. Nothing was changed.")
    if code != 0:
        hint = ""
        if plan.packages():
            hint = ("\n\nIf packages could not be downloaded, update your system first "
                    "(sudo pacman -Syu), then try again.")
        raise InstallError("\n".join(tail) + hint)


def do_files(plan, log):
    if plan.root_folder():
        return   # done in do_admin
    dest = plan.folder
    os.makedirs(dest, exist_ok=True)
    for name in (*APP_DIRS, *APP_FILES, MARKER):
        src, dst, new = (os.path.join(PAYLOAD, name), os.path.join(dest, name),
                         os.path.join(dest, ".new-" + name))
        if os.path.isdir(new):
            shutil.rmtree(new)
        if os.path.isdir(src):
            shutil.copytree(src, new, ignore=shutil.ignore_patterns("__pycache__"))
            if os.path.isdir(dst):
                shutil.rmtree(dst)
        else:
            shutil.copy2(src, new)
        os.replace(new, dst)
    log(f"Copied Sluice {__version__} to {dest}")


def do_launchers(plan, log):
    os.makedirs(BINDIR, exist_ok=True)
    for c in COMMANDS:
        link = os.path.join(BINDIR, c)
        if os.path.lexists(link):
            if not os.path.islink(link):
                raise InstallError(f"{link} already exists and isn't Sluice's.")
            os.remove(link)
        os.symlink(os.path.join(plan.folder, "bin", c), link)
    write_file(UNIT, template("sluice-engine.service.in", plan.folder))
    write_file(DESKTOP, template("io.sluice.Mixer.desktop.in", plan.folder))
    (W.install if plan.widgets else W.remove)(W.user_folder())
    icon = os.path.join(DATA, ICON_REL)
    os.makedirs(os.path.dirname(icon), exist_ok=True)
    shutil.copyfile(os.path.join(PAYLOAD, "data", ICON_REL), icon)
    run(["systemctl", "--user", "daemon-reload"])
    for c in (["update-desktop-database", "-q", os.path.dirname(DESKTOP)],
              ["kbuildsycoca6", "--noincremental"]):
        if shutil.which(c[0]):
            run(c, check=False)
    log("Added Sluice to the app menu")


def do_audio(plan, log):
    if plan.found.pipewire:
        return
    run(["systemctl", "--user", "stop", "pulseaudio.socket", "pulseaudio.service"], check=False)
    run(["systemctl", "--user", "enable", "--now", "pipewire.socket", "pipewire-pulse.socket",
         "wireplumber.service"])
    for _ in range(40):
        r = run(["pactl", "info"], check=False, env={**os.environ, "LC_ALL": "C"})
        if r and "PipeWire" in r.stdout:
            log("PipeWire is running")
            break
        time.sleep(0.25)
    else:
        raise InstallError("PipeWire is installed but didn't start. Restart the computer, "
                           "then run this installer again.")
    if not plan.fresh:
        return
    # only now can the real devices be seen; pick the main ones
    for _ in range(20):
        now = detect()
        if now.outputs:
            break
        time.sleep(0.25)
    f = plan.found
    f.outputs, f.inputs = now.outputs, now.inputs
    f.default_output, f.default_input = now.default_output, now.default_input
    plan.pick_devices()
    log("Main output: " + dict(f.outputs).get(plan.headphones, "none found yet"))


def do_devices(plan, log):
    want = (plan.inputs, plan.outputs)
    if S.configured_counts() == want and set(S.input_names(want[0])) <= set(S.sink_names()):
        log("Virtual devices are already there")
        return
    try:
        S.devices_apply(*want)
    except RuntimeError as e:
        raise InstallError(str(e))
    log("Created " + count_text(*want))


def do_engine(plan, log):
    if plan.fresh and not os.path.exists(C.STATE_FILE):
        C.save_state(plan.state())
        log("Connected your devices")
    run(["systemctl", "--user", "enable", S.SERVICE])
    run(["systemctl", "--user", "restart", S.SERVICE])
    log("Started the routing engine")


def window_pids():
    out = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if b"\0-m\0sluice.qt_gui" in f.read():
                    out.append(int(pid))
        except OSError:
            pass
    return out


def do_desktop(plan, log):
    # an open window would keep running the old version
    for pid in window_pids():
        try:
            os.kill(pid, signal.SIGTERM)
            log("Closed the open Sluice window")
        except OSError:
            pass
    if plan.tray:
        exe = os.path.join(BINDIR, "sluice")
        S.sluice_command = lambda: exe
        S.tray_apply()
    else:
        S.tray_undo()
    if plan.make_default:
        S.default_apply()
    S.mark_done(["installer"])


def do_cleanup(plan, log):
    old = plan.found.app_dir
    if not old or os.path.realpath(old) == os.path.realpath(plan.folder) \
            or not is_sluice_dir(old):
        return
    if not os.access(old, os.W_OK):
        log(f"The old copy in {old} needs admin rights to remove; it is no longer used.")
        return
    for name in (*APP_DIRS, *APP_FILES, MARKER):
        p = os.path.join(old, name)
        if os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.exists(p):
            os.remove(p)
    if not os.listdir(old):
        os.rmdir(old)
    log(f"Removed the old copy in {old}")


def do_check(plan, log):
    for _ in range(40):
        r = run(["systemctl", "--user", "is-active", S.SERVICE], check=False)
        missing = set(S.input_names(plan.inputs)) - set(S.sink_names())
        if r and r.stdout.strip() == "active" and not missing:
            log("Everything is running")
            return
        time.sleep(0.25)
    raise InstallError("Sluice is installed, but the "
                       + ("virtual devices are missing." if missing
                          else "routing engine isn't running. See: "
                               "journalctl --user -u sluice-engine"))


def steps(plan):
    out = []
    if plan.needs_admin():
        out.append(("Installing what needs admin rights", do_admin))
    out += [("Copying the app", do_files), ("Adding launchers", do_launchers),
            ("Starting PipeWire", do_audio), ("Creating virtual devices", do_devices),
            ("Starting the routing engine", do_engine), ("Setting up your desktop", do_desktop),
            ("Cleaning up", do_cleanup), ("Checking", do_check)]
    return out
