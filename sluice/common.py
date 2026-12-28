"""Things the engine and the window both need: names, paths, dB maths, state."""

import copy
import json
import math
import os
import sys
import tempfile

APP_ID = "io.sluice.Mixer"
ENGINE_BUS_NAME = "io.sluice.Engine"
ENGINE_OBJECT_PATH = "/io/sluice/Engine"
ENGINE_INTERFACE = "io.sluice.Engine1"
# The public API, on the engine's bus name (see api.py and docs/API.md)
API_OBJECT_PATH = "/io/sluice/Api"
API_INTERFACE = "io.sluice.Api1"
ENGINE_UNIT = "sluice-engine.service"

# PipeWire node names Sluice owns. Everything starting with this prefix is
# created and linked by the engine (or the window's meter helper).
NODE_PREFIX = "sluice."
METER_NODE_PREFIX = "sluice.meters"

GAIN_MIN_DB = -60.0
GAIN_MAX_DB = 12.0

CONFIG_DIR = os.environ.get("SLUICE_CONFIG_DIR") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "sluice")
# SLUICE_DRY_RUN=1: the engine plans everything but only logs link and volume
# changes instead of making them (used for testing against a live setup).
DRY_RUN = os.environ.get("SLUICE_DRY_RUN") == "1"
STATE_FILE = os.path.join(CONFIG_DIR, "state.json")

MAX_HW_STRIPS = 5
MAX_HW_BUSES = 5


def log(*args):
    try:
        print(*args, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass  # stderr closed; logging must never take the engine down


def die_with_parent():
    """preexec_fn for helper processes: get SIGTERM if we die, so no orphaned
    PipeWire nodes are left behind even after a crash."""
    import ctypes
    import signal as _signal
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, _signal.SIGTERM)  # PR_SET_PDEATHSIG
    except OSError:
        pass


def db_to_linear(db):
    if db <= GAIN_MIN_DB:
        return 0.0
    return 10.0 ** (db / 20.0)


def linear_to_db(lin):
    if lin <= 0.0:
        return -math.inf
    return 20.0 * math.log10(lin)


def clamp(v, lo, hi):
    if v != v:       # not a number: never let that turn into full volume
        return lo
    return max(lo, min(hi, v))


# ---------------------------------------------------------------- node names

def strip_node(strip_id):
    return f"{NODE_PREFIX}strip.{strip_id}"


def bus_node(bus_id):
    return f"{NODE_PREFIX}bus.{bus_id}"


def hw_strip_ids(state):
    return [f"hw{i}" for i in range(1, state["hw_strip_count"] + 1)]


def hw_bus_ids(state):
    return [f"A{i}" for i in range(1, state["hw_bus_count"] + 1)]


def virtual_strip_id(sink_name):
    safe = "".join(c if c.isalnum() or c in "_-" else "_" for c in sink_name)
    return f"v-{safe}"


# --------------------------------------------------------------------- state

def default_strip(label):
    return {"label": label, "gain_db": 0.0, "mute": False, "solo": False,
            "routes": []}


def default_state():
    return {
        "version": 1,
        "hw_strip_count": 3,
        "hw_bus_count": 3,
        "strips": {},
        "buses": {},
        # Loopback outputs from the setup that existed before Sluice took over
        # (e.g. "Virtual A2 to MG-XU"). Sluice keeps them unlinked so audio is
        # not sent twice. Filled in once, when Sluice first imports the wiring.
        "legacy_unlink": [],
        "imported": False,
    }


def normalise_state(st):
    """Fill in anything missing so older or hand-edited files still load."""
    base = default_state()
    for k, v in base.items():
        st.setdefault(k, copy.deepcopy(v))
    st["hw_strip_count"] = int(clamp(int(st["hw_strip_count"]), 1, MAX_HW_STRIPS))
    st["hw_bus_count"] = int(clamp(int(st["hw_bus_count"]), 1, MAX_HW_BUSES))
    for i, sid in enumerate(hw_strip_ids(st), 1):
        s = st["strips"].setdefault(sid, default_strip(f"Input {i}"))
        s.setdefault("source", None)
    for sid, s in st["strips"].items():
        d = default_strip(sid)
        for k, v in d.items():
            s.setdefault(k, v)
        s["gain_db"] = float(clamp(float(s["gain_db"]), GAIN_MIN_DB, GAIN_MAX_DB))
        s["routes"] = sorted({str(r) for r in s.get("routes", [])})
    for bid in hw_bus_ids(st):
        st["buses"].setdefault(bid, {"device": None})
    for bid, b in st["buses"].items():
        b.setdefault("device", None)
        b.setdefault("gain_db", 0.0)
        b.setdefault("mute", False)
        b["gain_db"] = float(clamp(float(b["gain_db"]), GAIN_MIN_DB, GAIN_MAX_DB))
    return st


def load_state():
    try:
        with open(STATE_FILE) as f:
            return normalise_state(json.load(f)), True
    except FileNotFoundError:
        return normalise_state(default_state()), False
    except (OSError, ValueError) as e:
        log(f"state file unreadable ({e}); keeping a copy and starting fresh")
        try:
            os.replace(STATE_FILE, STATE_FILE + ".broken")
        except OSError:
            pass
        return normalise_state(default_state()), False


def save_state(st):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=CONFIG_DIR, prefix=".state-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(st, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, STATE_FILE)


def deep_merge(dst, patch):
    """Merge patch into dst in place. Dicts merge, everything else replaces;
    a value of None inside a dict patch is stored as None (not deleted)."""
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            deep_merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst


def effective_mutes(state, strip_ids):
    """Mute after solo: while any strip is soloed, all others are silenced."""
    strips = state["strips"]
    any_solo = any(strips[s]["solo"] for s in strip_ids if s in strips)
    return {s: bool(strips[s]["mute"] or (any_solo and not strips[s]["solo"]))
            for s in strip_ids if s in strips}
