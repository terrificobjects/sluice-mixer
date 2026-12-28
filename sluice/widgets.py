"""The desktop widgets: puts together and removes the four Plasma packages.

    python3 -m sluice.widgets install FOLDER    (…/share/plasma/plasmoids)
    python3 -m sluice.widgets remove FOLDER

They share all their code (plasma/widget and plasma/ui) and differ only in
their id and name, which are written here.
"""

import json
import os
import shutil
import sys

from . import __version__

SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "plasma")
PREFIX = "io.sluice.mixer."
WIDGETS = {
    "out": ("Sluice Hardware Out", "Choose your speakers and headphones, and their volume"),
    "master": ("Sluice Master Section", "Volume and mute for every output"),
    "virtual": ("Sluice Virtual Inputs", "Volume, mute and routing for your apps"),
    "hardware": ("Sluice Hardware Inputs", "Volume, mute and routing for your microphones"),
}


def user_folder():
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(data, "plasma", "plasmoids")


def metadata(section):
    name, text = WIDGETS[section]
    return {
        "KPackageStructure": "Plasma/Applet",
        "KPlugin": {
            "Id": PREFIX + section, "Name": name, "Description": text,
            "Icon": "io.sluice.Mixer", "Category": "Multimedia", "Version": __version__,
            "License": "GPL-3.0-or-later", "Authors": [{"Name": "terrificobjects"}],
            "Website": "https://github.com/terrificobjects/sluice-mixer",
        },
        "X-Plasma-API-Minimum-Version": "6.0",
    }


def install(folder):
    os.makedirs(folder, exist_ok=True)
    for section in WIDGETS:
        dest = os.path.join(folder, PREFIX + section)
        new = os.path.join(folder, f".new-{PREFIX}{section}")
        shutil.rmtree(new, ignore_errors=True)
        shutil.copytree(os.path.join(SOURCE, "widget"), os.path.join(new, "contents"))
        shutil.copytree(os.path.join(SOURCE, "ui"), os.path.join(new, "contents", "ui", "sluice"),
                        ignore=shutil.ignore_patterns("Flyout*.qml"))
        with open(os.path.join(new, "metadata.json"), "w") as f:
            json.dump(metadata(section), f, indent=4)
            f.write("\n")
        if os.path.islink(dest):
            os.remove(dest)
        elif os.path.isdir(dest):
            shutil.rmtree(dest)
        os.replace(new, dest)


def installed(folder):
    return any(os.path.isdir(os.path.join(folder, PREFIX + s)) for s in WIDGETS)


def remove(folder):
    for section in WIDGETS:
        shutil.rmtree(os.path.join(folder, PREFIX + section), ignore_errors=True)


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("install", "remove"):
        sys.exit(__doc__)
    {"install": install, "remove": remove}[sys.argv[1]](sys.argv[2])


if __name__ == "__main__":
    main()
