import QtQuick
import org.kde.layershell as LayerShell

// Covers the screen except the panels, so that a click next to it closes it
Window {
    id: w
    property bool atTop: false
    property bool atLeft: false
    required property var backend
    color: "transparent"
    flags: Qt.FramelessWindowHint
    LayerShell.Window.scope: "sluice-quick-access"
    LayerShell.Window.layer: LayerShell.Window.LayerTop
    LayerShell.Window.anchors: LayerShell.Window.AnchorTop | LayerShell.Window.AnchorBottom
                               | LayerShell.Window.AnchorLeft | LayerShell.Window.AnchorRight
    LayerShell.Window.keyboardInteractivity: LayerShell.Window.KeyboardInteractivityOnDemand
    LayerShell.Window.activateOnShow: true

    property bool wasActive: false
    onVisibleChanged: wasActive = false
    onActiveChanged: if (active) wasActive = true; else if (wasActive) backend.close()
    Shortcut { sequence: "Escape"; onActivated: w.backend.close() }
    MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons; onPressed: w.backend.close() }
    Flyout {
        backend: w.backend
        maxHeight: w.height - 16
        x: w.atLeft ? 8 : w.width - width - 8
        y: w.atTop ? 8 : w.height - height - 8
        onDone: w.backend.close()
        MouseArea { anchors.fill: parent; z: -1 }     // clicks inside don't close it
    }
}
