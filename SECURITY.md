# Security

## Report a problem

Please report security problems privately: open the
[Security tab](https://github.com/terrificobjects/sluice-mixer/security) and choose
**Report a vulnerability**. Only the latest release gets fixes.

## What Sluice can reach

| Part | Runs as | Limits |
|---|---|---|
| Routing engine, in the background | You | Reads system files and a few of its own folders. Writes only `~/.config/sluice`. No direct internet access. Limited system calls, 1 GB of memory |
| Level meter | You | Reads system files and talks to PipeWire. Writes nothing. No TCP connections |
| Mixer window and `sluicectl` | You | Not sandboxed: the window has to open other apps and ask for your admin password. Neither uses the internet |
| Installer | You; admin rights only for the steps it lists | Shows every change before it makes it |
| Reset USB | Admin, after your password | Restarts one USB controller. Refuses if a drive on it is in use |

The file and TCP limits use [Landlock](https://docs.kernel.org/userspace-api/landlock.html),
which needs Linux 5.13 or newer (6.7 for TCP). The engine's log says `sandbox: on` when
they are active. The other engine limits are in its systemd service.

Sluice runs entirely outside the kernel. It has no kernel module or driver.

## Good to know

- **The engine's sandbox is a second line of defence, not a wall.** The engine has to
  use your desktop's message bus (D-Bus) and PipeWire. Someone who fully took it over
  could still use the bus to ask another program, such as systemd, to act for them.
- **Other programs you run can control Sluice** through its [API](docs/API.md), just as
  they can change your volume. Other users and the network can't.
- **Reset USB only runs a file that nobody but root can change.** If Sluice is in your
  home folder, the installer puts that file in `/usr/local/lib/sluice` when you tick
  *Allow Reset USB*. If you used `install.sh`, add it yourself:

  ```bash
  sudo install -Dm644 sluice/usbreset.py /usr/local/lib/sluice/usbreset.py
  ```

- **To check whether the sandbox causes a problem,** turn it off for one run: stop the
  engine with `systemctl --user stop sluice-engine`, then run
  `SLUICE_NO_SANDBOX=1 sluice-engine`.
