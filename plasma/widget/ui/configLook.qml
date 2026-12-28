import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kcmutils as KCM
import org.kde.kirigami as Kirigami
import org.kde.kquickcontrols as KQuickControls
import "sluice"

KCM.SimpleKCM {
    id: page
    property alias cfg_layout: layoutBox.currentIndex
    property alias cfg_mode: modeBox.currentIndex
    property alias cfg_showTitle: titleBox.checked
    property alias cfg_plasmaBackground: plasmaBox.checked
    property alias cfg_opacity: opacitySlider.value
    property string cfg_dayBackground
    property string cfg_dayCard
    property string cfg_dayButton
    property string cfg_dayText
    property string cfg_dayRouteA
    property string cfg_dayRouteB
    property string cfg_dayMute
    property string cfg_daySolo
    property string cfg_dayVolume
    property string cfg_nightBackground
    property string cfg_nightCard
    property string cfg_nightButton
    property string cfg_nightText
    property string cfg_nightRouteA
    property string cfg_nightRouteB
    property string cfg_nightMute
    property string cfg_nightSolo
    property string cfg_nightVolume

    readonly property var roles: [["Background", "Background"], ["Card", "Channel background"],
        ["Button", "Buttons"], ["Text", "Text"], ["RouteA", "A buttons, when on"],
        ["RouteB", "B buttons, when on"], ["Mute", "Mute, when on"], ["Solo", "Solo, when on"],
        ["Volume", "Volume bar"]]
    readonly property var modes: ["day", "night"]
    Look { id: dayLook; dark: false }
    Look { id: nightLook; dark: true }
    function standard(mode, role) {
        return (mode === "day" ? dayLook : nightLook)[role[0].toLowerCase() + role.slice(1)]
    }

    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing
        Kirigami.FormLayout {
            Layout.fillWidth: true
            QQC2.ComboBox {
                id: layoutBox
                Kirigami.FormData.label: "Layout:"
                model: ["Fit the widget's shape", "Vertical (stacked)", "Horizontal (side by side)"]
            }
            QQC2.ComboBox {
                id: modeBox
                Kirigami.FormData.label: "Colors:"
                model: ["Follow the system's day or night", "Always day", "Always night"]
            }
            QQC2.CheckBox { id: titleBox; text: "Show the title" }
            QQC2.CheckBox { id: plasmaBox; text: "Use Plasma's own background" }
            RowLayout {
                Kirigami.FormData.label: "Background strength:"
                enabled: !plasmaBox.checked
                QQC2.Slider { id: opacitySlider; from: 0; to: 100; stepSize: 1 }
                QQC2.Label { text: opacitySlider.value + " %" }
            }
        }
        GridLayout {
            columns: 4
            Layout.alignment: Qt.AlignHCenter
            columnSpacing: Kirigami.Units.largeSpacing
            Kirigami.Heading { level: 4; text: "Color" }
            Kirigami.Heading { level: 4; text: "Day" }
            Kirigami.Heading { level: 4; text: "Night" }
            Item { width: 1; height: 1 }
            Repeater {
                model: page.roles.length * 4
                delegate: Loader {
                    id: cell
                    required property int index
                    readonly property var role: page.roles[Math.floor(index / 4)]
                    readonly property int column: index % 4
                    sourceComponent: column === 0 ? nameCell : column === 3 ? resetCell : colorCell
                    Component { id: nameCell; QQC2.Label { text: cell.role[1] } }
                    Component {
                        id: colorCell
                        KQuickControls.ColorButton {
                            readonly property string mode: page.modes[cell.column - 1]
                            readonly property string key: "cfg_" + mode + cell.role[0]
                            Accessible.name: cell.role[1] + ", " + mode
                            color: page[key] || page.standard(mode, cell.role[0])
                            onAccepted: c => page[key] = c.toString()
                        }
                    }
                    Component {
                        id: resetCell
                        QQC2.ToolButton {
                            icon.name: "edit-undo"; text: "Sluice's own color"
                            display: QQC2.AbstractButton.IconOnly
                            enabled: page["cfg_day" + cell.role[0]] !== "" || page["cfg_night" + cell.role[0]] !== ""
                            onClicked: page.modes.forEach(m => page["cfg_" + m + cell.role[0]] = "")
                        }
                    }
                }
            }
        }
    }
}
