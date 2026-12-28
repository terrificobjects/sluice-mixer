import QtQuick
import QtQuick.Templates as T

// A small button that can be lit
T.AbstractButton {
    id: b
    required property Look look
    property bool lit: false
    property color litColor: look.volume
    property string what: text          // for screen readers
    implicitWidth: Math.max(32, label.implicitWidth + 16)
    implicitHeight: 26
    hoverEnabled: true
    focusPolicy: Qt.TabFocus
    Accessible.role: Accessible.Button
    Accessible.name: what + (lit ? ", on" : "")
    Keys.onReturnPressed: click()
    background: Rectangle {
        radius: 6
        color: b.lit ? b.litColor : b.look.button
        border.width: b.visualFocus ? 2 : 1
        border.color: b.visualFocus ? b.look.volume : b.look.line
        Behavior on color { ColorAnimation { duration: 90 } }
        Rectangle {
            anchors.fill: parent; radius: parent.radius; color: b.look.hover
            visible: b.hovered || b.pressed
        }
    }
    contentItem: Text {
        id: label
        text: b.text
        textFormat: Text.PlainText
        font.pixelSize: 12; font.weight: Font.DemiBold
        color: b.lit ? b.look.on(b.litColor) : b.look.text
        horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
}
