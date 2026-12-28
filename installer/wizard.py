"""The Sluice installer window. Only needs PySide6; see backend.py for the work."""

import os
import subprocess
import sys

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QRadioButton, QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout,
                               QWidget)

import backend as B

CREDITS = [
    ("PipeWire", "Carries and mixes all the audio", "MIT", "https://pipewire.org"),
    ("WirePlumber", "Manages audio devices", "MIT",
     "https://pipewire.pages.freedesktop.org/wireplumber/"),
    ("Qt and PySide6", "The windows you see", "LGPL-3.0", "https://www.qt.io"),
    ("PyGObject", "Connects Sluice to GLib", "LGPL-2.1+", "https://pygobject.gnome.org"),
    ("GLib", "Links the window and the routing engine", "LGPL-2.1+",
     "https://gitlab.gnome.org/GNOME/glib"),
    ("PulseAudio tools", "Moves apps between devices", "LGPL-2.1+",
     "https://www.freedesktop.org/wiki/Software/PulseAudio/"),
    ("Python", "Runs Sluice", "PSF-2.0", "https://www.python.org"),
    ("systemd", "Starts the routing engine at login", "LGPL-2.1+", "https://systemd.io"),
    ("xdg-dbus-proxy", "Filters what the engine can ask other programs", "LGPL-2.1+",
     "https://github.com/flatpak/xdg-dbus-proxy"),
    ("polkit", "Asks for your admin password", "LGPL-2.0+",
     "https://github.com/polkit-org/polkit"),
]
OPTIONAL_CREDITS = {
    "qpwgraph": ("qpwgraph", "Shows every audio connection", "GPL-2.0+",
                 "https://gitlab.freedesktop.org/rncbc/qpwgraph"),
    "pavucontrol": ("pavucontrol", "Classic volume control", "GPL-2.0+",
                    "https://freedesktop.org/software/pulseaudio/pavucontrol/"),
}


def label(text, bold=False, faint=False, size=0):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)     # folder and device names are not ours
    w.setWordWrap(True)
    f = w.font()
    f.setBold(bold)
    if size:
        f.setPointSizeF(f.pointSizeF() * size)
    w.setFont(f)
    if faint:
        w.setForegroundRole(QPalette.PlaceholderText)
    return w


class Page(QWidget):
    title = ""
    step = ""

    def __init__(self, wiz):
        super().__init__()
        self.wiz, self.plan = wiz, wiz.plan
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(24, 20, 24, 12)
        self.box.setSpacing(12)
        self.box.addWidget(label(self.title, bold=True, size=1.45))

    def add(self, *widgets):
        for w in widgets:
            self.box.addWidget(w)

    def enter(self):
        pass

    def save(self):
        """Store the choices. False keeps the page open."""
        return True


class Welcome(Page):
    title = "Install Sluice"
    step = "Welcome"

    def __init__(self, wiz):
        super().__init__(wiz)
        f = self.plan.found
        self.add(label("Sluice is an audio mixer. It sends any app or microphone to any "
                       "output, with a fader and mute for each."))
        if f.app_dir or f.state:
            self.add(label(f"Sluice is already on this computer. This updates it to "
                           f"{B.__version__} and keeps your mixer settings.", bold=True))
        self.add(label("You choose where it goes, how many virtual devices you get and how "
                       "your audio is set up. Nothing is changed until you press Install."))
        self.box.addStretch()


class Folder(Page):
    title = "Where should Sluice go?"
    step = "Folder"

    def __init__(self, wiz):
        super().__init__(wiz)
        self.me = QRadioButton("Just for me")
        self.all = QRadioButton("In the system folder")
        self.other = QRadioButton("Another folder")
        self.path = QLineEdit()
        self.path.setAccessibleName("Folder")
        browse = QPushButton("Browse…")
        row = QHBoxLayout()
        row.setContentsMargins(24, 0, 0, 0)
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        self.note = label("", faint=True)
        self.add(self.me, label("      " + B.DEFAULT_DIR, faint=True),
                 self.all, label("      " + B.SYSTEM_DIR + " (needs your admin password)",
                                 faint=True),
                 self.other)
        self.box.addLayout(row)
        self.add(self.note)
        self.box.addStretch()
        folder = self.plan.folder
        {B.DEFAULT_DIR: self.me, B.SYSTEM_DIR: self.all}.get(folder, self.other).setChecked(True)
        self.path.setText(folder)
        browse.clicked.connect(self.browse)
        self.path.textEdited.connect(lambda: self.other.setChecked(True))
        self.path.textChanged.connect(self.check)
        self.me.toggled.connect(lambda on: on and self.path.setText(B.DEFAULT_DIR))
        self.all.toggled.connect(lambda on: on and self.path.setText(B.SYSTEM_DIR))
        self.check()

    def browse(self):
        start = B.nearest_parent(os.path.expanduser(self.path.text()) or B.HOME) \
            if os.path.isabs(os.path.expanduser(self.path.text())) else B.HOME
        d = QFileDialog.getExistingDirectory(self, "Choose a folder", start)
        if d:
            self.other.setChecked(True)
            self.path.setText(d)

    def check(self):
        path, problem = B.check_folder(self.path.text())
        self.note.setText(problem or f"Sluice will be in {path}")
        return path, problem

    def enter(self):
        self.check()

    def save(self):
        path, problem = self.check()
        if problem:
            QMessageBox.warning(self, "Choose another folder", problem)
            return False
        self.plan.folder = path
        return True


