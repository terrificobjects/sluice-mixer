import QtQuick

// Every color the controls use. `custom` holds the user's own choices.
QtObject {
    property bool dark: true
    property var custom: ({})

    function pick(role, night, day) { return custom[role] || (dark ? night : day) }
    function on(c) { return 0.3 * c.r + 0.59 * c.g + 0.11 * c.b > 0.55 ? "#14171d" : "#ffffff" }
    function faded(c, a) { return Qt.rgba(c.r, c.g, c.b, a) }

    readonly property color background: pick("Background", "#15171c", "#eef0f4")
    readonly property color card: pick("Card", "#232733", "#ffffff")
    readonly property color button: pick("Button", "#2d3240", "#e4e7ee")
    readonly property color text: pick("Text", "#dfe3ea", "#1d2230")
    readonly property color routeA: pick("RouteA", "#2e7d4f", "#2e8b57")
    readonly property color routeB: pick("RouteB", "#2c5f9e", "#2f68b8")
    readonly property color mute: pick("Mute", "#b23a3a", "#c94343")
    readonly property color solo: pick("Solo", "#b8932a", "#d9ab2e")
    readonly property color volume: pick("Volume", "#4b84d6", "#3a74c9")

    readonly property color muted: faded(text, 0.66)
    readonly property color line: faded(text, 0.15)
    readonly property color groove: faded(text, 0.16)
    readonly property color hover: faded(text, 0.10)
    readonly property color handle: dark ? "#e6e9ef" : "#ffffff"
    readonly property color nameA: custom.RouteA || (dark ? "#7fd69a" : "#1f8a4c")
    readonly property color nameB: custom.RouteB || (dark ? "#7fb0f0" : "#2f68b8")
}
