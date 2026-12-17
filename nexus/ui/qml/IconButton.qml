import QtQuick
import QtQuick.Controls
import "."

AbstractButton {
    id: b
    property string glyph: ""
    property string tip: ""
    property color tint: Theme.muted
    property bool active: false
    implicitWidth: 32; implicitHeight: 32
    hoverEnabled: true
    focusPolicy: Qt.TabFocus
    Accessible.name: tip
    contentItem: Text {
        text: b.glyph; font.pixelSize: 16; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        color: b.active ? Theme.accent : (b.hovered ? Theme.text : b.tint)
    }
    background: Rectangle {
        radius: 9
        color: b.down ? Theme.line : (b.hovered || b.activeFocus ? Theme.raised : "transparent")
        border.color: b.activeFocus ? Theme.accent : "transparent"
    }
    ToolTip.visible: hovered && tip.length > 0
    ToolTip.text: tip
    ToolTip.delay: 500
}
