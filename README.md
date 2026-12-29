# Sluice

An audio mixer for **PipeWire** on **KDE Plasma**. Send any app or microphone to
any output, each with its own fader, mute and level meter.

![The Sluice mixer: inputs on the left, outputs on the right](docs/images/mixer.png)

- [Install](#install)
- [General use](#general-use)
- [Quick Access](#quick-access)
- [Desktop widgets](#desktop-widgets)
- [Fix audio problems](#fix-audio-problems)
- [Control Sluice from other programs](#control-sluice-from-other-programs)
- [Security](#security)
- [Files](#files)
- [Uninstall](#uninstall)

## Install

### CachyOS and Arch Linux

Download `sluice-installer.run` from the
[latest release](https://github.com/terrificobjects/sluice-mixer/releases/latest),
then in that folder:

```bash
bash sluice-installer.run
```

It asks where to put Sluice, how many virtual inputs and outputs you want and how
to set up your audio. Before anything changes, it shows you the result:

![The installer's preview of your setup](docs/images/installer-setup.png)

Run it again to update or to change your choices.

**Quick Access and the desktop widgets are in the beta.** Get its installer from
[2.9.9-beta2](https://github.com/terrificobjects/sluice-mixer/releases/tag/v2.9.9-beta2).

### Other ways to install

- **pacman package:** download the `.pkg.tar.zst` from the same page and install it
  with `sudo pacman -U`, or run `makepkg -si` in `packaging/arch`.
- **Other distros:** clone the repo and run `./install.sh`. It needs
  `python-gobject`, `pyside6`, `xdg-dbus-proxy`, `gcc`, `pkg-config` and the PipeWire
  development files.

With these, Sluice offers to set up its virtual devices the first time you open it.
You can also run `sluice-setup`. To change how many there are:
`sluice-setup --inputs 4 --outputs 2`.

## General use

### How it fits together

Sound flows from left to right in the window: **inputs** go to **outputs**.

| Part of the window | What it is |
|---|---|
| **Hardware Inputs** | Your microphones and line inputs |
| **Virtual Inputs** | Virtual A1, A2, A3… Apps play into these |
| **Hardware Out** | Where you choose your real outputs, A1, A2… |
| **Master Section** | The final volume of every output |

Outputs come in two kinds: **A** outputs are ones you hear, such as headphones and
speakers. **B** outputs are virtual microphones that Discord, OBS and other apps can
record.

### Hear your apps

1. Under **Hardware Out**, choose your headphones or speakers for **A1**.
2. On a virtual input, press **A1**. It lights up, and you hear every app that plays
   into that input.
3. Press **A2** as well to hear it on a second output at the same time.

### Give each app its own fader

![The Apps tab, with an output and an input for each app](docs/images/apps.png)

1. Open the **Apps** tab and click **Add app…**.
2. Choose the app's **output**, for example Virtual A2.
3. If the app records sound, choose its **input** too.

Sluice remembers this and applies it every time the app plays. If several windows of
one app play at once, each gets its own row.

### Send your microphone to Discord or OBS

1. On a hardware input, choose your microphone.
2. Press **B1** on that input.
3. In Discord or OBS, choose **Virtual B1** as the microphone.

To share game sound or music as well, press **B1** on that virtual input too.

### Controls on each input

| Control | What it does |
|---|---|
| Name | Click to rename, for example to "Music" |
| **A1**, **B1**… | Send this input to that output, or stop sending it |
| Fader | Volume. Double-click for 0 dB |
| **M** | Mute |
| **S** | Solo: silences every input that isn't soloed |
| **⟳** | Reset this input if it goes silent |

### Good to know

- Closing the window doesn't stop your sound. Sluice stays in the system tray, and
  routing continues even if you quit it.
- Choose how many inputs and outputs to show in the menu at the top right, under
  **Settings…**.

## Quick Access

<img src="docs/images/quick-access.png" width="400" alt="Quick Access, showing the outputs with their devices, faders and level meters">

Right-click the Sluice icon in the system tray. A left click opens the full mixer.

| Tab | What you can change |
|---|---|
| **Outputs** | The device, volume and mute of each hardware and virtual output |
| **Inputs** | Where each input goes, its volume, mute and solo |
| **Apps** | Where each app plays and records. **▾** shows its input and its windows |

Click outside it or press Esc to close it. It follows your system's light or dark mode.

## Desktop widgets

![The four widgets on a Plasma desktop, one of them with its own colors](docs/images/widgets.png)

There is one widget for each part of the mixer: **Hardware Out**, **Master Section**,
**Virtual Inputs** and **Hardware Inputs**.

1. Right-click the desktop and choose **Enter Edit Mode**, then **Add or Manage Widgets…**.
2. Search for **Sluice** and drag a widget to the desktop. You can add the same one twice.
3. Drag its edges to resize it. Faders stand upright in a wide widget and lie flat in a
   tall or small one.

To change how one widget looks, right-click it and choose **Configure…**:

- **Layout:** fit the shape, always side by side, or always stacked.
- **Day or night:** follow the system, or always use one of them.
- **Colors:** background, buttons, text and more, separately for day and night.
- **Background:** its strength, or Plasma's own background.

Other widgets keep their own settings. After you update Sluice, log out and back in to
load the new widgets.

## Fix audio problems

| Problem | Fix |
|---|---|
| One input or output is silent | **⟳** on that input or output |
| One app is silent, and Sluice says it is muted | Click **Unmute**. The mute was made outside Sluice, for example with the speaker icon on the app's taskbar button |
| Several are silent | Menu → **Reset all devices** |
| A USB device is plugged in but shows as unplugged | Menu → **Reset USB…** |
| Routing seems stuck | Menu → **Restart routing engine** |
| A widget says Sluice isn't running | Open Sluice, or run `systemctl --user start sluice-engine` |

**Reset USB** restarts a USB controller that stopped responding. Everything on that
controller disconnects for a few seconds. It needs your admin password, and
**Allow Reset USB** ticked in the installer.

## Control Sluice from other programs

`sluicectl` works in a terminal, a script or a keyboard shortcut:

```bash
sluicectl status
sluicectl mute hw1 toggle
sluicectl volume A1 -6
sluicectl route "Virtual A2" B1 on
```

To build your own tool, use the D-Bus API or the Python client. See the
[API guide](docs/API.md).

## Security

The background engine is sandboxed: it can't open your documents, write outside its own
settings, connect to the internet or ask other programs to do so. See [SECURITY.md](SECURITY.md) for details,
limits and how to report a problem.

## Files

| What | Where |
|---|---|
| Mixer settings | `~/.config/sluice/state.json` |
| Virtual devices | `~/.config/pipewire/pipewire.conf.d/10-sluice-virtual-devices.conf` |
| Desktop widgets | `~/.local/share/plasma/plasmoids/io.sluice.mixer.*` |
| Engine log | `journalctl --user -u sluice-engine` |

## Uninstall

```bash
sluice-uninstall
```

If you installed the pacman package, use this instead:

```bash
sluice-setup --undo
sudo pacman -R sluice-mixer
```

## License

[GPL-3.0-or-later](LICENSE)
