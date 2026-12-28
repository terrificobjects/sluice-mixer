"""Restart a USB controller that has stopped responding.

When a USB controller dies ("HC died" in the kernel log), everything plugged
into it vanishes, audio interfaces included, until the controller's driver is
restarted. Finding the controller needs no special rights; restarting it does,
so the window runs this same file through pkexec:

    pkexec /usr/bin/python3 -I /usr/local/lib/sluice/usbreset.py --reset 0000:16:00.0

This file is run as root: it must stay self-contained (standard library only,
no imports from the rest of Sluice), and only a copy that nobody but root can
change is ever used (root_helper). A Sluice installed in a home folder gets
such a copy from the installer, if the user wants Reset USB.
"""

import os
import re
import subprocess
import sys
import time

SYS = "/sys"
HELPER = "/usr/local/lib/sluice/usbreset.py"
ADDR = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]")
XHCI_CLASS = "0x0c0330"
STEP_TIMEOUT = 20.0

EXIT_FAILED = 1
EXIT_STUCK = 3
EXIT_REFUSED = 4


def only_root_can_change(path):
    path = os.path.abspath(path)
    if os.path.realpath(path) != path:
        return False
    while True:
        try:
            st = os.lstat(path)
        except OSError:
            return False
        if st.st_uid != 0 or st.st_mode & 0o022:
            return False
        if path == "/":
            return True
        path = os.path.dirname(path)


def root_helper():
    """The copy of this file that is safe to run as root, or None."""
    return next((p for p in (os.path.realpath(__file__), HELPER)
                 if only_root_can_change(p)), None)


def read(*parts):
    try:
        with open(os.path.join(*parts)) as f:
            return f.read().strip()
    except OSError:
        return ""


def pci_dir(addr, root=SYS):
    return os.path.join(root, "bus/pci/devices", addr)


def driver_of(addr, root=SYS):
    link = os.path.join(pci_dir(addr, root), "driver")
    return os.path.basename(os.path.realpath(link)) if os.path.exists(link) else None


def controller_devices(addr, root=SYS):
    """USB devices behind a controller, hubs left out."""
    base = os.path.realpath(pci_dir(addr, root)) + os.sep
    usb = os.path.join(root, "bus/usb/devices")
    out = []
    for n in sorted(os.listdir(usb) if os.path.isdir(usb) else []):
        d = os.path.realpath(os.path.join(usb, n))
        if "-" not in n or ":" in n or not d.startswith(base):
            continue
        if read(d, "bDeviceClass") == "09":
            continue
        maker, product = read(d, "manufacturer"), read(d, "product")
        name = product if maker and product.lower().startswith(maker.lower()) \
            else f"{maker} {product}".strip()
        ifaces = [os.path.join(d, i) for i in os.listdir(d) if i.startswith(n + ":")]
        out.append({
            "name": name or f"USB device {read(d, 'idVendor')}:{read(d, 'idProduct')}",
            # boot-protocol HID: 1 = keyboard, 2 = mouse
            "input": any(read(i, "bInterfaceClass") == "03"
                         and read(i, "bInterfaceProtocol") in ("01", "02") for i in ifaces),
            "audio": any(read(i, "bInterfaceClass") == "01" for i in ifaces),
        })
    return out


def dead_from_log(text):
    """Addresses whose last word in the kernel log is that they died."""
    dead = set()
    for line in text.splitlines():
        m = ADDR.search(line)
        if not m:
            continue
        if "HC died" in line:
            dead.add(m[0])
        elif line.rstrip().endswith("xHCI Host Controller"):   # driver (re)started
            dead.discard(m[0])
    return dead


