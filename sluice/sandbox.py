"""Keep Sluice's background parts away from everything they don't need.

Uses Landlock, a Linux kernel feature that lets a program give up access for
good, for itself and everything it starts, without admin rights. The engine
can then read the system and a few of its own folders, write only its own
settings, and not use TCP. Your documents, SSH keys and browser data are
out of reach. Of all the programs it could ask to act for it, it reaches only
PipeWire, plus a filtered message bus. The system call limits are in
sluice-engine.service.

On a kernel without Landlock this does nothing except say so.
SLUICE_NO_SANDBOX=1 turns it off, to find out if it is the cause of a problem.
"""

import ctypes
import glob
import os
import re
import select
import shutil
import stat
import subprocess
import sys
import time

from . import common as C

CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446   # same on every CPU type
PR_SET_NO_NEW_PRIVS = 38

EXECUTE, WRITE, READ, READ_DIR = 1, 2, 4, 8
TRUNCATE = 1 << 14
IOCTL_DEV = 1 << 15          # Linux 6.10
CONNECT = 1 << 16            # Linux 7.1: connect to a socket file
SOCKETS_ABI = 9
FILE_RIGHTS = EXECUTE | WRITE | READ | TRUNCATE | IOCTL_DEV | CONNECT
ALL_BY_ABI = {1: (1 << 13) - 1, 2: (1 << 14) - 1, 3: (1 << 15) - 1}
TCP_BIND_CONNECT = 3
SCOPE_ABSTRACT_SOCKETS_SIGNALS = 3

SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt", "/nix/store",
          "/gnu/store", "/proc", "/sys", "/dev/null", "/dev/zero", "/dev/urandom", "/dev/random")

_filter = None               # the message bus filter: (process, pipe)

_libc = ctypes.CDLL(None, use_errno=True)
_libc.syscall.restype = ctypes.c_long


class _Ruleset(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]


class _PathRule(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("allowed", ctypes.c_uint64), ("fd", ctypes.c_int32)]


def _syscall(nr, *args):
    r = _libc.syscall(ctypes.c_long(nr), *args)
    if r < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return r


