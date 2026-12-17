import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

Page {
    title: "Routines"
    subtitle: "Triggers → actions. High-risk tools are never allowed in routines. You can also ask NEXUS to create one."
    actions: [ Btn { text: editor.visible ? "Close editor" : "New routine"; onClicked: editor.visible = !editor.visible } ]
    Component.onCompleted: nexus.refreshRoutines()

    Rectangle {
        id: editor; visible: false
        Layout.fillWidth: true; Layout.preferredHeight: 230; radius: 12; color: Theme.panel; border.color: Theme.line
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 10
            ScrollView {
                Layout.fillWidth: true; Layout.fillHeight: true
                TextArea {
                    id: json; font.family: Theme.mono; font.pixelSize: 12; color: Theme.text; wrapMode: TextArea.Wrap
                    background: Rectangle { color: Theme.bg; radius: 8 }
                    text: '{\n  "name": "Morning setup",\n  "trigger": {"type": "time", "at": "09:00", "days": ["mon","tue","wed","thu","fri"]},\n  "actions": [\n    {"tool": "open_application", "arguments": {"name": "browser"}},\n    {"say": "Good morning. Browser is open."}\n  ]\n}'
                }
            }
            RowLayout {
                Text { id: err; color: Theme.danger; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true; maximumLineCount: 3; elide: Text.ElideRight }
                Btn { text: "Save routine"; primary: true; onClicked: { err.text = nexus.saveRoutineJson(json.text); if (!err.text) editor.visible = false } }
            }
        }
    }

    Text { visible: nexus.routines.length === 0; text: "No routines. Try: “every weekday at 9, open my browser”."; color: Theme.faint }
    ListView {
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 6
        model: nexus.routines
        ScrollBar.vertical: ScrollBar {}
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width; height: r.implicitHeight + 16; radius: 10; color: Theme.panel; border.color: Theme.line
            RowLayout {
                id: r; anchors.fill: parent; anchors.margins: 8
                Switch { checked: !!modelData.enabled; onToggled: nexus.setRoutineEnabled(modelData.id, checked) }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 2
                    Text { text: modelData.name; color: Theme.text; font.pixelSize: 13; font.weight: Font.Medium }
                    Text { text: modelData.summary; color: Theme.muted; font.pixelSize: 11; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    Text { text: "by " + modelData.created_by + (modelData.last_run ? " · last run " + modelData.last_run.slice(0, 16).replace("T", " ") : ""); color: Theme.faint; font.pixelSize: 10 }
                }
                Btn { text: "Run now"; onClicked: nexus.runRoutine(modelData.id) }
                IconButton { glyph: "✕"; tip: "Delete"; tint: Theme.danger; onClicked: nexus.deleteRoutine(modelData.id) }
            }
        }
    }
}
