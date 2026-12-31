import QtQuick

// Small rounded label: tool steps, tags, suggestions. Clickable when it has a handler.
Rectangle {
    id: chip
    property string text: ""
    property string icon: ""
    property color tint: Theme.textSecondary
    property bool accent: false
    property bool clickable: false
    signal clicked()
    implicitHeight: 24
    implicitWidth: row.implicitWidth + 18
    radius: height / 2
    color: accent ? Theme.alpha(Theme.accent, area.containsMouse ? 0.24 : 0.14)
                  : (area.containsMouse ? Theme.glassHover : Theme.glass)
    border.width: 1
    border.color: accent ? Theme.alpha(Theme.accent, 0.3) : Theme.glassRim
    Behavior on color { ColorAnimation { duration: Theme.fast } }
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 5
        Text { visible: chip.icon !== ""; text: chip.icon; color: chip.accent ? Theme.accent : chip.tint; font.family: Theme.font; font.pixelSize: 10; anchors.verticalCenter: parent.verticalCenter }
        Text { text: chip.text; color: chip.accent ? Theme.textPrimary : chip.tint; font.family: Theme.font; font.pixelSize: 11; anchors.verticalCenter: parent.verticalCenter }
    }
    MouseArea {
        id: area
        anchors.fill: parent
        enabled: chip.clickable
        hoverEnabled: chip.clickable
        cursorShape: chip.clickable ? Qt.PointingHandCursor : Qt.ArrowCursor
        onClicked: chip.clicked()
    }
}
