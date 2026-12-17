import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

Page {
    title: "Tasks"
    subtitle: "Every request becomes a task with its executed steps. Interrupted tasks can be resumed."
    actions: [ Btn { text: "Refresh"; onClicked: nexus.refreshTasks() } ]
    Component.onCompleted: nexus.refreshTasks()
    Text { visible: nexus.tasks.length === 0; text: "No tasks yet."; color: Theme.faint }
    ListView {
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 8
        model: nexus.tasks
        ScrollBar.vertical: ScrollBar {}
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width; radius: 12; color: Theme.panel; border.color: Theme.line
            height: c.implicitHeight + 20
            readonly property color tint: ({ completed: Theme.ok, failed: Theme.danger, cancelled: Theme.faint, interrupted: Theme.warn, awaiting_approval: Theme.warn })[modelData.state] || Theme.accent
            ColumnLayout {
                id: c; anchors.fill: parent; anchors.margins: 10; spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    Chip { text: modelData.state; tint: parent.parent.parent.tint }
                    Text { text: modelData.goal; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
                    Text { text: (modelData.updated_at || "").slice(11, 16); color: Theme.faint; font.pixelSize: 11 }
                    Btn { visible: modelData.state === "interrupted"; text: "Resume"; onClicked: nexus.resumeTask(modelData.id) }
                }
                Repeater {
                    model: modelData.plan || []
                    Text { required property var modelData; text: ({ done: "✓ ", active: "▸ ", pending: "○ " })[modelData.status] + modelData.step; color: Theme.muted; font.pixelSize: 12 }
                }
                Repeater {
                    model: modelData.steps || []
                    Text {
                        required property var modelData
                        text: (modelData.ok ? "✓ " : "✗ ") + modelData.summary + (modelData.detail ? " — " + modelData.detail : "")
                        color: modelData.ok ? Theme.muted : Theme.danger; font.family: Theme.mono; font.pixelSize: 11
                        elide: Text.ElideRight; Layout.fillWidth: true
                    }
                }
                Text { visible: !!modelData.error; text: modelData.error || ""; color: Theme.danger; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
            }
        }
    }
}
