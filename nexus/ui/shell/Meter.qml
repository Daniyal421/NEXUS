import QtQuick

// One line of the System panel: label, a thin bar, the value, and a quiet detail underneath.
Item {
    id: m
    property string label: ""
    property real value: 0                  // 0..1; < 0 hides the bar
    property string text: "–"
    property string detail: ""
    property color tint: value > 0.9 ? Theme.red : value > 0.75 ? Theme.amber : Theme.accent
    implicitHeight: 52

    Text {
        id: lab
        anchors.left: parent.left
        y: 0
        text: m.label
        color: Theme.textSecondary
        font.family: Theme.font; font.pixelSize: 12
    }
    Text {
        anchors.right: parent.right
        anchors.baseline: lab.baseline
        text: m.text
        color: Theme.textPrimary
        font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Medium
        font.features: { "tnum": 1 }
    }
    Rectangle {
        id: track
        y: 24
        width: parent.width; height: 3; radius: 1.5
        color: Theme.alpha(Theme.textPrimary, 0.07)
        visible: m.value >= 0
        Rectangle {
            width: Math.max(height, parent.width * Math.min(1, Math.max(0, m.value)))
            height: parent.height; radius: parent.radius
            color: m.tint
        }
    }
    Text {
        y: 33
        text: m.detail
        color: Theme.textTertiary
        font.family: Theme.font; font.pixelSize: 11
        font.features: { "tnum": 1 }
    }
}
