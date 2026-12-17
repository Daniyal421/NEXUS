import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window
import "."

Window {
    id: root
    title: "NEXUS"
    width: 380; height: 560
    minimumWidth: 320; minimumHeight: 420
    color: "transparent"
    flags: Qt.Window | Qt.FramelessWindowHint
    property string mode: "compact"
    property int page: 0
    signal modeRequested(string mode)

    function setMode(m) { if (m !== mode) { mode = m; modeRequested(m) } }

    Connections {
        target: nexus
        function onWindowCommand(c) {
            if (c === "show") { root.show(); root.raise(); root.requestActivate() }
            else if (c === "hide") root.hide()
            else if (c === "toggle") { if (root.visible) root.hide(); else { root.show(); root.requestActivate(); root.modeRequested(root.mode) } }
            else if (c.indexOf("expand") === 0) {
                var pages = ["conversation", "tasks", "memory", "routines", "notifications", "settings", "diagnostics"]
                var i = pages.indexOf(c.split(":")[1] || "")
                if (i >= 0) root.page = i
                root.show(); root.setMode("expanded")
            }
            else if (c === "compact") root.setMode("compact")
        }
        function onToast(msg, kind) { toast.show(msg, kind) }
    }

    Shortcut { sequences: ["Ctrl+E"]; onActivated: root.setMode(root.mode === "compact" ? "expanded" : "compact") }
    Shortcut { sequences: ["Ctrl+N"]; onActivated: nexus.newConversation() }
    Shortcut { sequences: ["Ctrl+Space"]; onActivated: nexus.activateVoice() }
    Shortcut { sequences: ["Ctrl+W"]; onActivated: root.hide() }
    Shortcut { sequences: ["Ctrl+Q"]; onActivated: Qt.quit() }

    Rectangle {
        id: frame
        anchors.fill: parent
        radius: 18
        color: Qt.rgba(Theme.bg.r, Theme.bg.g, Theme.bg.b, nexus.ui.opacity || 0.94)
        border.color: Qt.rgba(Theme.stateColor(nexus.state).r, Theme.stateColor(nexus.state).g, Theme.stateColor(nexus.state).b, nexus.state === "idle" ? 0.25 : 0.6)
        border.width: 1
        Behavior on border.color { ColorAnimation { duration: 250 } }

        ColumnLayout {
            anchors.fill: parent; anchors.margins: 14
            spacing: 10

            // header — also the drag handle
            RowLayout {
                Layout.fillWidth: true; spacing: 4
                Item {
                    Layout.fillWidth: true; implicitHeight: 32
                    DragHandler { target: null; onActiveChanged: if (active) root.startSystemMove() }
                    RowLayout {
                        anchors.fill: parent; spacing: 8
                        Text { text: "NEXUS"; color: Theme.text; font.pixelSize: 15; font.weight: Font.Bold; font.letterSpacing: 2 }
                        Repeater {
                            model: nexus.health.filter(function (h) { return h.status === "unavailable" || h.status === "degraded" })
                            Rectangle {
                                required property var modelData
                                width: 8; height: 8; radius: 4; color: Theme.healthColor(modelData.status)
                                ToolTip.visible: hm.containsMouse; ToolTip.text: modelData.name + ": " + modelData.detail
                                MouseArea { id: hm; anchors.fill: parent; anchors.margins: -4; hoverEnabled: true; onClicked: { root.page = 6; root.setMode("expanded") } }
                            }
                        }
                        Item { Layout.fillWidth: true }
                    }
                }
                Chip { visible: nexus.activeTaskCount > 0; text: nexus.activeTaskCount + " task" + (nexus.activeTaskCount > 1 ? "s" : ""); tint: Theme.accent
                       TapHandler { onTapped: { root.page = 1; root.setMode("expanded") } } }
                IconButton {
                    glyph: "●"; tint: Theme.warn; tip: "Unread notifications"; visible: nexus.unreadNotifications > 0
                    onClicked: { root.page = 4; root.setMode("expanded") }
                    Rectangle { anchors.right: parent.right; anchors.top: parent.top; width: 14; height: 14; radius: 7; color: Theme.danger
                        Text { anchors.centerIn: parent; text: nexus.unreadNotifications; color: "white"; font.pixelSize: 9 } }
                }
                MicButton { on: nexus.voiceRunning; tip: nexus.voiceRunning ? "Voice on — click to stop listening" : "Voice off — click to start"; onClicked: nexus.setVoiceEnabled(!nexus.voiceRunning) }
                IconButton { glyph: root.mode === "compact" ? "⤢" : "⤡"; tip: root.mode === "compact" ? "Expand (Ctrl+E)" : "Compact (Ctrl+E)"; onClicked: root.setMode(root.mode === "compact" ? "expanded" : "compact") }
                IconButton { glyph: "—"; tip: "Hide (Ctrl+W) · nexus --toggle shows it again"; onClicked: root.hide() }
            }

            RowLayout {
                Layout.fillWidth: true; Layout.fillHeight: true; spacing: 14
                HomePanel { Layout.preferredWidth: root.mode === "compact" ? -1 : 340; Layout.fillWidth: root.mode === "compact"; Layout.fillHeight: true }
                Rectangle { visible: root.mode === "expanded"; Layout.fillHeight: true; width: 1; color: Theme.line }
                ColumnLayout {
                    visible: root.mode === "expanded"
                    Layout.fillWidth: true; Layout.fillHeight: true; spacing: 10
                    TabBar {
                        id: tabs
                        Layout.fillWidth: true
                        currentIndex: root.page
                        onCurrentIndexChanged: root.page = currentIndex
                        background: Rectangle { color: "transparent" }
                        Repeater {
                            model: ["Conversation", "Tasks", "Memory", "Routines", "Notifications", "Settings", "Diagnostics"]
                            TabButton {
                                required property string modelData
                                text: modelData; width: implicitWidth + 8
                                contentItem: Text { text: parent.text; color: parent.checked ? Theme.accent : Theme.muted; font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter }
                                background: Rectangle { color: "transparent"; Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 2; color: parent.parent.checked ? Theme.accent : "transparent" } }
                            }
                        }
                    }
                    Loader {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        active: root.mode === "expanded"
                        source: ["ConversationPage.qml", "TasksPage.qml", "MemoryPage.qml", "RoutinesPage.qml", "NotificationsPage.qml", "SettingsPage.qml", "DiagnosticsPage.qml"][root.page]
                    }
                }
            }
        }

        Rectangle {
            id: toast
            property string kind: "info"
            function show(m, k) { msg.text = m; kind = k; opacity = 1; hideTimer.restart() }
            anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 70
            width: Math.min(parent.width - 40, msg.implicitWidth + 28); height: msg.implicitHeight + 16; radius: 10
            color: kind === "error" ? Qt.darker(Theme.danger, 2.2) : Theme.raised
            border.color: kind === "error" ? Theme.danger : Theme.line
            opacity: 0; visible: opacity > 0
            Behavior on opacity { NumberAnimation { duration: 200 } }
            Text { id: msg; anchors.centerIn: parent; width: Math.min(implicitWidth, toast.parent.width - 68); color: Theme.text; wrapMode: Text.Wrap; font.pixelSize: 12 }
            Timer { id: hideTimer; interval: 4000; onTriggered: toast.opacity = 0 }
        }
    }
}
