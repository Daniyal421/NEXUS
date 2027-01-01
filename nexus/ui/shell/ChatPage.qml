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
    readonly property string greeting: {
        const h = new Date().getHours();
        const part = h < 5 ? "Up late" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
        return Backend.mode === "cute" ? part + "!" : part + ", Sir.";
    }

    ListView {
        id: list
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        spacing: 16
        model: Backend.conversation
        boundsBehavior: Flickable.StopAtBounds
        onCountChanged: Qt.callLater(positionViewAtEnd)

        // ── empty: greeting and a few things to try ──
        Column {
            anchors.centerIn: parent
            width: parent.width - 24
            spacing: 14
            visible: list.count === 0 && !Backend.active
            Item {
                width: 64; height: 64
                anchors.horizontalCenter: parent.horizontalCenter
                Rectangle { anchors.fill: parent; radius: 32; color: Theme.alpha(Theme.accent, 0.12); border.width: 1; border.color: Theme.alpha(Theme.accent, 0.25) }
                // static: the HUD's core is right beside it, and a breathing orb here kept the
                // fullscreen window redrawing at the monitor's refresh rate
                Rectangle { anchors.centerIn: parent; width: 14; height: 14; radius: 7; color: Theme.accent; opacity: 0.85 }
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                text: page.greeting
                color: Theme.textPrimary
                font.family: Theme.font
                font.pixelSize: 20
                font.weight: Font.DemiBold
                font.letterSpacing: -0.4
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                text: Backend.voiceRunning ? "Say “" + Backend.wakeWord + "”, or type below." : "Type below, or switch the mic on above."
                color: Theme.textSecondary
                wrapMode: Text.Wrap
                font.family: Theme.font
                font.pixelSize: 12
            }
            Flow {
                width: parent.width
                spacing: 8
                topPadding: 6
                Repeater {
                    model: ["What's on today?", "Explain what's on my screen", "Start an agent to…", "Play something to focus"]
                    Chip {
                        required property string modelData
                        text: modelData
                        clickable: true
                        onClicked: modelData.endsWith("…") ? page.setInput(modelData.slice(0, -1)) : Backend.submit(modelData)
                    }
                }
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
            readonly property var toolList: tools === "" ? [] : tools.split("\n")
            width: ListView.view.width
            height: isCard ? cardLoader.height : (mine ? bubble.height : reply.implicitHeight)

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

            // you: an accent-tinted glass bubble on the right
            Rectangle {
                id: bubble
                visible: msg.mine
                anchors.right: parent.right
                width: Math.min(body.implicitWidth + 30, parent.width * 0.9)
                height: body.implicitHeight + 20
                radius: Theme.rM
                bottomRightRadius: 0
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0; color: Theme.alpha(Theme.accent, 0.22) }
                    GradientStop { position: 1; color: Theme.alpha(Theme.accent2, 0.18) }
                }
                border.width: 1
                border.color: Theme.alpha(Theme.accent, 0.3)
                Text {
                    id: body
                    x: 15
                    y: 10
                    width: Math.min(implicitWidth, msg.width * 0.9 - 30)
                    text: msg.text
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 14
                }
            }

            // NEXUS: a small name line, the reply, and what it used
            Column {
                id: reply
                visible: !msg.mine && !msg.isCard
                width: parent.width
                spacing: 7
                Row {
                    spacing: 7
                    Rectangle { width: 6; height: 6; radius: 3; color: msg.ok ? Theme.accent : Theme.red; anchors.verticalCenter: parent.verticalCenter }
                    Text { text: Backend.name; color: Theme.textSecondary; font.family: Theme.font; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.6 }
                    Text { text: msg.time; visible: msg.time !== ""; color: Theme.textTertiary; font.family: Theme.font; font.pixelSize: 11; font.features: { "tnum": 1 } }
                }
                Text {
                    width: parent.width
                    leftPadding: 13
                    text: msg.text
                    textFormat: Text.MarkdownText
                    wrapMode: Text.Wrap
                    color: msg.ok ? Theme.textPrimary : Theme.redSoft
                    linkColor: Theme.accentSoft
                    font.family: Theme.font
                    font.pixelSize: 14
                    lineHeight: 1.35
                    onLinkActivated: link => Qt.openUrlExternally(link)
                }
                Flow {
                    width: parent.width
                    leftPadding: 13
                    spacing: 6
                    visible: msg.toolList.length > 0
                    Repeater {
                        model: msg.toolList
                        Chip {
                            required property string modelData
                            readonly property bool failed: modelData.startsWith("✗")
                            text: modelData.replace(/^[✓✗📎] ?/u, "")
                            icon: failed ? Theme.iClose : modelData.startsWith("📎") ? Theme.iBook : Theme.iCheck
                            tint: failed ? Theme.redSoft : Theme.textSecondary
                            implicitHeight: 22
                        }
                    }
                }
            }
        }

        // ── the exchange in progress ──
        footer: Column {
            width: ListView.view.width
            topPadding: 16
            spacing: 8
            visible: Backend.active || Backend.streaming !== ""
            Row {
                spacing: 7
                Rectangle { width: 6; height: 6; radius: 3; color: Theme.accent; anchors.verticalCenter: parent.verticalCenter }
                Text { text: Backend.name; color: Theme.textSecondary; font.family: Theme.font; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.6 }
            }
            Steps { width: parent.width - 13; x: 13 }
            Text {
                width: parent.width
                leftPadding: 13
                visible: Backend.streaming !== ""
                text: Backend.streaming
                textFormat: Text.MarkdownText
                wrapMode: Text.Wrap
                color: Theme.textPrimary
                font.family: Theme.font
                font.pixelSize: 14
                lineHeight: 1.35
                onTextChanged: Qt.callLater(list.positionViewAtEnd)
            }
            Text {
                leftPadding: 13
                visible: Backend.streaming === "" && Backend.steps.count === 0
                text: "Thinking…"
                color: Theme.textTertiary
                font.family: Theme.font
                font.pixelSize: 12
            }
        }
    }

    // ── composer ──
    Item {
        Layout.fillWidth: true
        implicitHeight: box.height
        Rectangle {   // accent glow while typing
            anchors.fill: box
            anchors.margins: -3
            radius: box.radius + 3
            color: "transparent"
            border.width: 3
            border.color: Theme.alpha(Theme.accent, input.activeFocus ? 0.16 : 0)
            Behavior on border.color { ColorAnimation { duration: Theme.medium } }
        }
        Rectangle {
            id: box
            width: parent.width
            height: Math.max(48, input.implicitHeight + 26)
            radius: Theme.rM
            color: Theme.inputFill
            border.width: 1
            border.color: input.activeFocus ? Theme.alpha(Theme.accent, 0.55) : Theme.inputRim
            Behavior on border.color { ColorAnimation { duration: Theme.fast } }

            IconButton {
                id: newChat
                anchors.left: parent.left
                anchors.leftMargin: 7
                anchors.verticalCenter: parent.verticalCenter
                icon: Theme.iPlus
                size: 34
                fill: "transparent"
                tint: Theme.textTertiary
                tip: "New conversation"
                onClicked: Backend.newConversation()
            }
            TextEdit {
                id: input
                anchors.left: newChat.right
                anchors.leftMargin: 4
                anchors.verticalCenter: parent.verticalCenter
                width: parent.width - newChat.width - 11 - buttons.width - 12
                wrapMode: TextEdit.Wrap
                color: Theme.textPrimary
                selectionColor: Theme.alpha(Theme.accent, 0.6)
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
                    text: Backend.online ? "Ask " + Backend.name + " anything…" : Backend.name + " is offline"
                    color: Theme.textTertiary
                    font: input.font
                }
            }

            Row {
                id: buttons
                anchors.right: parent.right
                anchors.rightMargin: 7
                anchors.verticalCenter: parent.verticalCenter
                spacing: 4
                IconButton {
                    icon: Backend.listening ? Theme.iStop : Theme.iMic
                    size: 34
                    fill: Backend.listening ? Theme.alpha(Theme.accent, 0.35) : "transparent"
                    tint: Backend.listening ? Theme.textPrimary : Theme.textSecondary
                    tip: "Talk"
                    onClicked: Backend.listening ? Backend.cancel() : Backend.talk()
                }
                Rectangle {
                    readonly property bool ready: input.text.trim() !== ""
                    width: 34; height: 34; radius: Theme.rM
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0; color: parent.ready ? Theme.accent : Theme.glass }
                        GradientStop { position: 1; color: parent.ready ? Theme.accent2 : Theme.glass }
                    }
                    Text {
                        anchors.centerIn: parent
                        text: Theme.iSend
                        color: parent.ready ? "white" : Theme.textTertiary
                        font.family: Theme.font
                        font.pixelSize: 13
                    }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: page.send() }
                }
            }
        }
    }
}
