import QtQuick
import QtQuick.Layouts

// The Quick Access panel. `backend` is sluice/flyout.py.
Rectangle {
    id: f
    required property var backend
    property int maxHeight: 900
    property string page: "out"
    signal done()

    width: 400
    height: Math.min(maxHeight, column.implicitHeight + 24)
    radius: 14
    color: look.background
    border.width: 1; border.color: look.faded(look.text, 0.22)
    Look { id: look; dark: f.backend.dark }

    QtObject {
        id: mixer
        property var state: JSON.parse(f.backend.stateText)
        property bool ready: f.backend.running
        property var levels: f.backend.levels
        function setStrip(id, c) { f.backend.change("strips", id, JSON.stringify(c)) }
        function setBus(id, c) { f.backend.change("buses", id, JSON.stringify(c)) }
        function setRoute(id, bus, on) { f.backend.route(id, bus, on) }
        readonly property bool showsUnmute: false     // the list at the top does
    }
    readonly property var apps: JSON.parse(f.backend.appsText)
    readonly property string mutedApps: JSON.stringify((mixer.state.apps || []).filter(a => a.muted)
                                                       .map(a => ({id: a.id, name: a.name})))
    readonly property string appIds: JSON.stringify(apps.rules.map(a => a.id))

    component Words: Text {
        color: look.text; textFormat: Text.PlainText; elide: Text.ElideRight; font.pixelSize: 12
        verticalAlignment: Text.AlignVCenter
    }
    component Go: Press {
        property string goes
        look: f.lookRef
        onClicked: { f.backend.run(goes); f.done() }
    }
    readonly property Look lookRef: look

    ColumnLayout {
        id: column
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Image { source: "image://icon/io.sluice.Mixer"; sourceSize: Qt.size(22, 22) }
            Words { text: "Sluice"; font.pixelSize: 15; font.weight: Font.Bold }
            Rectangle {
                width: 8; height: 8; radius: 4
                color: mixer.ready ? "#44b072" : "#e05555"
                Accessible.role: Accessible.StaticText
                Accessible.name: mixer.ready ? "Routing engine running" : "Routing engine stopped"
            }
            Item { Layout.fillWidth: true }
            Go { text: "Open Sluice Mixer"; goes: "open" }
        }

        Go { Layout.fillWidth: true; visible: !mixer.ready; text: "Start the routing engine"
             goes: "start"; lit: true }

        Repeater {
            model: mixer.ready ? JSON.parse(f.mutedApps) : []
            Rectangle {
                id: warn
                required property var modelData
                Layout.fillWidth: true
                implicitHeight: 38; radius: 8
                color: look.faded(look.mute, 0.22); border.color: look.mute
                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 6; spacing: 8
                    Words { Layout.fillWidth: true; text: warn.modelData.name + " is muted outside the mixer" }
                    Press {
                        look: f.lookRef; text: "Unmute"; what: "Unmute " + warn.modelData.name
                        onClicked: f.backend.unmuteApp(warn.modelData.id)
                    }
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 34; radius: 8; color: look.card
            visible: mixer.ready
            RowLayout {
                anchors.fill: parent; anchors.margins: 4; spacing: 4
                Repeater {
                    model: [["out", "Outputs"], ["in", "Inputs"], ["apps", "Apps"]]
                    Press {
                        required property var modelData
                        look: f.lookRef; text: modelData[1]; lit: f.page === modelData[0]
                        Layout.fillWidth: true; Layout.preferredWidth: 1
                        onClicked: { f.page = modelData[0]; flick.contentY = 0 }
                    }
                }
            }
        }

        Flickable {
            id: flick
            visible: mixer.ready
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(body.height, f.maxHeight - 175 - 48 * JSON.parse(f.mutedApps).length)
            contentHeight: body.height
            interactive: contentHeight > height + 1
            clip: true; boundsBehavior: Flickable.StopAtBounds
            Column {
                id: body
                width: flick.width; spacing: 12
                component Area: Section {
                    mixer: f.mixerRef; look: f.lookRef
                    width: body.width; height: visible ? implicitHeight : 0
                    scrolls: false
                    visible: count > 0
                }
                Loader {
                    width: parent.width; active: f.page === "out"; visible: active
                    sourceComponent: Column {
                        spacing: 12
                        Area { section: "out" }
                        Area { section: "virtualout" }
                    }
                }
                Loader {
                    width: parent.width; active: f.page === "in"; visible: active
                    sourceComponent: Column {
                        spacing: 12
                        Area { section: "virtual" }
                        Area { section: "hardware" }
                    }
                }
                Loader {
                    width: parent.width; active: f.page === "apps"; visible: active
                    sourceComponent: Column {
                        spacing: 8
                        Words {
                            visible: f.apps.rules.length === 0
                            width: parent.width; color: look.muted; wrapMode: Text.Wrap
                            text: "No apps in your list yet. Add one to choose where it plays."
                        }
                        Repeater {
                            model: JSON.parse(f.appIds)
                            Rectangle {
                                id: app
                                required property string modelData
                                readonly property var info: f.apps.rules.find(a => a.id === modelData)
                                                            || ({windows: []})
                                property bool more: false
                                width: body.width; height: inner.implicitHeight + 16
                                radius: 8; color: look.card; border.color: look.line
                                ColumnLayout {
                                    id: inner
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                    spacing: 6
                                    RowLayout {
                                        spacing: 8
                                        Image {
                                            source: "image://icon/" + encodeURIComponent(app.info.icon || "")
                                            sourceSize: Qt.size(22, 22)
                                        }
                                        Words {
                                            Layout.preferredWidth: 110; font.weight: Font.DemiBold
                                            text: app.info.name || ""
                                        }
                                        Picker {
                                            Layout.fillWidth: true
                                            look: f.lookRef; what: app.info.name + " output"
                                            entries: JSON.stringify(f.apps.outputs)
                                            current: app.info.output || ""
                                            onPicked: id => f.backend.rule(app.modelData, "output", id)
                                        }
                                        Press {
                                            look: f.lookRef; text: app.more ? "▴" : "▾"
                                            what: "Input and windows of " + app.info.name
                                            onClicked: app.more = !app.more
                                        }
                                    }
                                    Words {
                                        visible: text !== ""; font.pixelSize: 11; color: look.nameA
                                        text: app.info.playing ? "▶ Playing" : app.info.recording ? "● Recording" : ""
                                    }
                                    RowLayout {
                                        visible: app.more
                                        Words { Layout.preferredWidth: 140; text: "Input"; color: look.muted }
                                        Picker {
                                            Layout.fillWidth: true
                                            look: f.lookRef; what: app.info.name + " input"
                                            entries: JSON.stringify(f.apps.inputs)
                                            current: app.info.input || ""
                                            onPicked: id => f.backend.rule(app.modelData, "input", id)
                                        }
                                    }
                                    Repeater {
                                        model: app.more ? app.info.windows : []
                                        RowLayout {
                                            id: win
                                            required property var modelData
                                            Words { Layout.preferredWidth: 140; text: win.modelData.name; color: look.muted }
                                            Picker {
                                                Layout.fillWidth: true
                                                look: f.lookRef; what: win.modelData.name
                                                entries: JSON.stringify([{id: "", name: "App default"}].concat(
                                                    (win.modelData.input ? f.apps.inputs : f.apps.outputs).slice(1)))
                                                current: win.modelData.device || ""
                                                onPicked: id => f.backend.window(app.modelData, win.modelData.id, id)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        Go { width: parent.width; text: "+  Add app…"; goes: "add" }
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 6
            Go { text: "Reset USB…"; goes: "usb"; Layout.fillWidth: true }
            Go { text: "Restart engine"; goes: "restart"; Layout.fillWidth: true }
            Go { text: "Quit tray"; what: "Quit tray, routing keeps running"; goes: "quit"; Layout.fillWidth: true }
        }
    }
    readonly property QtObject mixerRef: mixer
}
