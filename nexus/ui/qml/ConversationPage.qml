import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

Page {
    title: "Conversation"
    subtitle: "Current conversation. Older conversations are kept in the local database."
    actions: [
        Btn { text: "New conversation"; onClicked: nexus.newConversation() },
        Btn { text: "Delete all history"; danger: true; onClicked: confirm.open() }
    ]
    Dialog {
        id: confirm; modal: true; anchors.centerIn: Overlay.overlay
        title: "Delete every stored conversation?"
        standardButtons: Dialog.Yes | Dialog.No
        onAccepted: nexus.clearConversations()
    }
    ListView {
        id: list
        Layout.fillWidth: true; Layout.fillHeight: true
        clip: true; spacing: 10
        model: nexus.conversation
        ScrollBar.vertical: ScrollBar {}
        onCountChanged: positionViewAtEnd()
        Component.onCompleted: positionViewAtEnd()
        footer: Item {
            width: list.width; height: nexus.streamingText.length ? streamBubble.height + 10 : 0
            Rectangle {
                id: streamBubble; visible: nexus.streamingText.length > 0
                y: 10; width: Math.min(list.width * 0.85, streamText.implicitWidth + 24); height: streamText.implicitHeight + 18
                radius: 12; color: Theme.panel; border.color: Theme.line
                Text { id: streamText; anchors.fill: parent; anchors.margins: 9; text: nexus.streamingText + " ▍"; color: Theme.text; wrapMode: Text.Wrap; font.pixelSize: 13; textFormat: Text.MarkdownText; width: list.width * 0.85 - 24 }
            }
        }
        delegate: Item {
            required property var modelData
            width: list.width
            height: bubble.height
            readonly property bool mine: modelData.role === "user"
            Rectangle {
                id: bubble
                anchors.right: mine ? parent.right : undefined
                width: Math.min(list.width * 0.85, Math.max(msg.implicitWidth, tools.implicitWidth) + 24)
                height: col.implicitHeight + 18
                radius: 12
                color: mine ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.16) : Theme.panel
                border.color: mine ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.35) : Theme.line
                ColumnLayout {
                    id: col; anchors.fill: parent; anchors.margins: 9; spacing: 4
                    Text {
                        id: tools; visible: (modelData.tools || []).length > 0
                        text: (modelData.tools || []).join("\n"); color: Theme.muted; font.family: Theme.mono; font.pixelSize: 11
                        wrapMode: Text.WrapAnywhere; Layout.maximumWidth: list.width * 0.85 - 24
                    }
                    TextEdit {
                        id: msg; text: modelData.text; readOnly: true; selectByMouse: true
                        textFormat: mine ? TextEdit.PlainText : TextEdit.MarkdownText
                        color: Theme.text; font.pixelSize: 13; wrapMode: Text.Wrap
                        Layout.maximumWidth: list.width * 0.85 - 24; Layout.fillWidth: true
                    }
                    Text {
                        text: (modelData.time || "") + (modelData.modality === "voice" ? " · 🎙" : "") + (modelData.ms ? " · " + (modelData.ms / 1000).toFixed(1) + " s" : "")
                        color: Theme.faint; font.pixelSize: 10
                    }
                }
                TapHandler { acceptedButtons: Qt.RightButton; onTapped: nexus.copyText(modelData.text) }
            }
        }
    }
}
