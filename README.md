# Sluice

A strip-and-bus audio mixer for **PipeWire** on **KDE Plasma**, in the style of
Voicemeeter. Send any app or mic to any output, with faders, mute/solo and live
meters.

```
 app ──▶ Virtual A1/A2/A3 ──▶ [strip] ──A1──▶ [bus A1] ──▶ headphones
                                     ──A2──▶ [bus A2] ──▶ speakers
 mic ──▶ [hardware strip] ──────────B1──▶ [bus B1] ──▶ Virtual B1 ──▶ Discord / OBS
```

## Install

**CachyOS and Arch Linux:** download `sluice-installer.run` from the
[latest release](https://github.com/terrificobjects/sluice-mixer/releases/latest),
then in that folder:

```bash
bash sluice-installer.run
```

It asks where to put Sluice, how many virtual inputs and outputs you want and how
to set up your audio, then shows your setup before it changes anything. Run it
again to update or to change your choices.

**As a pacman package:** use the `.pkg.tar.zst` from the same page with
`sudo pacman -U`, or build it yourself:

```bash
git clone https://github.com/terrificobjects/sluice-mixer.git
cd sluice-mixer/packaging/arch
makepkg -si
```

**Other distros:** clone the repo and run `./install.sh`. It installs for your
user only and needs `python-gobject`, `pyside6`, `gcc`, `pkg-config` and the
PipeWire development files.

### First run without the installer

Open **Sluice** from the app menu. It asks before each step, and none of them
need admin rights:

| Step | What it does |
|---|---|
| Virtual devices | Adds outputs Virtual A1–A3 and mics Virtual B1–B3 (about 2 seconds of silence) |
| Routing engine | Runs in the background, now and at every login |
| Tray icon | Starts at login |
| Default output | Sends app sound to Virtual A1 |

In a terminal, use `sluice-setup` instead (`--yes`, `--status` or `--undo`). To
change the number of virtual devices: `sluice-setup --inputs 4 --outputs 2`.

## Use

**Mixer tab**

- Pick your real outputs (A buses) under *Hardware Out*.
- Press a strip's A buttons to hear it on those outputs.
- Press its B buttons to send it to a virtual mic, then choose that mic in
  Discord, OBS and so on.

**Apps tab**

- Click **Add app…** and choose the app's output and input. Sluice remembers them.
- If several windows of an app play at once, each gets its own row and device.

**Settings** (☰ → *Settings…*): how many strips and buses to show, and how long a
stopped window keeps its row.

Closing or quitting the window doesn't stop your sound: the routing engine keeps
running.

## Fix audio problems

| Problem | Fix |
|---|---|
| One strip or bus is silent | **⟳** on that strip or bus |
| Several are silent | ☰ → **Reset all devices** |
| A USB device is plugged in but shows as unplugged | ☰ → **Reset USB…** |
| Routing seems stuck | ☰ → **Restart routing engine** |

**Reset USB** restarts a USB controller that stopped responding. Everything on
that controller disconnects for a few seconds. It needs `polkit` and your admin
password.

## Files

| What | Where |
|---|---|
| Mixer settings | `~/.config/sluice/state.json` |
| Virtual devices | `~/.config/pipewire/pipewire.conf.d/10-sluice-virtual-devices.conf` |
| Engine log | `journalctl --user -u sluice-engine` |

## Uninstall

```bash
sluice-uninstall
```

If you installed the pacman package, use this instead:

```bash
sluice-setup --undo            # removes the devices, engine and tray icon
sudo pacman -R sluice-mixer
```

## License

[GPL-3.0-or-later](LICENSE)
