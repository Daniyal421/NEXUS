import QtQuick

// An answer card in the chat: a table, a bar or line chart, or a quiz you can retry.
Rectangle {
    id: card
    property var cardData: ({})
    readonly property string kind: cardData.kind || ""
    readonly property real maxValue: {
        const v = cardData.values || [];
        let m = 0;
        for (let i = 0; i < v.length; i++) m = Math.max(m, Math.abs(v[i]));
        return m || 1;
    }
    property var picked: ({})   // quiz: question index → chosen option
    property int quizRound: 0

    implicitHeight: content.implicitHeight + 24
    radius: 16
    color: Theme.module
    border.width: 1
    border.color: Theme.moduleHover

    function fmt(v) {
        const n = Number(v);
        return (Math.abs(n) >= 100 ? n.toFixed(0) : Math.abs(n) >= 10 ? n.toFixed(1) : n.toFixed(2).replace(/\.?0+$/, ""))
            + (card.cardData.unit ? " " + card.cardData.unit : "");
    }

    Column {
        id: content
        x: 12; y: 12
        width: parent.width - 24
        spacing: 10

        Text {
            visible: text !== ""
            width: parent.width
            text: card.cardData.title || ""
            color: Theme.textPrimary
            font.family: Theme.font
            font.pixelSize: 13
            font.weight: Font.Bold
            wrapMode: Text.Wrap
        }

        // ── table ─────────────────────────────────────────────────────
        Grid {
            visible: card.kind === "table"
            width: parent.width
            columns: (card.cardData.columns || []).length || 1
            columnSpacing: 10
            rowSpacing: 4
            Repeater {
                model: card.kind === "table" ? (card.cardData.columns || []).concat([].concat.apply([], card.cardData.rows || [])) : []
                Text {
                    required property var modelData
                    required property int index
                    width: (content.width - 10 * ((card.cardData.columns || []).length - 1)) / Math.max(1, (card.cardData.columns || []).length)
                    text: String(modelData)
                    color: index < (card.cardData.columns || []).length ? Theme.textSecondary : Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: index < (card.cardData.columns || []).length ? 10 : 11
                    font.weight: index < (card.cardData.columns || []).length ? Font.Bold : Font.Normal
                    wrapMode: Text.Wrap
                }
            }
        }

        // ── bar chart ─────────────────────────────────────────────────
        Column {
            visible: card.kind === "bar"
            width: parent.width
            spacing: 5
            Repeater {
                model: card.kind === "bar" ? (card.cardData.labels || []) : []
                Item {
                    required property var modelData
                    required property int index
                    width: content.width
                    height: 16
                    Text {
                        id: barLabel
                        width: content.width * 0.32
                        text: String(modelData)
                        elide: Text.ElideRight
                        color: Theme.textSecondary
                        font.family: Theme.font
                        font.pixelSize: 10
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Rectangle {
                        x: barLabel.width + 6
                        anchors.verticalCenter: parent.verticalCenter
                        height: 10
                        radius: 5
                        color: Theme.accent
                        width: Math.max(2, (content.width * 0.68 - 70) * Math.abs(card.cardData.values[index]) / card.maxValue)
                    }
                    Text {
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        text: card.fmt(card.cardData.values[index])
                        color: Theme.textPrimary
                        font.family: Theme.font
                        font.pixelSize: 10
                    }
                }
            }
        }

        // ── line chart ────────────────────────────────────────────────
        Item {
            visible: card.kind === "line"
            width: parent.width
            height: card.kind === "line" ? 130 : 0
            Canvas {
                id: line
                anchors.fill: parent
                anchors.bottomMargin: 16
                onPaint: {
                    const ctx = getContext("2d");
                    ctx.reset();
                    const v = card.cardData.values || [];
                    if (v.length < 2) return;
                    let lo = Math.min.apply(null, v), hi = Math.max.apply(null, v);
                    if (hi === lo) { hi += 1; lo -= 1; }
                    ctx.strokeStyle = Theme.accent;
                    ctx.lineWidth = 2;
                    ctx.beginPath();
                    for (let i = 0; i < v.length; i++) {
                        const x = i * (width - 4) / (v.length - 1) + 2;
                        const y = height - 4 - (v[i] - lo) / (hi - lo) * (height - 8);
                        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
                    }
                    ctx.stroke();
                }
                Component.onCompleted: requestPaint()
            }
            Text {
                anchors.left: parent.left; anchors.bottom: parent.bottom
                text: (card.cardData.labels || [""])[0] + "  " + card.fmt((card.cardData.values || [0])[0])
                color: Theme.textTertiary; font.family: Theme.font; font.pixelSize: 9
            }
            Text {
                anchors.right: parent.right; anchors.bottom: parent.bottom
                text: (card.cardData.labels || [""]).slice(-1)[0] + "  " + card.fmt((card.cardData.values || [0]).slice(-1)[0])
                color: Theme.textTertiary; font.family: Theme.font; font.pixelSize: 9
            }
        }

        // ── quiz ──────────────────────────────────────────────────────
        Repeater {
            model: card.kind === "quiz" ? (card.cardData.questions || []) : []
            Column {
                id: q
                required property var modelData
                required property int index
                readonly property var choice: { card.quizRound; return card.picked[index]; }
                width: content.width
                spacing: 4
                Text {
                    width: parent.width
                    text: (q.index + 1) + ". " + q.modelData.question
                    color: Theme.textPrimary
                    wrapMode: Text.Wrap
                    font.family: Theme.font
                    font.pixelSize: 12
                }
                Repeater {
                    model: q.modelData.options
                    Rectangle {
                        required property var modelData
                        required property int index
                        readonly property bool chosen: q.choice === index
                        readonly property bool isRight: index === q.modelData.answer
                        width: q.width
                        height: opt.implicitHeight + 10
                        radius: 10
                        color: q.choice === undefined ? (hover.containsMouse ? Theme.moduleHover : "transparent")
                             : isRight ? "#3348c774" : chosen ? "#33ff3b30" : "transparent"
                        border.width: 1
                        border.color: Theme.moduleHover
                        Text {
                            id: opt
                            x: 8; y: 5
                            width: parent.width - 16
                            text: modelData
                            color: Theme.textPrimary
                            wrapMode: Text.Wrap
                            font.family: Theme.font
                            font.pixelSize: 11
                        }
                        MouseArea {
                            id: hover
                            anchors.fill: parent
                            hoverEnabled: true
                            enabled: q.choice === undefined
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                const p = Object.assign({}, card.picked);
                                p[q.index] = index;
                                card.picked = p;
                                card.quizRound++;
                            }
                        }
                    }
                }
                Text {
                    visible: q.choice !== undefined && (q.modelData.explain || "") !== ""
                    width: parent.width
                    text: q.modelData.explain || ""
                    color: Theme.textSecondary
                    wrapMode: Text.Wrap
                    font.family: Theme.font
                    font.pixelSize: 10
                }
            }
        }
        Row {
            visible: card.kind === "quiz" && Object.keys(card.picked).length === (card.cardData.questions || []).length
            spacing: 10
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: {
                    card.quizRound;
                    const qs = card.cardData.questions || [];
                    let right = 0;
                    for (let i = 0; i < qs.length; i++) if (card.picked[i] === qs[i].answer) right++;
                    return right + " / " + qs.length + " right";
                }
                color: Theme.textPrimary
                font.family: Theme.font
                font.pixelSize: 12
                font.weight: Font.Bold
            }
            IconButton {
                text: "Try again"
                icon: Theme.iCheck
                onClicked: { card.picked = ({}); card.quizRound++; }
            }
        }
    }
}
