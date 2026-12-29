import QtQuick
import QtQuick.Layouts

// One strip or bus. Tall: a mixer channel. Wide: a row with a flat fader.
Rectangle {
    id: ch
    required property var mixer
    required property Look look
    required property string channelId
    property string section
    property bool tall: false
    property bool wheelWorks: true

    readonly property bool isBus: section === "out" || section === "master" || section === "virtualout"
    readonly property bool narrow: width < 270
    readonly property var info: ((isBus ? mixer.state.buses : mixer.state.strips) || [])
                                .find(e => e.id === channelId) || ({})
    readonly property var devices: mixer.state.devices || ({})
    readonly property bool picks: section === "out" || section === "hardware"
    readonly property string entries: JSON.stringify([{id: "", name: "No device"}].concat(
        (section === "out" ? devices.outputs : devices.inputs) || []))
    readonly property string buses: isBus ? "[]" : JSON.stringify((mixer.state.buses || []).map(b => b.id))
    readonly property string title: isBus ? channelId : (info.name || "")
    readonly property var playing: section !== "virtual" ? []
        : (mixer.state.apps || []).filter(a => a.devices.includes(info.device))
    // apps muted by the desktop: silent before they get to this strip
    readonly property var silent: mixer.showsUnmute ? playing.filter(a => a.muted) : []
    readonly property string detail: {
        if (section === "master" || section === "virtualout") {
            const all = (devices.outputs || []).concat(devices.virtual_outputs || [])
            const d = all.find(e => e.id === info.device)
            return d ? d.name : "No device"
        }
        if (section !== "virtual") return ""
        return playing.length ? "▶ " + playing.map(a => a.name + (a.muted ? " (muted)" : "")).join(", ")
                              : "Nothing playing"
    }
    readonly property real level: mixer.levels ? (mixer.levels[channelId] || 0) : -1
    function change(c) { isBus ? mixer.setBus(channelId, c) : mixer.setStrip(channelId, c) }

    implicitWidth: tall ? (isBus ? 92 : 128) : 230
    implicitHeight: (tall ? upright : flat).implicitHeight + 16
    radius: 8
    color: look.card
    border.width: 1; border.color: look.line

    component Name: Text {
        text: ch.title; textFormat: Text.PlainText; elide: Text.ElideRight
        font.pixelSize: ch.isBus ? 15 : 13; font.weight: Font.Bold
        color: !ch.isBus ? ch.look.text : ch.channelId[0] === "A" ? ch.look.nameA : ch.look.nameB
    }
    component Detail: Text {
        text: ch.detail; textFormat: Text.PlainText; elide: Text.ElideRight
        font.pixelSize: 11
        color: ch.playing.some(a => a.muted) ? ch.look.text : ch.detail[0] === "▶" ? ch.look.nameA : ch.look.muted
    }
    component Device: Picker {
        look: ch.look; entries: ch.entries; current: ch.info.device || ""
        what: ch.title + " device"
        onPicked: id => ch.change({device: id})
    }
    component Routes: Flow {
        spacing: 4
        Repeater {
            model: JSON.parse(ch.buses)
            Press {
                required property string modelData
                look: ch.look; text: modelData; what: ch.title + " to " + modelData
                lit: (ch.info.routes || []).includes(modelData)
                litColor: modelData[0] === "A" ? ch.look.routeA : ch.look.routeB
                onClicked: ch.mixer.setRoute(ch.channelId, modelData, !lit)
            }
        }
    }
    component Mute: Press {
        look: ch.look; text: ch.isBus && ch.tall ? "Mute" : "M"; what: "Mute " + ch.title
        lit: ch.info.mute === true; litColor: ch.look.mute
        onClicked: ch.change({mute: !lit})
    }
    component Solo: Press {
        look: ch.look; text: "S"; what: "Solo " + ch.title; visible: !ch.isBus
        lit: ch.info.solo === true; litColor: ch.look.solo
        onClicked: ch.change({solo: !lit})
    }
    component Volume: Fader {
        look: ch.look; gain: ch.info.gain_db || 0; level: ch.level; what: ch.title + " volume"
        dim: ch.info.mute === true; wheelWorks: ch.wheelWorks
        onMoveTo: db => ch.change({gain_db: db})
    }
    component Unmute: Press {
        look: ch.look; lit: true; litColor: ch.look.mute
        visible: ch.silent.length > 0
        text: ch.silent.length === 1 ? "Unmute " + ch.silent[0].name : "Unmute apps"
        what: "Unmute " + ch.silent.map(a => a.name).join(", ")
        onClicked: ch.silent.forEach(a => ch.mixer.unmuteApp(a.id))
    }
    component Db: Text { textFormat: Text.PlainText
        color: ch.look.muted; font.pixelSize: 11; horizontalAlignment: Text.AlignHCenter
    }

    ColumnLayout {
        id: upright
        visible: ch.tall
        anchors.fill: parent; anchors.margins: 8; spacing: 6
        Name { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter }
        Detail { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; visible: ch.detail !== "" }
        Unmute { Layout.fillWidth: true; Layout.preferredWidth: 1 }
        Device { Layout.fillWidth: true; visible: ch.picks }
        Routes { Layout.fillWidth: true; visible: !ch.isBus }
        Volume { id: v1; orientation: Qt.Vertical; Layout.fillHeight: true; Layout.minimumHeight: 70; Layout.preferredHeight: 70
                 Layout.alignment: Qt.AlignHCenter }
        Db { Layout.fillWidth: true; text: v1.label() }
        RowLayout {
            spacing: 6
            Mute { Layout.fillWidth: true }
            Solo { Layout.fillWidth: true }
        }
    }
    ColumnLayout {
        id: flat
        visible: !ch.tall
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
        spacing: 5
        RowLayout {
            spacing: 8
            Name { Layout.fillWidth: !ch.picks || ch.section === "hardware"; Layout.minimumWidth: 24
                   Layout.maximumWidth: ch.picks && !ch.narrow ? ch.width * 0.35 : Number.POSITIVE_INFINITY }
            Device { Layout.fillWidth: true; visible: ch.picks && (ch.isBus || !ch.narrow) }
            Detail { Layout.maximumWidth: ch.width * 0.5; visible: ch.detail !== "" }
        }
        Unmute { Layout.fillWidth: true; Layout.preferredWidth: 1 }
        Device { Layout.fillWidth: true; visible: ch.picks && !ch.isBus && ch.narrow }
        Routes { Layout.fillWidth: true; visible: !ch.isBus }
        RowLayout {
            spacing: 6
            Volume { id: v2; Layout.fillWidth: true }
            Db { text: v2.label(); Layout.preferredWidth: 32; visible: !ch.narrow }
            Mute {}
            Solo {}
        }
    }
}