class Devices(Page):
    title = "How many virtual devices?"
    step = "Devices"

    def __init__(self, wiz):
        super().__init__(wiz)
        self.ins, self.outs = QSpinBox(), QSpinBox()
        for w, n in ((self.ins, self.plan.inputs), (self.outs, self.plan.outputs)):
            w.setRange(1, B.S.MAX_VIRTUAL)
            w.setValue(n)
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(4)
        for r, (name, text, spin) in enumerate((
                ("Virtual &inputs", "Apps play into these. One each for games, music and chat "
                 "lets you set their volume separately.", self.ins),
                ("Virtual &outputs", "These show up as microphones. Discord, OBS and others "
                 "record from them.", self.outs))):
            head = label(name, bold=True)
            head.setBuddy(spin)
            grid.addWidget(spin, r * 2, 0)
            grid.addWidget(head, r * 2, 1)
            grid.addWidget(label(text, faint=True), r * 2 + 1, 1)
        self.box.addLayout(grid)
        self.names = label("")
        self.add(self.names)
        self.add(label("Three of each suits most people. You can run this installer again to "
                       "change it.", faint=True))
        self.box.addStretch()
        for w in (self.ins, self.outs):
            w.valueChanged.connect(self.show_names)
        self.show_names()

    def show_names(self):
        def span(letter, n):
            return f"Virtual {letter}1" + (f" to {letter}{n}" if n > 1 else "")
        text = f"You get {span('A', self.ins.value())} and {span('B', self.outs.value())}."
        now = self.plan.found.counts
        if now and (self.ins.value() < now[0] or self.outs.value() < now[1]):
            text += " Apps using a device you remove will switch to another one."
        self.names.setText(text)

    def save(self):
        self.plan.inputs, self.plan.outputs = self.ins.value(), self.outs.value()
        return True


