pragma Singleton
import QtQuick

QtObject {
    property color accent: (typeof nexus !== "undefined" && nexus.ui.accent) ? nexus.ui.accent : "#6FD3FF"
    readonly property color bg: "#0E1116"
    readonly property color panel: "#151A21"
    readonly property color raised: "#1C232C"
    readonly property color line: "#28313C"
    readonly property color text: "#E6EDF3"
    readonly property color muted: "#8B97A6"
    readonly property color faint: "#5A6573"
    readonly property color ok: "#5FD38A"
    readonly property color warn: "#F2B84B"
    readonly property color danger: "#FF6B6B"
    readonly property int radius: 14
    readonly property string mono: "monospace"
    property bool reduceMotion: (typeof nexus !== "undefined") ? !!nexus.ui.reduce_motion : false

    function stateColor(s) {
        switch (s) {
        case "listening": return accent
        case "thinking": case "processing": return "#B49CFF"
        case "executing": return "#FFB86B"
        case "speaking": return "#7CF0C4"
        case "awaiting_approval": return warn
        case "error": return danger
        default: return Qt.darker(accent, 1.5)
        }
    }
    function stateLabel(s) {
        return ({ idle: "Idle", listening: "Listening", processing: "Processing", thinking: "Thinking",
                  executing: "Working", speaking: "Speaking", awaiting_approval: "Needs approval", error: "Error" })[s] || s
    }
    function healthColor(st) {
        return ({ ok: ok, degraded: warn, unavailable: danger, disabled: faint, unknown: faint })[st] || faint
    }
}
