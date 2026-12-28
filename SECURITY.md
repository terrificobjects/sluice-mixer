# Security

## Report a problem

Please report security problems privately: open the
[Security tab](https://github.com/terrificobjects/sluice-mixer/security) and choose
**Report a vulnerability**. Only the latest release gets fixes.

## What Sluice can reach

| Part | Runs as | Limits |
|---|---|---|
| Routing engine, in the background | You | Reads system files and a few of its own folders. Writes only `~/.config/sluice`. Connects only to PipeWire and a filtered message bus. No internet. Limited system calls, 1 GB of memory |
| Level meter | You | Reads system files and talks to PipeWire. Writes nothing. Connects only to PipeWire |
| Mixer window and `sluicectl` | You | Not sandboxed: the window has to open other apps and ask for your admin password. Neither uses the internet |
| Quick Access | You, as part of the mixer window | Loads only its own files. Asks Plasma where the tray is |
| Desktop widgets | You, inside Plasma | Not sandboxed, like every Plasma widget. They only use the public [API](docs/API.md), so they can't add apps, reset devices or start programs |
| Installer | You; admin rights only for the steps it lists | Shows every change before it makes it |
| Reset USB | Admin, after your password | Restarts one USB controller. Refuses if a drive on it is in use |

The file, TCP and connection limits use [Landlock](https://docs.kernel.org/userspace-api/landlock.html),
which needs Linux 5.13 or newer, 6.7 for TCP and 7.1 for connections to other programs.
The filter is `xdg-dbus-proxy`. The engine's log says `sandbox: on` when everything is
active, and names the gap if the kernel is older or the filter is missing. The other engine limits are in its systemd service.

Sluice runs entirely outside the kernel. It has no kernel module or driver.

## Good to know

- **The engine can only reach PipeWire and a filtered message bus.** Through the filter,
  other programs can call the engine, but it can't ask them for anything, except
  RealtimeKit for audio priority. It can't reach systemd, Docker, your SSH and GPG
  agents or the PulseAudio server.
- **What the sandbox can't stop:** the engine needs full access to PipeWire. Someone who
  took it over could still listen to and change your audio.
- **Other programs you run can control Sluice** through its [API](docs/API.md), just as
  they can change your volume. Other users and the network can't.
- **Names from other programs are shown as plain text** in Quick Access and the widgets,
  so an app can't put links or pictures in them.
- **Reset USB only runs a file that nobody but root can change.** If Sluice is in your
  home folder, the installer puts that file in `/usr/local/lib/sluice` when you tick
  *Allow Reset USB*. If you used `install.sh`, add it yourself:

  ```bash
  sudo install -Dm644 sluice/usbreset.py /usr/local/lib/sluice/usbreset.py
  ```

- **To check whether the sandbox causes a problem,** turn it off for one run: stop the
  engine with `systemctl --user stop sluice-engine`, then run
  `SLUICE_NO_SANDBOX=1 sluice-engine`.
