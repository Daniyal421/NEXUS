import QtQuick

// Drops out of the capsule while NEXUS works: what you asked, each step, the
// reply as it streams, and any "Allow this?" prompt. Tucks itself away after.
Rectangle {
    id: card

    property bool shown: false
    readonly property bool hovered: hover.hovered
    signal dismiss()
    signal openPanel()

    readonly property string replyText: Backend.streaming !== "" ? Backend.streaming : Backend.reply
    readonly property string askedText: Backend.heard !== "" ? Backend.heard : Backend.request

    width: 380
    height: Math.min(col.implicitHeight + 32, 560)
    radius: 26
    color: "transparent"
    clip: true

    // morph out of the capsule like the island does
    opacity: shown ? 1 : 0
    scale: shown ? 1 : 0.92
    transformOrigin: Item.Top
    visible: opacity > 0.01
    Behavior on opacity { NumberAnimation { duration: Theme.medium; easing.type: Easing.OutCubic } }
    Behavior on scale { NumberAnimation { duration: Theme.morph; easing.type: Easing.OutQuint } }
    Behavior on height { NumberAnimation { duration: Theme.medium; easing.type: Easing.OutCubic } }

    HoverHandler { id: hover }

    AdaptiveSurface {
        anchors.fill: parent
        radius: card.radius
    }

    Column {
        id: col
        x: 16; y: 16
        width: parent.width - 32
        spacing: 12

        // header
        Item {
            width: parent.width
            height: 24
            Row {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 6
                Orb { size: 10; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: Backend.name.toUpperCase()
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 12
                    font.weight: Font.Bold
                    font.letterSpacing: 1
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: !Backend.online ? "offline"
                        : Backend.approval ? "waiting for you"
                        : Backend.listening ? "listening"
                        : Backend.speaking ? "speaking"
                        : Backend.working ? "working"
                        : Backend.headsUp !== "" ? "heads-up"
                        : (Backend.replyOk ? "done" : "finished with problems")
                    color: Theme.textTertiary
                    font.family: Theme.font
                    font.pixelSize: 11
                }
            }
            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 6
                IconButton { icon: Theme.iPanel; size: 24; onClicked: card.openPanel() }
                IconButton { icon: Theme.iClose; size: 24; onClicked: card.dismiss() }
            }
        }

        // offline help
        Text {
            visible: !Backend.online
            width: parent.width
            text: "NEXUS isn't running.\nStart it with  nexus  (or ~/NEXUS/.venv/bin/nexus)."
            color: Theme.textSecondary
            wrapMode: Text.Wrap
            font.family: Theme.font
            font.pixelSize: 12
            lineHeight: 1.2
        }

        ApprovalView { width: parent.width }

        // what you asked
        Text {
            visible: Backend.online && card.askedText !== ""
            width: parent.width
            text: card.askedText
            color: Theme.textSecondary
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
            font.family: Theme.font
            font.pixelSize: 12
            font.italic: true
        }

        Steps {
            width: parent.width
            visible: Backend.online && Backend.steps.count > 0
        }

        // the reply
        Flickable {
            id: flick
            visible: Backend.online && card.replyText !== ""
            width: parent.width
            height: Math.min(replyLabel.implicitHeight, 300)
            contentHeight: replyLabel.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            onContentHeightChanged: if (Backend.streaming !== "") contentY = Math.max(0, contentHeight - height)
            Text {
                id: replyLabel
                width: flick.width
                text: card.replyText
                textFormat: Text.MarkdownText
                color: Backend.replyOk || Backend.streaming !== "" ? Theme.textPrimary : Theme.redSoft
                linkColor: Theme.accentSoft
                wrapMode: Text.Wrap
                font.family: Theme.font
                font.pixelSize: 13
                lineHeight: 1.15
                onLinkActivated: link => Qt.openUrlExternally(link)
            }
        }

        // thinking placeholder
        Text {
            visible: Backend.online && Backend.working && card.replyText === "" && Backend.steps.count === 0 && !Backend.approval
            text: Backend.detail !== "" ? Backend.detail : "Thinking…"
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 12
        }

        Text {
            visible: Backend.toast !== ""
            width: parent.width
            text: Backend.toast
            color: Backend.toastKind === "error" ? Theme.redSoft : Theme.textSecondary
            wrapMode: Text.Wrap
            font.family: Theme.font
            font.pixelSize: 11
        }
    }
}
