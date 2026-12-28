import QtQuick
import QtQuick.Templates as T

// Volume from -60 to +12 dB, with the live level drawn next to it if known
T.Slider {
    id: f
    required property Look look
    property real gain: 0               // what the mixer says
    property real level: 0              // 0 to 1, or -1 when unknown
    property bool dim: false
    property bool wheelWorks: true
    property string what: ""
    readonly property bool upright: orientation === Qt.Vertical
    signal moveTo(real db)

    from: -60; to: 12; stepSize: 0.5
    live: true
    implicitWidth: upright ? 34 : 120
    implicitHeight: upright ? 90 : 26
    padding: 0
    hoverEnabled: true
    Accessible.name: what
    // while the user holds it, and shortly after, their hand wins
    onGainChanged: if (!pressed && !hold.running) value = gain
    Component.onCompleted: value = gain
    onMoved: { hold.restart(); moveTo(value) }
    Timer { id: hold; interval: 600; onTriggered: if (!f.pressed) f.value = f.gain }
    onPressedChanged: if (!pressed) hold.restart()

    function set(db) {
        value = Math.max(from, Math.min(to, db))
        hold.restart(); moveTo(value)
    }
    function label() { return value <= from ? "-inf" : (value > 0.04 ? "+" : "") + value.toFixed(1) }

    TapHandler { onDoubleTapped: Qt.callLater(f.set, 0) }   // after the slider itself is done
    WheelHandler {
        enabled: f.wheelWorks
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: ev => f.set(f.value + ev.angleDelta.y / 120 * (ev.modifiers & Qt.ShiftModifier ? 3 : 0.5))
    }

    background: Item {
        Rectangle {
            id: groove
            width: f.upright ? 6 : parent.width
            height: f.upright ? parent.height : 6
            anchors.centerIn: parent
            anchors.horizontalCenterOffset: f.upright && meter.visible ? 4 : 0
            anchors.verticalCenterOffset: !f.upright && meter.visible ? -3 : 0
            radius: 3; color: f.look.groove
            Rectangle {
                readonly property real part: f.position
                radius: 3; anchors.left: parent.left; anchors.bottom: parent.bottom
                width: f.upright ? parent.width : parent.width * part
                height: f.upright ? parent.height * part : parent.height
                color: f.look.volume; opacity: f.dim ? 0.35 : 1
            }
            Rectangle {      // 0 dB
                readonly property real at: 60 / 72
                color: f.look.muted
                x: f.upright ? -3 : parent.width * at
                y: f.upright ? parent.height * (1 - at) : -3
                width: f.upright ? 12 : 1; height: f.upright ? 1 : 12
            }
        }
        Rectangle {
            id: meter
            visible: f.level >= 0
            color: f.look.groove; radius: 1.5
            width: f.upright ? 4 : parent.width
            height: f.upright ? parent.height : 3
            x: f.upright ? parent.width / 2 - 14 : 0
            y: f.upright ? 0 : parent.height / 2 + 8
            Rectangle {
                radius: 1.5; anchors.left: parent.left; anchors.bottom: parent.bottom
                width: f.upright ? parent.width : parent.width * Math.max(0, f.level)
                height: f.upright ? parent.height * Math.max(0, f.level) : parent.height
                color: f.level > 0.95 ? "#f0544f" : f.level > 0.8 ? "#e3c74a" : "#38c76b"
                opacity: f.dim ? 0.35 : 1
            }
        }
    }
    handle: Rectangle {
        width: f.upright ? 22 : 12; height: f.upright ? 12 : 20
        x: f.upright ? groove.x + groove.width / 2 - width / 2 : f.visualPosition * (f.width - width)
        y: f.upright ? f.visualPosition * (f.height - height) : groove.y + groove.height / 2 - height / 2
        radius: 4; color: f.look.handle
        border.width: f.visualFocus ? 2 : 1
        border.color: f.visualFocus || f.pressed || f.hovered ? f.look.volume : f.look.faded(f.look.text, 0.35)
    }
}
