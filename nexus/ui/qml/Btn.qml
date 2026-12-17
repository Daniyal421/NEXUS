import QtQuick
import QtQuick.Controls
import "."

Button {
    id: b
    property color tint: Theme.accent
    property bool primary: false
    property bool danger: false
    hoverEnabled: true
    padding: 8; leftPadding: 14; rightPadding: 14
    contentItem: Text {
        text: b.text; font.pixelSize: 13; font.weight: Font.Medium
        color: b.primary ? Theme.bg : (b.danger ? Theme.danger : Theme.text)
        horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        opacity: b.enabled ? 1 : 0.4
    }
    background: Rectangle {
        radius: 9
        color: b.primary ? (b.hovered ? Qt.lighter(b.tint, 1.1) : b.tint) : (b.hovered ? Theme.line : Theme.raised)
        border.color: b.activeFocus ? Theme.accent : (b.danger ? Qt.darker(Theme.danger, 1.6) : Theme.line)
    }
}
