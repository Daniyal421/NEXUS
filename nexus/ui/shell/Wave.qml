import QtQuick

// Small live waveform (mic while listening, voice while speaking).
Row {
    id: wave

    property real level: 0
    property color color: Theme.textPrimary
    property int bars: 5
    property real maxHeight: 16
    property real t: 0

    spacing: 3
    height: maxHeight

    Timer {
        interval: 33
        running: wave.visible && Theme.motion > 0.5
        repeat: true
        onTriggered: wave.t += 0.033
    }

    Repeater {
        model: wave.bars
        Rectangle {
            required property int index
            readonly property real wobble: 0.55 + 0.45 * Math.abs(Math.sin(wave.t * (5 + index * 1.7) + index * 1.3))
            readonly property real shape: 1 - Math.abs(index - (wave.bars - 1) / 2) / wave.bars
            width: 3
            radius: 1.5
            anchors.verticalCenter: parent.verticalCenter
            height: Math.max(3, wave.maxHeight * Math.min(1, wave.level * 2.6) * wobble * (0.55 + shape * 0.6))
            color: wave.color
            Behavior on height { NumberAnimation { duration: 70 } }
        }
    }
}
