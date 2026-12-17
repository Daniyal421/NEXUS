import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// The always-visible assistant surface: visualiser, live status, latest
// reply, approvals and the text input.
ColumnLayout {
    id: home
    spacing: 10
    property string lastTool: ""

    Connections {
        target: nexus
        function onTokenPulse() { orb.kick() }
        function onToolActivity(t) { home.lastTool = t; toolFade.restart() }
    }

    Item {
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(width, 240)
        Orb {
            id: orb
            anchors.centerIn: parent
            width: Math.min(parent.width, parent.height); height: width
            assistantState: nexus.state
            micLevel: nexus.micLevel
            ttsLevel: nexus.ttsLevel
            speech: nexus.speechActive
        }
        MouseArea {
            anchors.centerIn: parent; width: parent.height * 0.6; height: width
            cursorShape: Qt.PointingHandCursor
            onClicked: (nexus.state === "idle" || nexus.state === "listening") ? nexus.activateVoice() : nexus.cancel()
            Accessible.name: "Talk to NEXUS"
        }
    }

    ColumnLayout {
        Layout.fillWidth: true; spacing: 2
        Text {
            Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter
            text: Theme.stateLabel(nexus.state) + (nexus.stateDetail ? " · " + nexus.stateDetail : "")
            color: Theme.stateColor(nexus.state); font.pixelSize: 14; font.weight: Font.DemiBold
            elide: Text.ElideRight
        }
        Text {
            id: toolLine
            Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter
            text: home.lastTool; color: Theme.muted; font.pixelSize: 11; font.family: Theme.mono
            elide: Text.ElideMiddle
            opacity: 0
            SequentialAnimation on opacity { id: toolFade; running: false
                NumberAnimation { to: 1; duration: 120 } PauseAnimation { duration: 3500 } NumberAnimation { to: 0; duration: 600 } }
        }
        Text {
            Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter
            visible: nexus.voiceRunning && nexus.state === "idle"
            text: nexus.voiceMode === "followup" ? "Go ahead — no wake word needed" : "Say “NEXUS” or click the orb"
            color: Theme.faint; font.pixelSize: 11
        }
    }

    ApprovalCard { Layout.fillWidth: true }

    Rectangle {
        Layout.fillWidth: true; Layout.fillHeight: true
        Layout.minimumHeight: 60
        radius: Theme.radius; color: Theme.panel; border.color: Theme.line
        Flickable {
            id: replyFlick
            anchors.fill: parent; anchors.margins: 12
            contentHeight: replyText.implicitHeight; clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: replyFlick.contentHeight > replyFlick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }
            onContentHeightChanged: if (nexus.streamingText.length) contentY = Math.max(0, contentHeight - height)
            TextEdit {
                id: replyText
                width: replyFlick.width
                readOnly: true; selectByMouse: true; wrapMode: Text.Wrap
                textFormat: TextEdit.MarkdownText
                color: Theme.text; font.pixelSize: 13
                property var last: {
                    var c = nexus.conversation
                    for (var i = c.length - 1; i >= 0; i--) if (c[i].role === "assistant") return c[i].text
                    return ""
                }
                text: nexus.streamingText.length ? nexus.streamingText : (last || "_Ready._")
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true; spacing: 6
        Field {
            id: input
            Layout.fillWidth: true
            placeholderText: "Ask or tell NEXUS to do something…"
            Accessible.name: "Message"
            onAccepted: { if (text.trim().length) { nexus.submit(text); text = "" } }
            Keys.onEscapePressed: nexus.cancel()
        }
        IconButton {
            readonly property bool busy: ["processing", "thinking", "executing", "speaking", "awaiting_approval"].indexOf(nexus.state) >= 0
            glyph: busy ? "■" : "➤"; tip: busy ? "Stop (Esc)" : "Send (Enter)"
            tint: busy ? Theme.danger : Theme.accent
            onClicked: busy ? nexus.cancel() : input.accepted()
        }
    }
}