def landlock_version():
    try:
        return _syscall(CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    except OSError:
        return 0


def build(read=(), write=(), run=(), connect=()):
    """A ruleset fd that allows only this, or None if there is no Landlock."""
    if os.environ.get("SLUICE_NO_SANDBOX") == "1":
        C.log("sandbox: off (SLUICE_NO_SANDBOX=1)")
        return None
    try:
        abi = _syscall(CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
        handled = (ALL_BY_ABI[min(abi, 3)] | (IOCTL_DEV if abi >= 5 else 0)
                   | (CONNECT if abi >= SOCKETS_ABI else 0))
        attr = _Ruleset(handled, TCP_BIND_CONNECT if abi >= 4 else 0,
                        SCOPE_ABSTRACT_SOCKETS_SIGNALS if abi >= 6 else 0)
        size = 24 if abi >= 6 else 16 if abi >= 4 else 8
        ruleset = _syscall(CREATE_RULESET, ctypes.byref(attr), ctypes.c_size_t(size),
                           ctypes.c_uint32(0))
    except OSError as e:
        C.log(f"sandbox: not available on this kernel ({e.strerror})")
        return None
    os.set_inheritable(ruleset, False)
    for paths, rights in ((read, READ | READ_DIR), (run, READ | READ_DIR | EXECUTE),
                          (write, handled & ~(EXECUTE | CONNECT)), (connect, CONNECT)):
        for path in paths:
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue   # not on this computer
            try:
                allowed = rights if stat.S_ISDIR(os.fstat(fd).st_mode) else rights & FILE_RIGHTS
                if not allowed & handled:
                    continue
                rule = _PathRule(allowed & handled, fd)
                _syscall(ADD_RULE, ctypes.c_int(ruleset), ctypes.c_int(1),
                         ctypes.byref(rule), ctypes.c_uint32(0))
            finally:
                os.close(fd)
    return ruleset


def enter(ruleset):
    """Give up everything the ruleset doesn't allow. Only two system calls, so
    it is also safe between fork and exec."""
    if _libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        return False
    return _libc.syscall(ctypes.c_long(RESTRICT_SELF), ctypes.c_int(ruleset),
                         ctypes.c_uint32(0)) == 0


def data_dirs():
    home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    system = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [home] + [d for d in system.split(":") if d]


def _app_entry_dirs():
    """Where the names of installed apps are, following links out of there."""
    out = set()
    for d in data_dirs():
        apps = os.path.join(d, "applications")
        out.add(apps)
        try:
            entries = [e.path for e in os.scandir(apps) if e.is_symlink()]
        except OSError:
            continue
        out.update(p for p in map(os.path.realpath, entries) if p.endswith(".desktop"))
    out.update((os.path.join(data_dirs()[0], "flatpak"), "/var/lib/flatpak",
                "/var/lib/snapd/desktop"))
    return out


def _runtime():
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def pipewire_sockets():
    folder = os.environ.get("PIPEWIRE_RUNTIME_DIR") or _runtime()
    name = os.environ.get("PIPEWIRE_REMOTE") or "pipewire-0"
    return [os.path.join(folder, name), os.path.join(folder, name + "-manager")]


def _bus_folder():
    """An empty folder for the filtered bus. systemd makes one and cleans it up."""
    given = os.environ.get("RUNTIME_DIRECTORY")
    if given:
        folder = given.split(":")[0]
    else:
        for old in glob.glob(os.path.join(_runtime(), "sluice-engine-*")):
            pid = old.rpartition("-")[2]
            if pid.isdigit() and not os.path.exists(f"/proc/{pid}"):
                shutil.rmtree(old, ignore_errors=True)
        folder = os.path.join(_runtime(), f"sluice-engine-{os.getpid()}")
        os.makedirs(folder, mode=0o700, exist_ok=True)
    return folder


def _filter_buses():
    """Start a filter between us and the message buses. Through it, others can
    call the engine, but the engine can't ask them for anything: on an open bus
    it could have systemd run any program. The one exception is RealtimeKit,
    which PipeWire uses to get priority for audio.

    Returns the filtered sockets, or None if that didn't work."""
    global _filter
    exe = shutil.which("xdg-dbus-proxy")
    if exe is None:
        C.log("sandbox: xdg-dbus-proxy is not installed")
        return None
    session = os.environ.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path={_runtime()}/bus"
    system = os.environ.get("DBUS_SYSTEM_BUS_ADDRESS") or "unix:path=/run/dbus/system_bus_socket"
    ready = ours = None
    try:
        folder = _bus_folder()
        paths = [os.path.join(folder, n) for n in ("session", "system")]
        ours, theirs = os.pipe()     # it writes a byte when ready, and ends when we do
        try:
            proc = subprocess.Popen(
                [exe, f"--fd={theirs}",
                 session, paths[0], "--filter", f"--own={C.ENGINE_BUS_NAME}",
                 system, paths[1], "--filter", "--talk=org.freedesktop.RealtimeKit1"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, pass_fds=[theirs],
                preexec_fn=C.die_with_parent)
        finally:
            os.close(theirs)
        ready = select.select([ours], [], [], 5)[0] and os.read(ours, 1)
    except OSError as e:
        C.log(f"sandbox: message bus filter: {e.strerror}")
    if not ready:
        C.log("sandbox: the message bus filter did not start")
        if ours is not None:
            os.close(ours)
        return None
    _filter = (proc, ours)           # closing this end would stop it
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={paths[0]}"
    os.environ["DBUS_SYSTEM_BUS_ADDRESS"] = f"unix:path={paths[1]}"
    return paths


def enter_engine():
    """Call first thing, before any thread starts. True if the sandbox is on."""
    if os.environ.get("SLUICE_NO_SANDBOX") == "1":
        C.log("sandbox: off (SLUICE_NO_SANDBOX=1)")
        return False
    app = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    config = os.path.dirname(C.CONFIG_DIR)
    os.makedirs(C.CONFIG_DIR, exist_ok=True)

    # Only sockets that exist now can be allowed
    deadline = time.monotonic() + 10
    while not os.path.exists(pipewire_sockets()[0]):
        if time.monotonic() > deadline:
            sys.exit("PipeWire is not running")      # systemd starts us again
        time.sleep(0.2)

    sockets = pipewire_sockets()
    gap = None
    if landlock_version() < SOCKETS_ABI:
        gap = "this kernel can't limit sockets, Linux 7.1 or newer can"
    else:
        buses = _filter_buses()
        if buses is None:            # better an engine with a gap than no sound
            gap = "the message bus is not filtered"
            buses = [os.path.join(_runtime(), "bus")]
            address = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
            buses += re.findall(r"unix:path=([^,;]+)", address)
        sockets += buses
    ruleset = build(
        read=[app, os.path.join(config, "pipewire"), *_app_entry_dirs()],
        run=SYSTEM,
        write=[C.CONFIG_DIR, "/dev/null"],
        connect=sockets)
    if ruleset is None:
        return False
    ok = enter(ruleset)
    os.close(ruleset)
    C.log("sandbox: could not be turned on" if not ok else
          f"sandbox: on, with a gap: {gap}" if gap else "sandbox: on")
    return ok


def for_meter(program):
    """A ruleset for the level meter: it only talks to PipeWire."""
    config = os.path.dirname(C.CONFIG_DIR)
    return build(read=[os.path.join(config, "pipewire")], run=[*SYSTEM, program],
                 write=["/dev/null"], connect=pipewire_sockets())
