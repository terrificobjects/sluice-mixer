import QtQuick
import org.kde.plasma.workspace.dbus as DBus

// Sluice's public API (docs/API.md), which is all a widget can reach
QtObject {
    id: m
    property var state: ({})
    readonly property bool ready: watcher.registered && state.api !== undefined
    readonly property var levels: null   // not in the API
    property var waiting: ({})

    function setStrip(id, changes) { queue("SetStrip", id, changes) }
    function setBus(id, changes) { queue("SetBus", id, changes) }
    function setRoute(id, bus, on) { call("SetRoute", [id, bus, on]) }
    function unmuteApp(id) { call("MuteApp", [id, false]) }
    readonly property bool showsUnmute: true

    // a moving fader sends at most 25 changes a second
    function queue(method, id, changes) {
        const key = method + " " + id
        waiting[key] = Object.assign(waiting[key] || {}, changes)
        if (!sender.running) sender.start()
    }
    function flush() {
        const w = waiting
        waiting = {}
        for (const key in w) {
            const cut = key.indexOf(" ")
            call(key.slice(0, cut), [key.slice(cut + 1), new DBus.dict(w[key])])
        }
    }
    function call(method, args) {
        const reply = DBus.SessionBus.asyncCall({service: "io.sluice.Engine", path: "/io/sluice/Api",
            iface: "io.sluice.Api1", member: method, arguments: args})
        reply.finished.connect(() => {
            if (reply.isError) {
                console.warn("Sluice:", reply.error.message)
                if (method !== "GetState") refresh()     // show what is really set
            } else if (method === "GetState") {
                load(reply.value)
            }
            reply.destroy()
        })
    }
    function refresh() { call("GetState", []) }
    function load(text) {
        const s = JSON.parse(text)
        if (s.api === 1) state = s
    }

    property Timer sender: Timer { interval: 40; onTriggered: m.flush() }
    property DBus.DBusServiceWatcher watcher: DBus.DBusServiceWatcher {
        busType: DBus.BusType.Session
        watchedService: "io.sluice.Engine"
        onRegisteredChanged: if (registered) m.refresh(); else m.state = {}
    }
    property DBus.SignalWatcher changes: DBus.SignalWatcher {
        busType: DBus.BusType.Session
        service: "io.sluice.Engine"; path: "/io/sluice/Api"; iface: "io.sluice.Api1"
        function dbusStateChanged(text) { m.load(text) }
    }
    Component.onCompleted: if (watcher.registered) refresh()
}
