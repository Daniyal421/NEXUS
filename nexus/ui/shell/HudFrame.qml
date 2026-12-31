import QtQuick

// A HUD panel: a quiet translucent surface with a hairline border and an optional title row.
Item {
    id: frame

    property string title: ""
    property string tag: ""                 // secondary text at the right of the title row
    property color line: Theme.alpha(Theme.textPrimary, 0.08)
    property bool pulse: false              // kept for callers; attention is shown by the border colour
    property int pad: 16
    default property alias content: body.data
    readonly property int headerH: title !== "" ? 34 : 0

    Rectangle {
        anchors.fill: parent
        radius: Theme.rL
        color: Theme.hudPanel
        border.width: 1
        border.color: frame.line
    }

    Item {
        visible: frame.title !== ""
        x: frame.pad
        y: 12
        width: parent.width - frame.pad * 2
        height: frame.headerH - 12
        Text {
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: frame.title
            color: Theme.textPrimary
            font.family: Theme.font; font.pixelSize: 13; font.weight: Font.DemiBold
        }
        Text {
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: frame.tag
            color: Theme.textTertiary
            font.family: Theme.font; font.pixelSize: 12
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
