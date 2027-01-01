import QtQuick
import QtQuick.Shapes

// The HUD's core: a neural orb (a sphere of glowing grains with veins and a hot centre, drawn by
// a shader) inside concentric rings. It churns while thinking and swells with the voice; one slow
// arc travels the outer ring and the rings ripple outward with the voice.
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
    property real t: 0                      // the orb's clock: seconds scaled by liveliness
    property real energy: ({ idle: 0.1, listening: 0.45, thinking: 1, speaking: 0.55, approval: 0.3, error: 0.2, offline: 0 })[st]
    Behavior on energy { NumberAnimation { duration: 700; easing.type: Easing.InOutQuad } }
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
            core.t += dt * (0.6 + 0.9 * core.energy);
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

    // ── the neural orb: a GPU shader (shaders/orb.frag) ────────────────────
    ShaderEffect {
        anchors.centerIn: parent
        width: core.rad * 1.8; height: width
        fragmentShader: Qt.resolvedUrl("shaders/orb.frag.qsb")
        blending: true
        property real time: core.t
        property real level: core.level
        property real energy: core.energy
        property real boot: core.boot
        property color tint: core.tint
    }
}