def kernel_log():
    try:
        return subprocess.run(
            ["journalctl", "-k", "-b", "-o", "cat", "--no-pager",
             "-g", "HC died|xHCI Host Controller"],
            capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def controllers(root=SYS, log=None):
    """Every USB 3 controller: address, devices, and whether it is dead."""
    dead = dead_from_log(kernel_log() if log is None else log)
    base = os.path.join(root, "bus/pci/devices")
    out = []
    for addr in sorted(os.listdir(base) if os.path.isdir(base) else []):
        if ADDR.fullmatch(addr) and read(base, addr, "class") == XHCI_CLASS:
            out.append({"addr": addr, "devices": controller_devices(addr, root),
                        "dead": addr in dead or driver_of(addr, root) is None})
    return out


def disks_in_use(addr, root=SYS, proc="/proc"):
    """Mounted (or swap) drives behind a controller; resetting would cut them off."""
    base = os.path.realpath(pci_dir(addr, root)) + os.sep
    mounted = {line.split()[2] for line in read(proc, "self/mountinfo").splitlines()}
    swaps = {os.path.basename(line.split()[0]) for line in read(proc, "swaps").splitlines()[1:]}
    block = os.path.join(root, "class/block")
    out = []
    for n in sorted(os.listdir(block) if os.path.isdir(block) else []):
        d = os.path.realpath(os.path.join(block, n))
        if not d.startswith(base):
            continue
        holders = os.path.join(d, "holders")   # encrypted, LVM, RAID...
        if (read(d, "dev") in mounted or n in swaps
                or (os.path.isdir(holders) and os.listdir(holders))):
            out.append(n)
    return out


# -------------------------------------------------------------------- as root

class Stuck(Exception):
    pass


def write_step(path, value, timeout=STEP_TIMEOUT):
    """Write to a sysfs file from a child process: a hung driver can block the
    write forever, and that must not hang us. Returns True if it worked."""
    pid = os.fork()
    if pid == 0:
        code = 1
        try:
            null = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2):
                os.dup2(null, fd)
            fd = os.open(path, os.O_WRONLY)
            os.write(fd, value.encode())
            code = 0
        except OSError:
            pass
        finally:
            os._exit(code)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            return status == 0
        time.sleep(0.05)
    raise Stuck(path)


def reset(addr, root=SYS, proc="/proc", timeout=STEP_TIMEOUT, settle=10.0):
    """Returns (exit code, message)."""
    if not ADDR.fullmatch(addr) or read(pci_dir(addr, root), "class") != XHCI_CLASS:
        return EXIT_REFUSED, "That is not a USB controller."
    busy = disks_in_use(addr, root, proc)
    if busy:
        return EXIT_REFUSED, ("A USB drive on this controller is in use ("
                              + ", ".join(busy) + "). Eject it first.")
    pci = os.path.join(root, "bus/pci")
    drv = driver_of(addr, root)
    try:
        if drv and not write_step(os.path.join(pci, "drivers", drv, "unbind"), addr, timeout):
            return EXIT_FAILED, "The controller could not be stopped."
        time.sleep(0.5)
        hw_reset = os.path.join(pci_dir(addr, root), "reset")
        if os.path.exists(hw_reset):
            write_step(hw_reset, "1", timeout)   # a bonus: not every board allows it
            time.sleep(0.5)
        started = bool(drv) and write_step(os.path.join(pci, "drivers", drv, "bind"),
                                           addr, timeout)
        if not started:
            write_step(os.path.join(pci, "drivers_probe"), addr, timeout)
        if driver_of(addr, root) is None:
            return EXIT_FAILED, "The controller did not start again. Restart the computer."
    except Stuck:
        return EXIT_STUCK, "The controller is stuck. Restart the computer to get it back."
    # devices come back one by one; wait until nothing new has shown up for 2 s
    end, count, since = time.monotonic() + settle, -1, time.monotonic()
    while time.monotonic() < end:
        n = len(controller_devices(addr, root))
        if n != count:
            count, since = n, time.monotonic()
        elif n and time.monotonic() - since >= 2.0:
            break
        time.sleep(0.25)
    return 0, "The controller was restarted."


def main(argv):
    if len(argv) == 2 and argv[0] == "--reset":
        code, message = reset(argv[1])
        print(message)
        return code
    for c in controllers():
        names = ", ".join(d["name"] for d in c["devices"]) or "nothing connected"
        print(f"{c['addr']}  {'STOPPED RESPONDING' if c['dead'] else 'ok'}  {names}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
