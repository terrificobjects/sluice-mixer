"""Per-app routing rules: which output and which input each installed app uses.

A rule is saved in state["app_rules"][rule_id] and looks like
    {"desktop_id": "org.mozilla.firefox", "name": "Firefox", "icon": "firefox",
     "binaries": ["firefox"], "names": ["firefox"],
     "output": "virtual_input_2" | None, "input": "virtual_out_b1" | None}

output/input None means "system default" (Sluice leaves the app alone).
The engine applies a rule every time the app opens a playback or recording
stream, so the choice survives restarts of the app, of PipeWire and of the
computer. Rules for apps that are no longer installed are dropped.
"""

import os
import re
import shlex

from gi.repository import Gio, GLib

from .sandbox import data_dirs

WRAPPERS = {"env", "sh", "bash", "dash", "zsh", "exec", "nice", "ionice",
            "gamemoderun", "prime-run", "flatpak", "snap", "gtk-launch",
            "kioclient", "kioclient5", "kioclient6", "python", "python3", "java"}


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _desktop(desktop_id):
    if not desktop_id:
        return None
    try:
        return Gio.DesktopAppInfo.new(f"{desktop_id}.desktop")
    except (TypeError, GLib.Error):
        return None


def is_installed(desktop_id):
    # an entry the sandbox can't read is still installed: keep its rule
    return _desktop(desktop_id) is not None or any(
        os.path.lexists(os.path.join(d, "applications", f"{desktop_id}.desktop"))
        for d in data_dirs())


def desktop_id_of(info):
    did = info.get_id() or ""
    return did[:-8] if did.endswith(".desktop") else did


def _exec_binaries(info):
    """Program names an app's streams may report as application.process.binary."""
    out = set()
    cmd = info.get_string("Exec") or ""
    try:
        argv = shlex.split(cmd)
    except ValueError:
        argv = cmd.split()
    argv = [a for a in argv if not a.startswith("%") and "=" not in a.split("/")[-1][:1]]
    i = 0
    while i < len(argv):
        a = argv[i]
        base = os.path.basename(a)
        if base == "env":
            i += 1
            while i < len(argv) and ("=" in argv[i] or argv[i].startswith("-")):
                i += 1
            continue
        if base in WRAPPERS or a.startswith("-") or "=" in a:
            i += 1
            continue
        out.add(base)
        real = os.path.realpath(a if "/" in a else (GLib.find_program_in_path(a) or a))
        if real:
            out.add(os.path.basename(real))
        break
    exe = info.get_executable()
    if exe and os.path.basename(exe) not in WRAPPERS:
        out.add(os.path.basename(exe))
    wm = info.get_startup_wm_class()
    if wm:
        out.add(wm.lower())
    return sorted(b for b in out if b)


def rule_for_desktop(desktop_id):
    """A new rule (no devices chosen yet) for an installed app, or None."""
    info = _desktop(desktop_id)
    if info is None:
        return None
    icon = info.get_icon()
    names = {info.get_name() or ""}
    generic = info.get_generic_name()
    if generic:
        names.add(generic)
    return {
        "desktop_id": desktop_id,
        "name": info.get_name() or desktop_id,
        "icon": icon.to_string() if icon else "",
        "binaries": _exec_binaries(info),
        "names": sorted(n for n in names if n),
        "output": None,
        "input": None,
    }


def installed_apps():
    """Every app shown in the app menu: [{desktop_id, name, icon}], by name."""
    out = {}
    for info in Gio.AppInfo.get_all():
        if not isinstance(info, Gio.DesktopAppInfo) or not info.should_show():
            continue
        did = desktop_id_of(info)
        if not did or did in out:
            continue
        icon = info.get_icon()
        out[did] = {"desktop_id": did, "name": info.get_name() or did,
                    "icon": icon.to_string() if icon else "",
                    "comment": info.get_description() or ""}
    return sorted(out.values(), key=lambda a: a["name"].lower())


def rule_id(desktop_id):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", desktop_id)


def normalise_rule(r):
    clean = {
        "desktop_id": str(r.get("desktop_id") or ""),
        "name": str(r.get("name") or r.get("desktop_id") or "App")[:80],
        "icon": str(r.get("icon") or ""),
        "binaries": sorted({str(b) for b in r.get("binaries") or [] if b}),
        "names": sorted({str(n) for n in r.get("names") or [] if n}),
        "output": None if not r.get("output") else str(r["output"]),
        "input": None if not r.get("input") else str(r["input"]),
    }
    return clean


def matches(rule, props):
    """Does a PipeWire stream (its props) belong to this app?"""
    portal = props.get("pipewire.access.portal.app_id") or ""
    if portal:
        return portal == rule["desktop_id"]
    binary = props.get("application.process.binary") or ""
    if binary and binary in rule["binaries"]:
        return True
    app_name = _norm(props.get("application.name"))
    if not app_name:
        return False
    if app_name in {_norm(n) for n in rule["names"]}:
        return True
    did = rule["desktop_id"]
    return app_name in (_norm(did), _norm(did.rsplit(".", 1)[-1]))


def learn(rule, props):
    """After the user adds an app from 'playing now', remember exactly what its
    streams report, so matching keeps working even for odd launchers."""
    b = props.get("application.process.binary")
    n = props.get("application.name")
    if b and b not in rule["binaries"]:
        rule["binaries"] = sorted(set(rule["binaries"]) | {b})
    if n and n not in rule["names"]:
        rule["names"] = sorted(set(rule["names"]) | {n})
    return rule


def guess_desktop_id(props):
    """The installed app a stream comes from, if we can tell."""
    portal = props.get("pipewire.access.portal.app_id")
    if portal and is_installed(portal):
        return portal
    binary = props.get("application.process.binary") or ""
    app_name = props.get("application.name") or ""
    for cand in (binary, app_name.lower().replace(" ", "-"), app_name.lower()):
        if cand and is_installed(cand):
            return cand
    if not binary and not app_name:
        return None
    nb, nn = _norm(binary), _norm(app_name)
    for a in installed_apps():
        info = _desktop(a["desktop_id"])
        if info is None:
            continue
        if binary and binary in _exec_binaries(info):
            return a["desktop_id"]
        if nn and nn == _norm(a["name"]):
            return a["desktop_id"]
        if nb and nb == _norm(a["desktop_id"].rsplit(".", 1)[-1]):
            return a["desktop_id"]
    return None
