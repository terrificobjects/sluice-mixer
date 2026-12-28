import QtQuick

// One area of the mixer, side by side (tall cards) or stacked (wide rows)
Item {
    id: s
    required property var mixer
    required property Look look
    property string section: "master"    // out, master, virtualout, virtual, hardware
    property bool tall: false
    property bool showTitle: true
    property bool scrolls: true
    readonly property string title: ({out: "HARDWARE OUT", master: "MASTER SECTION",
                                      virtualout: "VIRTUAL OUT",
                                      virtual: "VIRTUAL INPUTS", hardware: "HARDWARE INPUTS"})[section]
    // as text, so that cards are only rebuilt when the list itself changes
    readonly property string ids: {
        const st = mixer.state
        const l = section === "out" ? (st.buses || []).filter(b => b.kind === "hardware")
                : section === "virtualout" ? (st.buses || []).filter(b => b.kind === "virtual")
                : section === "master" ? (st.buses || [])
                : (st.strips || []).filter(x => x.kind === section)
        return JSON.stringify(l.map(e => e.id))
    }
    readonly property int gap: 8
    readonly property real headSpace: showTitle ? heading.height + 6 : 0
    readonly property int count: rep.count
    readonly property bool scrollable: flick.contentWidth > flick.width + 1
                                       || flick.contentHeight > flick.height + 1
    // the least height side by side needs before anything is cut off
    readonly property real tallHeight: headSpace + ({out: 194, master: 184, virtualout: 184,
                                                    virtual: 244, hardware: 250})[section]
    implicitWidth: tall ? row.implicitWidth : 280
    implicitHeight: headSpace + (tall ? row.implicitHeight : row.height)

    Text {
        id: heading
        visible: s.showTitle
        text: s.title; color: s.look.muted
        font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 1
        width: parent.width; elide: Text.ElideRight
    }
    Text {
        anchors.centerIn: parent; width: parent.width - 20
        horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
        color: s.look.muted; font.pixelSize: 12
        visible: rep.count === 0
        text: s.mixer.ready ? "Nothing here yet" : "Sluice's routing engine isn't running"
    }
    Flickable {
        id: flick
        anchors { fill: parent; topMargin: s.headSpace }
        clip: true
        interactive: s.scrolls && s.scrollable
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.AutoFlickIfNeeded
        contentWidth: s.tall ? row.width : width
        contentHeight: row.height
        Grid {
            id: row
            readonly property real share: (flick.width - s.gap * (rep.count - 1)) / Math.max(1, rep.count)
            columns: s.tall ? Math.max(1, rep.count) : 1
            spacing: s.gap
            Repeater {
                id: rep
                model: s.mixer.ready ? JSON.parse(s.ids) : []
                Channel {
                    required property string modelData
                    mixer: s.mixer; look: s.look; section: s.section; tall: s.tall
                    channelId: modelData
                    wheelWorks: !s.scrollable
                    width: s.tall ? Math.max(implicitWidth, row.share) : flick.width
                    height: s.tall ? Math.max(flick.height, implicitHeight) : implicitHeight
                }
            }
        }
    }
    Rectangle {      // where you are, when it doesn't all fit
        visible: flick.contentHeight > flick.height + 1
        color: s.look.faded(s.look.text, 0.35); radius: 1.5
        width: 3; height: flick.height * flick.visibleArea.heightRatio
        x: flick.width - 3; y: s.headSpace + flick.height * flick.visibleArea.yPosition
    }
    Rectangle {
        visible: flick.contentWidth > flick.width + 1
        color: s.look.faded(s.look.text, 0.35); radius: 1.5
        height: 3; width: flick.width * flick.visibleArea.widthRatio
        y: s.height - 3; x: flick.width * flick.visibleArea.xPosition
    }
}
