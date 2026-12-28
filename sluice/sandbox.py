"""Keep Sluice's background parts away from everything they don't need.

Uses Landlock, a Linux kernel feature that lets a program give up access for
good, for itself and everything it starts, without admin rights. The engine
can then read the system and a few of its own folders, write only its own
settings, and not use TCP. Your documents, SSH keys and browser data are
out of direct reach. It can still use the session bus, so this limits damage
but can't fully contain a hijacked engine. The system call limits are in sluice-engine.service.

On a kernel without Landlock this does nothing except say so.
SLUICE_NO_SANDBOX=1 turns it off, to find out if it is the cause of a problem.
"""

import ctypes
import os
import stat

from . import common as C

CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446   # same on every CPU type
PR_SET_NO_NEW_PRIVS = 38

EXECUTE, WRITE, READ, READ_DIR = 1, 2, 4, 8
TRUNCATE = 1 << 14
FILE_RIGHTS = EXECUTE | WRITE | READ | TRUNCATE
ALL_BY_ABI = {1: (1 << 13) - 1, 2: (1 << 14) - 1, 3: (1 << 15) - 1}
TCP_BIND_CONNECT = 3
SCOPE_ABSTRACT_SOCKETS_SIGNALS = 3

SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt", "/nix/store",
          "/gnu/store", "/proc", "/sys", "/dev")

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


def build(read=(), write=(), run=()):
    """A ruleset fd that allows only this, or None if there is no Landlock."""
    if os.environ.get("SLUICE_NO_SANDBOX") == "1":
        C.log("sandbox: off (SLUICE_NO_SANDBOX=1)")
        return None
    try:
        abi = _syscall(CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
        handled = ALL_BY_ABI[min(abi, 3)]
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
                          (write, handled & ~EXECUTE)):
        for path in paths:
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue   # not on this computer
            try:
                allowed = rights if stat.S_ISDIR(os.fstat(fd).st_mode) else rights & FILE_RIGHTS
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


def enter_engine():
    """Call first thing, before any thread starts. True if the sandbox is on."""
    app = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    config = os.path.dirname(C.CONFIG_DIR)
    os.makedirs(C.CONFIG_DIR, exist_ok=True)
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    ruleset = build(
        read=[app, runtime, os.path.join(config, "pipewire"), os.path.join(config, "pulse"),
              *_app_entry_dirs()],
        run=SYSTEM,
        write=[C.CONFIG_DIR, "/dev/null"])
    if ruleset is None:
        return False
    ok = enter(ruleset)
    os.close(ruleset)
    C.log("sandbox: on" if ok else "sandbox: could not be turned on")
    return ok


def for_meter(program):
    """A ruleset for the level meter: it only talks to PipeWire."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    config = os.path.dirname(C.CONFIG_DIR)
    return build(read=[runtime, os.path.join(config, "pipewire")],
                 run=[*SYSTEM, program], write=["/dev/null"])
