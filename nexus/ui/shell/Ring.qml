import QtQuick
import QtQuick.Shapes

// A circular gauge: a glassy track, the value as a rounded arc, the number in the middle and a
// label underneath.
Item {
    id: r
    property string label: ""
    property real value: 0                  // 0..1; < 0 draws only the track
    property string text: "–"
    property string detail: ""
    property color tint: value > 0.9 ? Theme.red : value > 0.75 ? Theme.amber : Theme.accent
    property real size: 76
    implicitWidth: size
    implicitHeight: size + 40

    Item {
        id: dial
        width: r.size; height: r.size
        anchors.horizontalCenter: parent.horizontalCenter
        readonly property real c: width / 2
        readonly property real rr: c - 4

        Rectangle {                              // the glass disc behind
            anchors.fill: parent
            radius: width / 2
            gradient: Gradient {
                GradientStop { position: 0; color: Qt.rgba(1, 1, 1, 0.10) }
                GradientStop { position: 1; color: Qt.rgba(1, 1, 1, 0.02) }
            }
            border.width: 1
            border.color: Qt.rgba(1, 1, 1, 0.12)
        }
        Shape {
            anchors.fill: parent
            preferredRendererType: Shape.CurveRenderer
            ShapePath {
                strokeColor: Qt.rgba(1, 1, 1, 0.08)
                strokeWidth: 5
                fillColor: "transparent"
                PathAngleArc { centerX: dial.c; centerY: dial.c; radiusX: dial.rr - 4; radiusY: dial.rr - 4; startAngle: 0; sweepAngle: 360 }
            }
            ShapePath {
                strokeColor: r.value >= 0 ? r.tint : "transparent"
                strokeWidth: 5
                fillColor: "transparent"
                capStyle: ShapePath.RoundCap
                PathAngleArc { centerX: dial.c; centerY: dial.c; radiusX: dial.rr - 4; radiusY: dial.rr - 4; startAngle: -90; sweepAngle: 360 * Math.max(0.005, Math.min(1, r.value)) }
            }
        }
        Text {
            anchors.centerIn: parent
            text: r.text
            color: Theme.textPrimary
            font.family: Theme.font; font.pixelSize: r.text.length > 4 ? 12 : 17; font.weight: Font.DemiBold; font.letterSpacing: -0.4
            font.features: { "tnum": 1 }
        }
    }
    Text {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: dial.bottom
        anchors.topMargin: 8
        text: r.label
        color: Theme.textPrimary
        opacity: 0.85
        font.family: Theme.font; font.pixelSize: 12; font.weight: Font.Medium
    }
    Text {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: dial.bottom
        anchors.topMargin: 25
        width: r.width + 16
        horizontalAlignment: Text.AlignHCenter
        elide: Text.ElideRight
        text: r.detail
        color: Qt.rgba(1, 1, 1, 0.5)
        font.family: Theme.font; font.pixelSize: 11; font.weight: Font.Medium
        font.features: { "tnum": 1 }
    }
}
