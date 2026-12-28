import QtQuick
import QtQuick.Templates as T

// Dropdown over [{id, name}]. A chosen device that is gone stays visible.
T.ComboBox {
    id: c
    required property Look look
    property string entries: "[]"       // JSON, so it only changes when the list does
    property string current: ""
    property string what: ""
    signal picked(string id)

    readonly property var list: {
        const l = JSON.parse(entries)
        return l.some(e => e.id === current) ? l : l.concat([{id: current, name: "Not connected"}])
    }
    function sync() { currentIndex = list.findIndex(e => e.id === current) }

    model: list
    textRole: "name"; valueRole: "id"
    onListChanged: Qt.callLater(sync)
    onCurrentChanged: Qt.callLater(sync)
    Component.onCompleted: sync()
    onActivated: i => { if (list[i].id !== current) picked(list[i].id) }

    implicitWidth: 120; implicitHeight: 26
    leftPadding: 8; rightPadding: 22
    hoverEnabled: true
    focusPolicy: Qt.TabFocus
    Accessible.name: what + ": " + displayText
    background: Rectangle {
        radius: 6; color: c.look.button
        border.width: c.visualFocus ? 2 : 1
        border.color: c.visualFocus ? c.look.volume : c.look.line
        Rectangle { anchors.fill: parent; radius: 6; color: c.look.hover; visible: c.hovered }
    }
    contentItem: Text {
        text: c.displayText; textFormat: Text.PlainText
        color: c.look.text; font.pixelSize: 12
        elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
    }
    indicator: Text {
        x: c.width - width - 8; y: (c.height - height) / 2
        text: "▾"; color: c.look.muted; font.pixelSize: 12
    }
    delegate: T.ItemDelegate {
        id: d
        required property var modelData
        required property int index
        width: ListView.view ? ListView.view.width : 100
        height: 28; leftPadding: 10; rightPadding: 10
        hoverEnabled: true
        highlighted: c.highlightedIndex === index
        background: Rectangle { radius: 4; color: d.highlighted || d.hovered ? c.look.volume : "transparent" }
        contentItem: Text {
            text: d.modelData.name; textFormat: Text.PlainText; font.pixelSize: 12
            font.weight: d.index === c.currentIndex ? Font.DemiBold : Font.Normal
            color: d.highlighted || d.hovered ? c.look.on(c.look.volume) : c.look.text
            elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
        }
    }
    popup: T.Popup {
        y: c.height + 2; margins: 6; padding: 4
        width: Math.max(c.width, 230)
        height: Math.min(contentItem.implicitHeight + 8, 260)
        contentItem: ListView {
            clip: true; implicitHeight: contentHeight
            model: c.delegateModel; currentIndex: c.highlightedIndex
            boundsBehavior: Flickable.StopAtBounds
        }
        background: Rectangle { radius: 8; color: Qt.alpha(c.look.card, 1); border.color: c.look.faded(c.look.text, 0.3) }
    }
}