class Audio(Page):
    title = "Audio setup"
    step = "Audio"

    def __init__(self, wiz):
        super().__init__(wiz)
        f, p = self.plan.found, self.plan
        if f.pipewire:
            text = "Sluice runs on PipeWire, which this computer already uses."
        elif f.pulseaudio:
            text = ("Sluice runs on PipeWire. This computer uses PulseAudio, so the installer "
                    "replaces it. Your apps keep working.")
        else:
            text = "Sluice runs on PipeWire. The installer sets it up."
        self.add(label(text))
        self.add(label("Which apps should Sluice handle?", bold=True))
        pulse = QCheckBox("Normal apps (PulseAudio and PipeWire)")
        pulse.setChecked(True)
        pulse.setEnabled(False)
        self.alsa = QCheckBox("Older apps that use ALSA")
        self.alsa.setChecked(p.alsa)
        self.jack = QCheckBox("Music software that uses JACK")
        self.jack.setChecked(p.jack or f.jack == "pipewire-jack")
        self.add(pulse, self.alsa, self.jack)
        if "pipewire-alsa" in f.packages:
            self.alsa.setChecked(True)
            self.alsa.setEnabled(False)
        if f.jack == "pipewire-jack":
            self.jack.setEnabled(False)
        elif f.jack:
            self.add(label(f"      This replaces {f.jack} with pipewire-jack.", faint=True))

        self.a1 = self.a2 = self.mic = None
        if p.fresh and (f.outputs or f.inputs):
            self.add(label("Your devices", bold=True))
            form = QFormLayout()
            self.a1 = self.combo(f.outputs, p.headphones)
            self.a2 = self.combo(f.outputs, p.speakers)
            self.mic = self.combo(f.inputs, p.microphone)
            form.addRow("Main output (A1)", self.a1)
            form.addRow("Second output (A2)", self.a2)
            form.addRow("Microphone", self.mic)
            self.box.addLayout(form)

        self.add(label("Extras", bold=True))
        self.tray = QCheckBox("Show the Sluice tray icon at login")
        self.tray.setChecked(p.tray)
        self.default = QCheckBox("Send app sound to Virtual A1 by default")
        self.default.setChecked(p.make_default)
        self.add(self.tray, self.default)
        self.widgets = QCheckBox("Add the desktop widgets to Plasma")
        self.widgets.setChecked(p.widgets)
        self.add(self.widgets)
        self.usb = QCheckBox("Allow Reset USB, for USB audio that stops responding "
                             "(needs your admin password)")
        self.usb.setChecked(p.usb_reset)
        self.add(self.usb)
        self.tools = {}
        for pkg, text in (("qpwgraph", "Install qpwgraph, a map of every audio connection"),
                          ("pavucontrol", "Install pavucontrol, a classic volume control")):
            if pkg not in f.packages:
                self.tools[pkg] = QCheckBox(text)
                self.add(self.tools[pkg])
        self.box.addStretch()

    @staticmethod
    def combo(devices, current):
        c = QComboBox()
        c.addItem("None", "")
        for name, desc in devices:
            c.addItem(desc, name)
        c.setCurrentIndex(max(c.findData(current), 0))
        c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        c.setMinimumContentsLength(28)
        return c

    def save(self):
        p = self.plan
        p.alsa = self.alsa.isChecked()
        p.jack = self.jack.isChecked()
        p.tray, p.make_default = self.tray.isChecked(), self.default.isChecked()
        p.widgets = self.widgets.isChecked()
        p.usb_reset = self.usb.isChecked()
        for pkg, box in self.tools.items():
            setattr(p, pkg, box.isChecked())
        if self.a1:
            p.headphones, p.speakers = self.a1.currentData(), self.a2.currentData()
            p.microphone = self.mic.currentData()
            if p.speakers and p.speakers == p.headphones:
                QMessageBox.warning(self, "Same device twice",
                                    "Choose a different second output, or None.")
                return False
        return True


class SetupMap(QWidget):
    """Sources on the left, buses on the right, a line for each route."""
    ROW, GAP, TOP = 40, 8, 26

    def __init__(self):
        super().__init__()
        self.sources, self.buses = [], []

    def set(self, sources, buses):
        self.sources, self.buses = sources, buses
        rows = max(len(sources), len(buses), 1)
        self.setMinimumHeight(self.TOP + rows * (self.ROW + self.GAP))
        self.setAccessibleName("Your setup")
        self.setAccessibleDescription("; ".join(
            f"{name} goes to {', '.join(routes) or 'nothing yet'}"
            for _id, name, _d, routes in sources))
        self.update()

    def rect_for(self, col, row):
        w = min(self.width() * 0.4, 300)
        x = 0 if col == 0 else self.width() - w
        return QRectF(x + 1, self.TOP + row * (self.ROW + self.GAP), w - 2, self.ROW)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        dark = pal.color(QPalette.Window).lightness() < 128
        color = {"A": QColor("#7fd69a" if dark else "#1f8a4c"),
                 "B": QColor("#7fb0f0" if dark else "#2f68b8")}
        bold = p.font()
        bold.setBold(True)
        p.setFont(bold)
        p.setPen(pal.color(QPalette.WindowText))
        for col, text in ((0, "Sound comes in"), (1, "Sound goes out")):
            r = self.rect_for(col, 0)
            p.drawText(QRectF(r.x(), 0, r.width(), self.TOP - 6), Qt.AlignVCenter, text)
        index = {b[0]: i for i, b in enumerate(self.buses)}
        for i, (_id, _n, _d, routes) in enumerate(self.sources):
            a = self.rect_for(0, i)
            for bus in routes:
                b = self.rect_for(1, index[bus])
                start, end = QPointF(a.right(), a.center().y()), QPointF(b.left(), b.center().y())
                mid = (start.x() + end.x()) / 2
                path = QPainterPath(start)
                path.cubicTo(QPointF(mid, start.y()), QPointF(mid, end.y()), end)
                p.setPen(QPen(color[bus[0]], 2))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
        plain = p.font()
        plain.setBold(False)
        small = p.font()
        small.setBold(False)
        small.setPointSizeF(small.pointSizeF() * 0.85)
        rows = [(0, i, s[1], s[2], None) for i, s in enumerate(self.sources)]
        rows += [(1, i, f"{b[0]}  {b[1]}" if not b[1].endswith(b[0]) else b[1], b[2],
                  color[b[0][0]]) for i, b in enumerate(self.buses)]
        for col, i, name, detail, edge in rows:
            r = self.rect_for(col, i)
            p.setPen(QPen(edge or pal.color(QPalette.Mid), 1.4))
            p.setBrush(pal.color(QPalette.Base))
            p.drawRoundedRect(r, 5, 5)
            inner = r.adjusted(9, 3, -9, -3)
            p.setPen(pal.color(QPalette.Text))
            p.setFont(plain)
            p.drawText(inner, Qt.AlignTop | Qt.AlignLeft,
                       p.fontMetrics().elidedText(name, Qt.ElideRight, int(inner.width())))
            p.setFont(small)
            c = pal.color(QPalette.Text)
            c.setAlpha(170)
            p.setPen(c)
            p.drawText(inner, Qt.AlignBottom | Qt.AlignLeft,
                       p.fontMetrics().elidedText(detail, Qt.ElideRight, int(inner.width())))


