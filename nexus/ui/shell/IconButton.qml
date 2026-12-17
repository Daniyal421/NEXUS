import QtQuick

Rectangle {
    id: btn

    property string icon: ""
    property string text: ""
    property color tint: Theme.textPrimary
    property color fill: Theme.module
    property color fillHover: Theme.moduleHover
    property int size: 28
    property string tip: ""
    signal clicked()

    implicitHeight: size
    implicitWidth: text === "" ? size : row.implicitWidth + 24
    radius: height / 2
    color: area.pressed ? Theme.moduleActive : (area.containsMouse ? fillHover : fill)
    Behavior on color { ColorAnimation { duration: Theme.fast } }

    Row {
        id: row
        anchors.centerIn: parent
        spacing: 6
        Text {
            visible: btn.icon !== ""
            anchors.verticalCenter: parent.verticalCenter
            text: btn.icon
            color: btn.tint
            font.family: Theme.font
            font.pixelSize: Math.round(btn.size * 0.42)
        }
        Text {
            visible: btn.text !== ""
            anchors.verticalCenter: parent.verticalCenter
            text: btn.text
            color: btn.tint
            font.family: Theme.font
            font.pixelSize: 12
            font.weight: Font.DemiBold
        }
    }

    MouseArea {
        id: area
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: btn.clicked()
    }
}
