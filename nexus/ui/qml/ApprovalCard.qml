import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// Shown while a tool waits for permission. The decision is enforced by the
// backend policy engine; this card only answers the pending request.
Rectangle {
    id: card
    property var req: nexus.approval
    visible: req && req.id !== undefined
    radius: Theme.radius
    color: Theme.raised
    border.color: req && req.level >= 3 ? Theme.danger : Theme.warn
    border.width: 1.5
    implicitHeight: col.implicitHeight + 24
    focus: visible
    Keys.onReturnPressed: nexus.answerApproval(req.id, true)
    Keys.onEscapePressed: nexus.answerApproval(req.id, false)
    Accessible.role: Accessible.Dialog
    Accessible.name: "Approval required"

    ColumnLayout {
        id: col
        anchors.fill: parent; anchors.margins: 12
        spacing: 8
        RowLayout {
            Text { text: "⚠"; color: card.border.color; font.pixelSize: 16 }
            Text { text: "Allow this action?"; color: Theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; Layout.fillWidth: true }
            Chip { text: card.req ? ["read only", "low risk", "medium risk", "HIGH RISK"][card.req.level] || "" : ""; tint: card.border.color }
        }
        Text {
            text: card.req ? card.req.summary || "" : ""
            color: Theme.text; font.family: Theme.mono; font.pixelSize: 12
            wrapMode: Text.WrapAnywhere; Layout.fillWidth: true; maximumLineCount: 6; elide: Text.ElideRight
        }
        Text {
            visible: text.length > 0
            text: card.req ? (card.req.reason || "") : ""
            color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true
        }
        RowLayout {
            Layout.fillWidth: true
            Text { text: nexus.voiceRunning ? "or say “yes” / “no”" : "Enter = allow · Esc = deny"; color: Theme.faint; font.pixelSize: 11; Layout.fillWidth: true }
            Btn { text: "Deny"; onClicked: nexus.answerApproval(card.req.id, false) }
            Btn { text: "Allow"; primary: true; tint: card.req && card.req.level >= 3 ? Theme.danger : Theme.accent; onClicked: nexus.answerApproval(card.req.id, true) }
        }
    }
}
