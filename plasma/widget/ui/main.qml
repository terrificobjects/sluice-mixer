import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import "sluice"

// The same file for all four widgets: the widget's id says which area it shows
PlasmoidItem {
    id: root
    readonly property string section: Plasmoid.metaData.pluginId.split(".").pop()
    readonly property var cfg: Plasmoid.configuration
    readonly property bool onDesktop: Plasmoid.formFactor === PlasmaCore.Types.Planar
    readonly property bool dark: cfg.mode === 1 ? false : cfg.mode === 2 ? true
                                 : Application.styleHints.colorScheme !== Qt.ColorScheme.Light

    Look {
        id: theLook
        dark: root.dark
        custom: {
            const out = {}
            for (const role of ["Background", "Card", "Button", "Text", "RouteA", "RouteB",
                                "Mute", "Solo", "Volume"])
                out[role] = root.cfg[(root.dark ? "night" : "day") + role]
            return out
        }
    }
    Mixer { id: theMixer }

    Plasmoid.icon: "io.sluice.Mixer"
    Plasmoid.backgroundHints: cfg.plasmaBackground ? PlasmaCore.Types.DefaultBackground
                                                   : PlasmaCore.Types.NoBackground
    preferredRepresentation: onDesktop ? fullRepresentation : null
    toolTipSubText: theMixer.ready ? "" : "Sluice's routing engine isn't running"

    fullRepresentation: Item {
        id: full
        readonly property bool tall: root.cfg.layout === 1 ? false : root.cfg.layout === 2 ? true
                                     : width > height * 1.15 && height - 2 * pad >= area.tallHeight
        readonly property int pad: root.cfg.plasmaBackground ? 0 : 10
        Layout.minimumWidth: 150
        Layout.minimumHeight: 90
        Layout.preferredWidth: ({out: 340, master: 560})[root.section] || 460
        Layout.preferredHeight: root.section === "out" ? 230 : 340
        Rectangle {
            anchors.fill: parent; radius: 12
            visible: !root.cfg.plasmaBackground
            color: theLook.background; opacity: root.cfg.opacity / 100
        }
        Section {
            id: area
            anchors { fill: parent; margins: full.pad }
            mixer: theMixer; look: theLook
            section: root.section; tall: full.tall; showTitle: root.cfg.showTitle
        }
    }
}
