import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

Page {
    title: "Notifications"
    subtitle: "History of NEXUS notifications, including ones suppressed by quiet hours or mute."
    actions: [ Btn { text: "Dismiss all"; onClicked: nexus.dismissNotifications() } ]
    Component.onCompleted: { nexus.refreshNotifications(); nexus.markNotificationsRead() }
    Text { visible: nexus.notifications.length === 0; text: "Nothing here."; color: Theme.faint }
    ListView {
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 6
        model: nexus.notifications
        ScrollBar.vertical: ScrollBar {}
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width; height: c.implicitHeight + 16; radius: 10; color: Theme.panel
            border.color: modelData.priority === "critical" || modelData.priority === "high" ? Theme.warn : Theme.line
            opacity: modelData.dismissed ? 0.55 : 1
            ColumnLayout {
                id: c; anchors.fill: parent; anchors.margins: 8; spacing: 2
                RowLayout {
                    Text { text: modelData.title; color: Theme.text; font.pixelSize: 13; font.weight: Font.Medium; Layout.fillWidth: true; elide: Text.ElideRight }
                    Chip { visible: !modelData.delivered; text: "suppressed"; tint: Theme.faint }
                    Text { text: (modelData.created_at || "").slice(0, 16).replace("T", " "); color: Theme.faint; font.pixelSize: 10 }
                }
                Text { visible: !!modelData.body; text: modelData.body || ""; color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
            }
        }
    }
}
