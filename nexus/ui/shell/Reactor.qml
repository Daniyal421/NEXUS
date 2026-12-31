import QtQuick
import QtQuick.Shapes

// The HUD's core. Deliberately quiet: a hairline ring with one slow arc (faster while thinking),
// a ring of short marks that only grow with sound (a dotted circle when silent), and a soft centre.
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

    // ── hairline ring + one travelling arc ─────────────────────────────────
    Shape {
        anchors.fill: parent
        opacity: core.boot
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: Theme.alpha(Theme.textPrimary, 0.10)
            strokeWidth: 1
            fillColor: "transparent"
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad - 1; radiusY: core.rad - 1; startAngle: 0; sweepAngle: 360 }
        }
    }
    Shape {
        anchors.fill: parent
        opacity: core.boot
        rotation: core.phase * 0.5
        preferredRendererType: Shape.CurveRenderer
        ShapePath {
            strokeColor: core.tint
            strokeWidth: 2
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad - 1; radiusY: core.rad - 1; startAngle: -90; sweepAngle: 64 * core.boot }
        }
    }

    // ── the voice ring: marks that grow with sound ─────────────────────────
    Item {
        anchors.fill: parent
        opacity: core.boot
        Repeater {
            model: 64
            Rectangle {
                required property int index
                readonly property real wob: Math.abs(Math.sin(index * 0.93 + core.wave * 0.11)) * 0.65
                                           + Math.abs(Math.sin(index * 0.37 - core.wave * 0.07)) * 0.35
                width: 2
                height: 2 + core.rad * 0.16 * core.waveLevel * wob
                radius: 1
                x: core.rad - 1
                y: core.rad * 0.22 - height
                color: core.tint
                opacity: 0.28 + 0.6 * core.waveLevel * wob
                transform: Rotation { origin.x: 1; origin.y: core.rad * 0.78 + height; angle: index * 5.625 }
            }
        }
    }

    // ── centre ─────────────────────────────────────────────────────────────
    Shape {
        anchors.centerIn: parent
        width: core.rad * 1.1; height: width
        opacity: core.boot
        scale: 0.94 + 0.03 * core.breath + 0.08 * core.level
        ShapePath {
            strokeColor: Theme.alpha(core.tint, 0.35)
            strokeWidth: 1
            fillGradient: RadialGradient {
                centerX: core.rad * 0.55; centerY: core.rad * 0.55; centerRadius: core.rad * 0.55
                focalX: centerX; focalY: centerY
                GradientStop { position: 0; color: Theme.alpha(core.tint, 0.42) }
                GradientStop { position: 0.6; color: Theme.alpha(core.tint, 0.12) }
                GradientStop { position: 1; color: Theme.alpha(core.tint, 0.02) }
            }
            PathAngleArc { centerX: core.rad * 0.55; centerY: core.rad * 0.55; radiusX: core.rad * 0.55 - 1; radiusY: core.rad * 0.55 - 1; startAngle: 0; sweepAngle: 360 }
        }
    }
}
