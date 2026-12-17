import QtQuick
import "."

Rectangle {
    property alias text: t.text
    property color tint: Theme.muted
    implicitWidth: t.implicitWidth + 14; implicitHeight: 20; radius: 10
    color: Qt.rgba(tint.r, tint.g, tint.b, 0.14)
    border.color: Qt.rgba(tint.r, tint.g, tint.b, 0.45)
    Text { id: t; anchors.centerIn: parent; color: parent.tint; font.pixelSize: 11; font.weight: Font.Medium }
}
