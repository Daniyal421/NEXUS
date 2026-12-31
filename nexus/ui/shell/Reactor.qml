import QtQuick
import QtQuick.Shapes

// The HUD's core: a glass orb inside concentric rings. One slow arc travels the outer ring
// (faster while thinking) and the rings ripple outward with the voice.
Item {
    id: core

    property real boot: 1                   // 0..1, rings draw in during the start-up sequence
    readonly property string st: !Backend.online ? "offline"
        : Backend.approval !== null ? "approval"
        : Backend.state === "error" ? "error"
        : Backend.speaking ? "speaking"
        : Backend.listening ? "listening"
        : Backend.working ? "thinking" : "idle"
    readonly property color tint: st === "error" ? Theme.red : st === "offline" ? Theme.textTertiary
        : st === "approval" ? Theme.amber : Theme.accent
    readonly property real speed: ({ idle: 0.6, listening: 1.2, thinking: 3.6, speaking: 1.0, approval: 0.5, error: 0.3, offline: 0.1 })[st]

    property real phase: 0                  // degrees, advances with speed
    property real level: 0                  // smoothed voice level
    property real breath: 0                 // 0..1 slow pulse
    // the voice bars follow this instead of phase: it steps at 30 Hz and stops while there is no
    // sound, so ~170 bars don't recompute on every frame of a 144 Hz screen
    property real wave: 0
    property real waveLevel: 0
    property real _acc: 0
    readonly property real rad: Math.min(width, height) / 2

    implicitWidth: 560
    implicitHeight: 560

    // A timer, not FrameAnimation: on a 144 Hz screen every frame redraws the whole fullscreen
    // window. 60 Hz while something is happening and 30 Hz at rest look the same for slow rings.
    property double _last: 0
    Timer {
        running: core.visible
        repeat: true
        interval: core.st === "idle" || core.st === "offline" ? 33 : 16
        onTriggered: {
            const t = Date.now();
            const dt = Math.min(core._last ? (t - core._last) / 1000 : 0.016, 0.05) * Theme.motion;
            core._last = t;
            core.phase = (core.phase + dt * 12 * core.speed) % 36000;
            const target = core.st === "speaking" ? Backend.ttsLevel : core.st === "listening" ? Math.max(Backend.micLevel * 1.6, Backend.speech ? 0.35 : 0) : 0;
            core.level += (Math.min(1, target) - core.level) * 0.22;
            core.breath = 0.5 + 0.5 * Math.sin(core.phase * 0.02 * (core.st === "listening" ? 3 : 1));
            core._acc += dt;
            if (core._acc >= 0.033) {
                core._acc = 0;
                if (core.level > 0.01 || core.waveLevel > 0.01) {
                    core.wave = core.phase;
                    core.waveLevel = core.level < 0.01 ? 0 : core.level;
                }
            }
        }
    }

    // ── outer ring + one travelling arc ────────────────────────────────────
    Rectangle {
        anchors.fill: parent
        radius: width / 2
        color: "transparent"
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.14 * core.boot)
    }
    Shape {
        anchors.fill: parent
        opacity: core.boot
        rotation: core.phase * 0.5
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: core.tint
            strokeWidth: 2.5
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad - 1; radiusY: core.rad - 1; startAngle: -90; sweepAngle: 70 * core.boot }
        }
    }

    // ── concentric rings that ripple with the voice ────────────────────────
    Repeater {
        model: 3
        Rectangle {
            required property int index
            readonly property real base: 0.86 - index * 0.1
            readonly property real swell: core.waveLevel * (0.05 + index * 0.025)
                * (0.6 + 0.4 * Math.sin(core.wave * 0.05 - index * 1.3))
            anchors.centerIn: parent
            width: core.rad * 2 * (base + swell + 0.008 * core.breath)
            height: width
            radius: width / 2
            color: "transparent"
            border.width: 1
            border.color: index === 0 ? Qt.rgba(1, 1, 1, 0.10 + 0.25 * core.waveLevel) : Theme.alpha(core.tint, 0.16 + 0.4 * core.waveLevel - index * 0.03)
            opacity: core.boot
        }
    }

    // ── the glass orb ──────────────────────────────────────────────────────
    Item {
        id: orb
        anchors.centerIn: parent
        width: core.rad * 1.1; height: width
        opacity: core.boot
        scale: 0.95 + 0.025 * core.breath + 0.07 * core.level
        readonly property real o: width / 2

        Shape {                                  // body: accent light pooled at the bottom
            anchors.fill: parent
            ShapePath {
                strokeColor: "transparent"
                fillGradient: RadialGradient {
                    centerX: orb.o; centerY: orb.o * 1.35; centerRadius: orb.o * 1.15
                    focalX: orb.o; focalY: orb.o * 1.5
                    GradientStop { position: 0; color: Theme.alpha(Qt.lighter(core.tint, 1.3), 0.75) }
                    GradientStop { position: 0.55; color: Theme.alpha(core.tint, 0.32) }
                    GradientStop { position: 1; color: Theme.alpha(core.tint, 0.08) }
                }
                PathAngleArc { centerX: orb.o; centerY: orb.o; radiusX: orb.o; radiusY: orb.o; startAngle: 0; sweepAngle: 360 }
            }
        }
        Rectangle {                              // rim
            anchors.fill: parent
            radius: width / 2
            color: "transparent"
            border.width: 1
            border.color: Qt.rgba(1, 1, 1, 0.32)
        }
        Shape {                                  // specular highlight: a soft crescent of light at the top
            anchors.fill: parent
            ShapePath {
                strokeColor: "transparent"
                fillGradient: LinearGradient {
                    x1: 0; y1: orb.o * 0.06; x2: 0; y2: orb.o * 0.62
                    GradientStop { position: 0; color: Qt.rgba(1, 1, 1, 0.34) }
                    GradientStop { position: 1; color: Qt.rgba(1, 1, 1, 0) }
                }
                PathAngleArc { centerX: orb.o; centerY: orb.o * 0.42; radiusX: orb.o * 0.66; radiusY: orb.o * 0.36; startAngle: 0; sweepAngle: 360 }
            }
        }
        Rectangle {                              // inner rim light on the lower edge
            anchors.fill: parent
            anchors.margins: 3
            radius: width / 2
            color: "transparent"
            border.width: 1.5
            border.color: Theme.alpha(Qt.lighter(core.tint, 1.5), 0.25)
        }
    }
}
