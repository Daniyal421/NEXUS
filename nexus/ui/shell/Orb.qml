import QtQuick
import Quickshell

// NEXUS's presence dot. Breathes while waiting for the wake word, swells with
// your voice while listening, orbits while thinking, greys out when offline.
Item {
    id: orb

    property real size: 14
    implicitWidth: size + 8
    implicitHeight: size + 8

    readonly property bool offline: !Backend.online
    readonly property bool voiceOff: Backend.online && !Backend.voiceRunning && !Backend.working && !Backend.speaking
    readonly property bool thinking: Backend.working && !Backend.listening && !Backend.speaking
    readonly property real level: Backend.listening ? Backend.micLevel : (Backend.speaking ? Backend.ttsLevel : 0)

    // false while its window is hidden: a running animation anywhere makes every shown
    // NEXUS window redraw at the monitor's refresh rate
    property bool live: QsWindow.window ? QsWindow.window.visible : false
    property real breath: 0
    // Only while it can be seen: a running animation keeps the window redrawing at the
    // monitor's refresh rate. A standalone animation (not "SequentialAnimation on breath":
    // that form kept ticking after `running` turned false, ~6% CPU with nothing on screen).
    SequentialAnimation {
        running: orb.live && orb.visible && !orb.offline && !orb.voiceOff && !Backend.working && !Backend.listening && Theme.motion > 0.5
        loops: Animation.Infinite
        onRunningChanged: if (!running) orb.breath = 0
        NumberAnimation { target: orb; property: "breath"; from: 0; to: 1; duration: 1800; easing.type: Easing.InOutSine }
        NumberAnimation { target: orb; property: "breath"; from: 1; to: 0; duration: 1800; easing.type: Easing.InOutSine }
    }

    // soft halo
    Rectangle {
        anchors.centerIn: parent
        width: orb.size * (1.35 + orb.level * 0.9 + orb.breath * 0.25)
        height: width
        radius: width / 2
        color: Backend.approval ? Theme.yellow : Theme.accent
        opacity: orb.offline || orb.voiceOff ? 0 : 0.16 + orb.level * 0.3 + orb.breath * 0.1
        Behavior on width { NumberAnimation { duration: 90 } }
    }

    // core
    Rectangle {
        id: core
        anchors.centerIn: parent
        width: orb.size * (0.86 + orb.breath * 0.1 + orb.level * 0.35)
        height: width
        radius: width / 2
        visible: !orb.offline && !orb.voiceOff
        gradient: Gradient {
            orientation: Gradient.Vertical
            GradientStop { position: 0; color: Backend.approval ? "#ffe066" : Theme.accentSoft }
            GradientStop { position: 1; color: Backend.approval ? Theme.yellow : Theme.accent }
        }
        Behavior on width { NumberAnimation { duration: 90 } }
    }

    // orbiting arc while thinking / acting
    Canvas {
        id: arc
        anchors.centerIn: parent
        width: orb.size + 8
        height: width
        visible: orb.thinking && !Backend.approval
        onVisibleChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d");
            ctx.reset();
            ctx.lineWidth = 2;
            ctx.lineCap = "round";
            ctx.strokeStyle = Theme.accentSoft;
            ctx.beginPath();
            ctx.arc(width / 2, height / 2, width / 2 - 1.5, 0, Math.PI * 0.6);
            ctx.stroke();
        }
        RotationAnimation on rotation {
            running: arc.visible && orb.live
            from: 0; to: 360
            duration: 900
            loops: Animation.Infinite
        }
    }

    // offline: hollow ring; voice off: muted mic
    Rectangle {
        anchors.centerIn: parent
        visible: orb.offline
        width: orb.size; height: width; radius: width / 2
        color: "transparent"
        border.width: 1.5
        border.color: Theme.textTertiary
    }
    Text {
        anchors.centerIn: parent
        visible: orb.voiceOff
        text: Theme.iMicOff
        font.family: Theme.font
        font.pixelSize: orb.size
        color: Theme.textSecondary
    }
}