class Review(Page):
    title = "Your setup"
    step = "Your setup"

    def __init__(self, wiz):
        super().__init__(wiz)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 8, 0)
        self.map = SetupMap()
        lay.addWidget(self.map)
        self.hint = label("", faint=True)
        lay.addWidget(self.hint)
        self.form = QFormLayout()
        self.form.setVerticalSpacing(6)
        lay.addLayout(self.form)
        lay.addStretch()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(inner)
        self.box.addWidget(area, 1)
        self.add(label("Your sound stops for a few seconds during the install.", bold=True))

    def enter(self):
        self.map.set(*B.preview(self.plan))
        if self.plan.fresh and not self.plan.found.pipewire:
            self.hint.setText("Your real output and microphone are found and connected "
                              "during the install.")
        else:
            self.hint.setText("You can change every connection later in Sluice.")
        while self.form.rowCount():
            self.form.removeRow(0)
        for title, text in B.describe(self.plan):
            value = label(text)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.form.addRow(label(title, bold=True), value)


class Worker(QThread):
    line = Signal(str)
    at = Signal(int, str)
    failed = Signal(str)

    def __init__(self, plan):
        super().__init__()
        self.plan = plan

    def run(self):
        try:
            for i, (title, fn) in enumerate(B.steps(self.plan)):
                self.at.emit(i, title)
                fn(self.plan, self.line.emit)
        except Exception as e:  # noqa: BLE001 - shown to the user, whatever it is
            self.failed.emit(str(e) or type(e).__name__)


class Installing(Page):
    title = "Installing"
    step = "Install"

    def __init__(self, wiz):
        super().__init__(wiz)
        self.now = label("")
        self.bar = QProgressBar()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setAccessibleName("Details")
        self.error = label("", bold=True)
        self.error.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.error.hide()
        self.add(self.now, self.bar, self.error)
        self.box.addWidget(self.log, 1)
        self.worker = None

    def enter(self):
        self.error.hide()
        self.log.clear()
        self.bar.setRange(0, len(B.steps(self.plan)))
        self.worker = Worker(self.plan)
        self.worker.at.connect(self.on_step)
        self.worker.line.connect(self.log.appendPlainText)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.on_finished)
        self.ok = True
        self.worker.start()

    @property
    def busy(self):
        return self.worker is not None and self.worker.isRunning()

    def on_step(self, i, title):
        self.bar.setValue(i)
        self.now.setText(title + "…")

    def on_failed(self, text):
        self.ok = False
        self.now.setText("The install stopped.")
        self.error.setText(text)
        self.error.show()

    def on_finished(self):
        if self.ok:
            self.bar.setValue(self.bar.maximum())
            self.wiz.go(1)
        else:
            self.wiz.refresh()


