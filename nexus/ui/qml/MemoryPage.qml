import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

Page {
    title: "Memory"
    subtitle: "What NEXUS remembers about you. Stored locally; secrets are refused. Pinned memories are always in context."
    actions: [
        Btn { text: "Export"; onClicked: nexus.exportMemories() },
        Btn { text: "Clear all"; danger: true; onClicked: clearDlg.open() }
    ]
    Dialog { id: clearDlg; modal: true; anchors.centerIn: Overlay.overlay; title: "Delete all memories?"; standardButtons: Dialog.Yes | Dialog.No; onAccepted: nexus.clearMemories("") }
    Component.onCompleted: nexus.refreshMemories("")

    RowLayout {
        Layout.fillWidth: true
        Field { id: search; Layout.fillWidth: true; placeholderText: "Search memories…"; onTextChanged: searchTimer.restart() }
        Timer { id: searchTimer; interval: 300; onTriggered: nexus.refreshMemories(search.text) }
    }
    RowLayout {
        Layout.fillWidth: true
        Field { id: newMem; Layout.fillWidth: true; placeholderText: "Add something to remember…"; onAccepted: add.clicked() }
        Combo { id: kind; model: ["fact", "preference", "project", "person", "instruction"]; implicitWidth: 130 }
        Btn { id: add; text: "Add"; primary: true; enabled: newMem.text.trim().length > 0; onClicked: { nexus.addMemory(newMem.text, kind.currentText, ""); newMem.text = "" } }
    }
    Text { visible: nexus.memories.length === 0; text: search.text ? "Nothing matches." : "No memories yet. Say “remember that …”."; color: Theme.faint }
    ListView {
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 6
        model: nexus.memories
        ScrollBar.vertical: ScrollBar {}
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width; height: row.implicitHeight + 16; radius: 10
            color: Theme.panel; border.color: modelData.pinned ? Theme.accent : Theme.line
            RowLayout {
                id: row; anchors.fill: parent; anchors.margins: 8; spacing: 8
                Chip { text: modelData.kind }
                TextField {
                    id: content; text: modelData.content; color: Theme.text; font.pixelSize: 13; Layout.fillWidth: true
                    background: Rectangle { color: content.activeFocus ? Theme.bg : "transparent"; radius: 6; border.color: content.activeFocus ? Theme.accent : "transparent" }
                    onEditingFinished: if (text !== modelData.content && text.trim().length) nexus.updateMemory(modelData.id, text, modelData.kind, modelData.pinned)
                }
                Text { text: modelData.source + " · " + (modelData.created_at || "").slice(0, 10); color: Theme.faint; font.pixelSize: 10 }
                IconButton { glyph: modelData.pinned ? "★" : "☆"; tip: modelData.pinned ? "Unpin" : "Pin (always in context)"; active: modelData.pinned; onClicked: nexus.updateMemory(modelData.id, modelData.content, modelData.kind, !modelData.pinned) }
                IconButton { glyph: "✕"; tip: "Delete"; tint: Theme.danger; onClicked: nexus.deleteMemory(modelData.id) }
            }
        }
    }
}
