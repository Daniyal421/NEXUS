import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: page
    spacing: 10

    function focusInput() { input.forceActiveFocus(); }
    function setInput(text) {
        input.text = text;
        input.cursorPosition = text.length;
        input.forceActiveFocus();
    }
    function send() {
        if (Backend.submit(input.text))
            input.text = "";
    }

    ListView {
        id: list
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        spacing: 12
        model: Backend.conversation
        boundsBehavior: Flickable.StopAtBounds
        onCountChanged: Qt.callLater(positionViewAtEnd)

        // empty state
        Column {
            anchors.centerIn: parent
            width: parent.width - 40
            spacing: 8
            visible: list.count === 0 && !Backend.active
            Orb { size: 22; anchors.horizontalCenter: parent.horizontalCenter }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                text: Backend.voiceRunning ? "Say “" + Backend.wakeWord + "” or type below." : "Type below, or turn voice on in Settings."
                color: Theme.textSecondary
                wrapMode: Text.Wrap
                font.family: Theme.font
                font.pixelSize: 12
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                text: "Not sure what to ask? See Commands."
                color: Theme.textTertiary
                wrapMode: Text.Wrap
                font.family: Theme.font
                font.pixelSize: 11
            }
        }

        delegate: Item {
            id: msg
            required property string role
            required property string text
            required property string time
            required property string tools
            required property bool ok
            readonly property bool mine: role === "user"
            readonly property bool isCard: role === "card"
            width: ListView.view.width
            height: isCard ? cardLoader.height : bubble.height + (toolsText.visible ? toolsText.height + 6 : 0)

            Loader {
                id: cardLoader
                active: msg.isCard
                width: parent.width
                height: item ? item.implicitHeight : 0
                sourceComponent: CardView {
                    width: msg.width
                    cardData: { try { return JSON.parse(msg.text); } catch (e) { return {}; } }
                }
            }

            Rectangle {
                id: bubble
                visible: !msg.isCard
                anchors.right: msg.mine ? parent.right : undefined
                width: msg.mine ? Math.min(body.implicitWidth + 28, parent.width * 0.85) : parent.width
                height: body.implicitHeight + (msg.mine ? 18 : 4)
                radius: 18
                color: msg.mine ? Theme.moduleHover : "transparent"
                Text {
                    id: body
                    x: msg.mine ? 14 : 2
                    y: msg.mine ? 9 : 2
                    width: parent.width - (msg.mine ? 28 : 4)
                    text: msg.text
                    textFormat: msg.mine ? Text.PlainText : Text.MarkdownText
                    wrapMode: Text.Wrap
                    color: msg.ok ? Theme.textPrimary : Theme.redSoft
                    linkColor: Theme.accentSoft
                    font.family: Theme.font
                    font.pixelSize: 13
                    lineHeight: 1.15
                    onLinkActivated: link => Qt.openUrlExternally(link)
                }
            }
            Text {
                id: toolsText
                anchors.top: bubble.bottom
                anchors.topMargin: 6
                width: parent.width
                visible: !msg.mine && !msg.isCard && msg.tools !== ""
                text: msg.tools
                color: Theme.textTertiary
                wrapMode: Text.Wrap
                font.family: Theme.font
                font.pixelSize: 10
            }
        }

        // the exchange in progress
        footer: Column {
            width: ListView.view.width
            topPadding: 10
            spacing: 8
            visible: Backend.active || Backend.streaming !== ""
            Steps { width: parent.width }
            Text {
                width: parent.width
                visible: Backend.streaming !== ""
                text: Backend.streaming
                textFormat: Text.MarkdownText
                wrapMode: Text.Wrap
                color: Theme.textPrimary
                font.family: Theme.font
                font.pixelSize: 13
                onTextChanged: Qt.callLater(list.positionViewAtEnd)
            }
            Text {
                visible: Backend.streaming === "" && Backend.steps.count === 0
                text: "Thinking…"
                color: Theme.textTertiary
                font.family: Theme.font
                font.pixelSize: 12
            }
        }
    }

    // input
    Rectangle {
        Layout.fillWidth: true
        height: Math.max(44, input.implicitHeight + 22)
        radius: 22
        color: Theme.module
        border.width: input.activeFocus ? 1 : 0
        border.color: Theme.alpha(Theme.accent, 0.55)

        TextEdit {
            id: input
            x: 16
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - 16 - buttons.width - 12
            wrapMode: TextEdit.Wrap
            color: Theme.textPrimary
            selectionColor: Theme.accent
            font.family: Theme.font
            font.pixelSize: 13
            enabled: Backend.online
            Keys.onReturnPressed: event => {
                if (event.modifiers & Qt.ShiftModifier)
                    event.accepted = false;
                else
                    page.send();
            }
            Keys.onEnterPressed: page.send()
            Text {
                anchors.fill: parent
                visible: input.text === ""
                text: Backend.online ? "Ask NEXUS anything…" : "NEXUS is offline"
                color: Theme.textTertiary
                font: input.font
            }
        }

        Row {
            id: buttons
            anchors.right: parent.right
            anchors.rightMargin: 6
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            IconButton {
                icon: Backend.listening ? Theme.iStop : Theme.iMic
                size: 32
                fill: Backend.listening ? Theme.accent : "transparent"
                tint: Backend.listening ? Theme.textPrimary : Theme.textSecondary
                onClicked: Backend.listening ? Backend.cancel() : Backend.talk()
            }
            IconButton {
                icon: Theme.iSend
                size: 32
                fill: input.text.trim() !== "" ? Theme.accent : "transparent"
                tint: input.text.trim() !== "" ? Theme.textPrimary : Theme.textTertiary
                onClicked: page.send()
            }
        }
    }
}
