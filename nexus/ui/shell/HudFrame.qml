import QtQuick
import QtQuick.Shapes

// A HUD panel: dark translucent body, hairline rim, bright corner brackets, a spaced header.
Item {
    id: frame

    property string title: ""
    property string tag: ""                 // small label at the right end of the header
    property color line: Theme.hudLine
    property bool pulse: false              // brackets breathe (attention)
    property int pad: 12
    default property alias content: body.data
    readonly property int headerH: title !== "" ? 30 : 0

    Rectangle {
        anchors.fill: parent
        color: Theme.hudPanel
        border.width: 1
        border.color: Theme.alpha(frame.line, 0.22)
    }

    Shape {
        id: brackets
        anchors.fill: parent
        preferredRendererType: Shape.CurveRenderer
        opacity: frame.pulse ? 0.55 + 0.45 * Math.abs(Math.sin(pulseClock.t)) : 1
        readonly property real k: 14
        ShapePath {
            strokeColor: frame.line
            strokeWidth: 2
            fillColor: "transparent"
            capStyle: ShapePath.FlatCap
            joinStyle: ShapePath.MiterJoin
            startX: 0; startY: brackets.k
            PathLine { x: 0; y: 0 }
            PathLine { x: brackets.k; y: 0 }
            PathMove { x: frame.width - brackets.k; y: 0 }
            PathLine { x: frame.width; y: 0 }
            PathLine { x: frame.width; y: brackets.k }
            PathMove { x: frame.width; y: frame.height - brackets.k }
            PathLine { x: frame.width; y: frame.height }
            PathLine { x: frame.width - brackets.k; y: frame.height }
            PathMove { x: brackets.k; y: frame.height }
            PathLine { x: 0; y: frame.height }
            PathLine { x: 0; y: frame.height - brackets.k }
        }
    }
    QtObject {
        id: pulseClock
        property real t: 0
        NumberAnimation on t { running: frame.pulse && frame.visible; from: 0; to: Math.PI; duration: 1400; loops: Animation.Infinite }
    }

    Item {
        visible: frame.title !== ""
        x: frame.pad
        width: parent.width - frame.pad * 2
        height: frame.headerH

        Rectangle {
            id: pip
            width: 6; height: 6
            color: frame.line
            anchors.verticalCenter: parent.verticalCenter
        }
        Text {
            anchors.left: pip.right
            anchors.leftMargin: 9
            anchors.verticalCenter: parent.verticalCenter
            text: frame.title.toUpperCase()
            color: Theme.hudText
            font.family: Theme.font
            font.pixelSize: 11
            font.weight: Font.Bold
            font.letterSpacing: Theme.wide
        }
        Row {
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 8
            Text {
                text: frame.tag
                color: Theme.hudDim
                font.family: Theme.font
                font.pixelSize: 10
                font.letterSpacing: 1.6
                anchors.verticalCenter: parent.verticalCenter
            }
            Repeater {
                model: 3
                Rectangle {
                    required property int index
                    width: 3; height: 8
                    color: Theme.alpha(frame.line, 0.35 + index * 0.25)
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
        }
        Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width
            height: 1
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Theme.alpha(frame.line, 0.6) }
                GradientStop { position: 1; color: Theme.alpha(frame.line, 0.04) }
            }
        }
    }

    Item {
        id: body
        anchors.fill: parent
        anchors.margins: frame.pad
        anchors.topMargin: frame.headerH + 8
    }
}
