import QtQuick

// A HUD panel: a pane of liquid glass with an optional title row.
Glass {
    id: frame

    property string title: ""
    property string tag: ""                 // secondary text at the right of the title row
    property color line: Theme.glassEdge
    property bool pulse: false              // kept for callers
    property int pad: 16
    default property alias content: body.data
    readonly property int headerH: title !== "" ? 36 : 0
    edge: line

    Item {
        visible: frame.title !== ""
        x: frame.pad + 2
        y: 13
        width: parent.width - frame.pad * 2 - 4
        height: frame.headerH - 13
        Text {
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: frame.title
            color: Theme.textPrimary
            font.family: Theme.font; font.pixelSize: 14; font.weight: Font.DemiBold; font.letterSpacing: -0.15
        }
        Text {
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: frame.tag
            color: Qt.rgba(1, 1, 1, 0.5)
            font.family: Theme.font; font.pixelSize: 12; font.weight: Font.Medium
            font.features: { "tnum": 1 }
        }
    }

    Item {
        id: body
        x: frame.pad
        y: frame.headerH + (frame.title !== "" ? 8 : frame.pad)
        width: parent.width - frame.pad * 2
        height: parent.height - y - frame.pad
    }
}
