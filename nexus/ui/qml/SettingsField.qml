import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

// One generated setting row. Values are validated and saved by the backend;
// errors come back and are shown inline.
RowLayout {
    id: row
    property var f
    property string error: ""
    property bool needsRestart: false
    property real available: 600
    spacing: 10

    function commit(v) {
        var r = nexus.setSetting(f.key, v)
        error = (r && r !== "restart") ? r : ""
        needsRestart = r === "restart"
    }

    ColumnLayout {
        readonly property real w: Math.min(250, row.available * 0.4)
        Layout.preferredWidth: w; Layout.maximumWidth: w; spacing: 1
        Text { text: row.f.label; color: Theme.text; font.pixelSize: 13; elide: Text.ElideRight; Layout.fillWidth: true }
        Text { text: row.f.key; color: Theme.faint; font.pixelSize: 10; font.family: Theme.mono; elide: Text.ElideMiddle; Layout.fillWidth: true }
        Text { visible: row.error.length > 0; text: row.error; color: Theme.danger; font.pixelSize: 10; wrapMode: Text.Wrap; Layout.fillWidth: true }
        Text { visible: row.needsRestart || (row.f.restart && !row.error); text: row.needsRestart ? "saved · restart NEXUS to apply" : "applies after restart"; color: row.needsRestart ? Theme.warn : Theme.faint; font.pixelSize: 10 }
    }
    Switch {
        visible: row.f.kind === "bool"
        checked: !!row.f.value; onToggled: row.commit(checked)
        Layout.fillWidth: true
    }
    Combo {
        visible: row.f.kind === "choice"
        Layout.fillWidth: true
        model: row.f.choices || []
        currentIndex: Math.max(0, (row.f.choices || []).indexOf(String(row.f.value)))
        displayText: currentText === "" ? "(system default)" : currentText
        onActivated: row.commit(currentText)
    }
    RowLayout {
        visible: row.f.kind === "range"
        Layout.fillWidth: true
        Slider { id: sl; Layout.fillWidth: true; from: row.f.min || 0; to: row.f.max || 1; stepSize: row.f.step || 0.05; value: Number(row.f.value) || 0; onPressedChanged: if (!pressed) row.commit(value) }
        Text { text: sl.value.toFixed(2); color: Theme.muted; font.pixelSize: 12; Layout.preferredWidth: 36 }
    }
    Field {
        visible: ["bool", "choice", "range"].indexOf(row.f.kind) < 0
        Layout.fillWidth: true
        text: String(row.f.value)
        placeholderText: row.f.kind === "list" ? "comma separated" : row.f.kind === "map" ? "tool=allow, other=ask" : ""
        onEditingFinished: if (text !== String(row.f.value)) row.commit(text)
    }
}
