import QtQuick

// "Allow this?" — shown for anything the safety policy won't do on its own.
// Never takes keyboard focus, so a stray Enter can't approve something.
Rectangle {
    id: view

    readonly property var req: Backend.approval
    readonly property bool severe: req && req.level >= 3
    readonly property string reasonText: {
        if (!req) return "";
        const r = String(req.reason || "");
        const cut = r.indexOf(" — ");
        return cut > 0 ? r.slice(0, cut) : r;
    }
    property bool showDetails: false

    visible: req !== null && req !== undefined
    implicitHeight: col.implicitHeight + 28
    radius: 20
    color: Theme.module
    border.width: 1
    border.color: severe ? "#55ff3b30" : "#40ffcc00"

    Column {
        id: col
        x: 14; y: 14
        width: parent.width - 28
        spacing: 10

        Row {
            spacing: 8
            Text {
                text: Theme.iWarn
                color: view.severe ? Theme.red : Theme.yellow
                font.family: Theme.font
                font.pixelSize: 13
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                text: view.severe ? "This can't be undone — allow it?" : "Allow this?"
                color: Theme.textPrimary
                font.family: Theme.font
                font.pixelSize: 13
                font.weight: Font.Bold
                anchors.verticalCenter: parent.verticalCenter
            }
        }

        Text {
            width: parent.width
            text: view.req ? (view.req.summary || view.req.tool) : ""
            color: Theme.textPrimary
            wrapMode: Text.Wrap
            font.family: Theme.font
            font.pixelSize: 12
        }
        Text {
            width: parent.width
            visible: text !== ""
            text: view.reasonText
            color: Theme.textSecondary
            wrapMode: Text.Wrap
            font.family: Theme.font
            font.pixelSize: 11
        }

        Text {
            text: (view.showDetails ? "Hide details" : "Show details") + "  " + (view.req ? view.req.tool : "")
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 10
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: view.showDetails = !view.showDetails
            }
        }
        Text {
            visible: view.showDetails
            width: parent.width
            text: view.req ? JSON.stringify(view.req.arguments || {}, null, 1).slice(0, 900) : ""
            color: Theme.textSecondary
            wrapMode: Text.WrapAnywhere
            font.family: Theme.font
            font.pixelSize: 10
        }

        Row {
            spacing: 8
            IconButton {
                text: "Deny"
                icon: Theme.iClose
                onClicked: Backend.answer(view.req.id, false)
            }
            IconButton {
                text: "Allow"
                icon: Theme.iCheck
                fill: view.severe ? Theme.red : Theme.accent
                fillHover: view.severe ? Theme.redSoft : Theme.accentSoft
                onClicked: Backend.answer(view.req.id, true)
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: Backend.voiceRunning ? "or say yes / no" : ""
                color: Theme.textTertiary
                font.family: Theme.font
                font.pixelSize: 10
            }
        }
    }
}