class Credits(Page):
    title = "Sluice is ready"
    step = "Credits"

    def __init__(self, wiz):
        super().__init__(wiz)
        self.add(label("Sluice is built on these open source projects. Thank you to everyone "
                       "who works on them."))
        inner = QWidget()
        self.grid = QGridLayout(inner)
        self.grid.setColumnStretch(1, 1)
        self.grid.setHorizontalSpacing(18)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(inner)
        self.box.addWidget(area, 1)
        self.add(label("Sluice itself is free software under GPL-3.0-or-later.", faint=True))
        self.open = QCheckBox("Open Sluice now")
        self.open.setChecked(True)
        self.add(self.open)

    def enter(self):
        rows = CREDITS + [c for k, c in OPTIONAL_CREDITS.items() if getattr(self.plan, k)]
        for r, (name, what, licence, url) in enumerate(rows):
            link = QLabel(f'<a href="{url}">{name}</a>')
            link.setOpenExternalLinks(True)
            link.setTextInteractionFlags(Qt.TextBrowserInteraction)
            self.grid.addWidget(link, r, 0)
            self.grid.addWidget(label(what), r, 1)
            self.grid.addWidget(QLabel(licence), r, 2)
        self.grid.setRowStretch(len(rows), 1)


class Wizard(QDialog):
    def __init__(self, plan):
        super().__init__()
        self.plan = plan
        self.setWindowTitle(f"Sluice {B.__version__} installer")
        self.setWindowFlag(Qt.WindowMinimizeButtonHint)
        self.resize(820, 620)
        self.pages = [c(self) for c in
                      (Welcome, Folder, Devices, Audio, Review, Installing, Credits)]
        self.stack = QStackedWidget()
        side = QVBoxLayout()
        side.setContentsMargins(20, 24, 20, 12)
        side.setSpacing(10)
        self.marks = []
        for pg in self.pages:
            self.stack.addWidget(pg)
            m = QLabel(pg.step)
            self.marks.append(m)
            side.addWidget(m)
        side.addStretch()
        left = QFrame()
        left.setLayout(side)
        left.setAutoFillBackground(True)
        left.setBackgroundRole(QPalette.Base)
        left.setFixedWidth(150)
        self.back = QPushButton("Back")
        self.next = QPushButton("Next")
        self.next.setDefault(True)
        self.cancel = QPushButton("Cancel")
        self.back.setAutoDefault(False)
        self.cancel.setAutoDefault(False)
        self.back.clicked.connect(lambda: self.go(-1))
        self.next.clicked.connect(self.on_next)
        self.cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(24, 0, 24, 16)
        buttons.setSpacing(8)
        buttons.addWidget(self.cancel)
        buttons.addStretch()
        buttons.addWidget(self.back)
        buttons.addWidget(self.next)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.stack, 1)
        right.addLayout(buttons)
        main = QHBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        main.addWidget(left)
        main.addLayout(right, 1)
        self.refresh()

    @property
    def page(self):
        return self.stack.currentWidget()

    def on_next(self):
        if isinstance(self.page, Credits):
            if self.page.open.isChecked():
                subprocess.Popen([os.path.join(B.BINDIR, "sluice")], start_new_session=True,
                                 cwd=B.HOME, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.accept()
        elif isinstance(self.page, Installing):
            self.plan.found = B.detect()     # packages may be in place by now
            self.page.enter()
            self.refresh()
        elif self.page.save():
            self.go(1)

    def go(self, by):
        self.stack.setCurrentIndex(self.stack.currentIndex() + by)
        self.page.enter()
        self.refresh()

    def refresh(self):
        i, pg = self.stack.currentIndex(), self.page
        working = isinstance(pg, Installing)
        done = isinstance(pg, Credits)
        busy = working and pg.busy
        self.back.setVisible(not done)
        self.back.setEnabled(i > 0 and not busy)
        self.cancel.setVisible(not done)
        self.cancel.setText("Close" if working else "Cancel")
        self.cancel.setEnabled(not busy)
        self.next.setEnabled(not busy)
        self.next.setText("Finish" if done else "Try again" if working
                          else "Install" if isinstance(pg, Review) else "Next")
        for n, m in enumerate(self.marks):
            f = m.font()
            f.setBold(n == i)
            m.setFont(f)
            m.setText(("✓ " if n < i else "") + self.pages[n].step)
            m.setEnabled(n <= i)
        self.next.setFocus()

    def reject(self):
        if not self.pages[5].busy:       # Esc and the close button, too
            super().reject()

    def closeEvent(self, ev):
        if self.pages[5].busy:
            ev.ignore()
        else:
            super().closeEvent(ev)


def main():
    if os.geteuid() == 0:
        print("Run the installer as your normal user, without sudo.", file=sys.stderr)
        return 1
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Sluice installer")
    app.setDesktopFileName("io.sluice.Mixer")
    app.setWindowIcon(QIcon(os.path.join(B.PAYLOAD, "data", B.ICON_REL)))
    wiz = Wizard(B.Plan(B.detect()))
    return 0 if wiz.exec() else 1


if __name__ == "__main__":
    sys.exit(main())
