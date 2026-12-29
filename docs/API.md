# Sluice API

Read and control the mixer from your own programs. There are three ways in, and all
use the same D-Bus interface:

- [`sluicectl`](#sluicectl), for terminals, scripts and keyboard shortcuts
- [Python](#python)
- [D-Bus](#d-bus), from any language

The routing engine answers, so the Sluice window doesn't have to be open. Only
programs running as your user can connect; nothing is opened to the network. The desktop
widgets use this API too; see `plasma/widget/ui/Mixer.qml` for a QML example.

**Stability:** this is version 1. New things may be added to it, so ignore fields you
don't know. Anything that would break existing programs goes into a new interface,
`io.sluice.Api2`. Other Sluice interfaces on D-Bus are private and can change.

## sluicectl

```bash
sluicectl status                      # strips, buses and apps
sluicectl status --json               # the same for scripts
sluicectl volume "Virtual A1" -6      # set to -6 dB
sluicectl volume A1 +2                # 2 dB louder
sluicectl volume A1 --by -2           # 2 dB quieter
sluicectl mute hw1 toggle             # on, off or toggle
sluicectl solo "Virtual A2" on
sluicectl route "Virtual A2" B1 on
sluicectl move Firefox "Virtual A2"
sluicectl mute-app Firefox off        # undo a mute made outside Sluice
sluicectl watch                       # a line of JSON after every change
```

Use an id or a name, as shown by `sluicectl status`. If a command fails, it prints the
reason and exits with 1 (2 if the command itself was typed wrong).

## Python

Needs `python-gobject`. Add the folder you installed Sluice in to Python's path:

```python
import os, sys
sys.path.insert(0, os.path.expanduser("~/.local/share/sluice-mixer"))
from sluice.client import Sluice, SluiceError

mixer = Sluice()
for strip in mixer.state()["strips"]:
    print(strip["name"], strip["gain_db"])

mixer.set_strip("virtual_input_1", gain_db=-6.0, mute=False)
mixer.set_bus("A1", mute=True)
mixer.set_route("virtual_input_1", "B1", True)
```

A refused change raises `SluiceError` with the reason. To follow changes:

```python
from gi.repository import GLib

mixer.watch(lambda state: print(state["buses"]))
GLib.MainLoop().run()
```

## D-Bus

| | |
|---|---|
| Bus | session |
| Name | `io.sluice.Engine` |
| Object | `/io/sluice/Api` |
| Interface | `io.sluice.Api1` |

| Method | Arguments | What it does |
|---|---|---|
| `GetState` | → `s` | The [state](#state) as JSON |
| `SetStrip` | `s` strip, `a{sv}` changes | Changes a strip's settings |
| `SetBus` | `s` bus, `a{sv}` changes | Changes a bus's settings |
| `SetRoute` | `s` strip, `s` bus, `b` on | Connects or disconnects a strip and a bus |
| `MoveApp` | `s` app, `s` device | Moves a playing app to another output |
| `MuteApp` | `s` app, `b` mute | Mutes or unmutes a playing app itself, before its strip. Since 2.9.9-beta2 |

The signal `StateChanged` (`s`) carries the new state after every change. The
properties are `ApiVersion` (`u`) and `SluiceVersion` (`s`).

`SetStrip` and `SetBus` make all the changes in a call, or none if one is wrong. The
error `io.sluice.Api.Error` says what was wrong.

```bash
gdbus call --session --dest io.sluice.Engine --object-path /io/sluice/Api \
  --method io.sluice.Api1.SetStrip hw1 "{'gain_db': <-3.0>, 'mute': <false>}"
```

### Settings

| Setting | Type | Strips | Buses |
|---|---|---|---|
| `gain_db` | number, -60 to 12 (-60 is silent) | yes | yes |
| `mute` | true or false | yes | yes |
| `solo` | true or false | yes | |
| `name` | text, up to 40 characters | yes | |
| `routes` | list of bus ids; replaces the current list | yes | |
| `device` | device id, or empty text for none | hardware only | A buses only |

## State

```json
{
  "api": 1,
  "strips": [
    {"id": "virtual_input_1", "name": "Game", "kind": "virtual",
     "device": "virtual_input_1", "gain_db": -4.0, "mute": false,
     "solo": false, "routes": ["A1", "B2"]}
  ],
  "buses": [
    {"id": "A1", "kind": "hardware", "device": "alsa_output.usb-headset",
     "gain_db": 0.0, "mute": false}
  ],
  "apps": [
    {"id": "Music Player|musicplayer", "name": "Music Player",
     "devices": ["virtual_input_2"], "muted": false}
  ],
  "devices": {
    "outputs": [{"id": "alsa_output.usb-headset", "name": "Headphones"}],
    "inputs": [],
    "virtual_inputs": [{"id": "virtual_input_1", "name": "Virtual A1"}],
    "virtual_outputs": [{"id": "virtual_out_b1", "name": "Virtual B1"}]
  }
}
```

- A strip or bus without a device has `"device": null`.
- `apps` lists only the apps playing now. Treat an app's id as opaque text.
  `muted` is the app's own mute, which the desktop can also set.
- Level meters aren't in the API yet.
