import QtQuick
import QtQuick.Shapes

// The HUD's core: rings turning at different speeds around a glowing centre. It idles slowly,
// listens with a pulse, spins up while thinking, and the radial bars move with the voice.
// One per-frame clock drives everything, so it costs a handful of property updates a frame.
Item {
    id: core

    property real boot: 1                   // 0..1, rings draw in during the start-up sequence
    readonly property string st: !Backend.online ? "offline"
        : Backend.approval !== null ? "approval"
        : Backend.state === "error" ? "error"
        : Backend.speaking ? "speaking"
        : Backend.listening ? "listening"
        : Backend.working ? "thinking" : "idle"
    readonly property color tint: st === "error" || st === "offline" ? Theme.red
        : st === "approval" ? Theme.amber : Theme.accent
    readonly property real speed: ({ idle: 1, listening: 1.8, thinking: 4.2, speaking: 1.5, approval: 0.6, error: 0.4, offline: 0.2 })[st]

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

    // ── glow behind everything ─────────────────────────────────────────────
    Shape {
        anchors.centerIn: parent
        width: core.rad * 1.4; height: width
        opacity: (0.35 + 0.25 * core.breath + 0.4 * core.level) * core.boot
        ShapePath {
            strokeColor: "transparent"
            fillGradient: RadialGradient {
                centerX: core.rad * 0.7; centerY: core.rad * 0.7; centerRadius: core.rad * 0.7
                focalX: centerX; focalY: centerY
                GradientStop { position: 0; color: Theme.alpha(core.tint, 0.55) }
                GradientStop { position: 0.35; color: Theme.alpha(core.tint, 0.16) }
                GradientStop { position: 1; color: "transparent" }
            }
            PathAngleArc { centerX: core.rad * 0.7; centerY: core.rad * 0.7; radiusX: core.rad * 0.7; radiusY: core.rad * 0.7; startAngle: 0; sweepAngle: 360 }
        }
    }

    // ── outer hairline + tick ring ─────────────────────────────────────────
    Rectangle {
        anchors.centerIn: parent
        width: core.rad * 2 - 2; height: width; radius: width / 2
        color: "transparent"
        border.width: 1
        border.color: Theme.alpha(core.tint, 0.18)
        scale: 0.85 + 0.15 * core.boot
        opacity: core.boot
    }
    Item {
        anchors.centerIn: parent
        width: core.rad * 2; height: width
        rotation: core.phase * 0.15
        opacity: core.boot
        Repeater {
            model: 120
            Rectangle {
                required property int index
                readonly property bool major: index % 10 === 0
                x: core.rad - width / 2
                y: 6
                width: major ? 2 : 1
                height: major ? 14 : 6
                color: Theme.alpha(core.tint, major ? 0.8 : 0.35)
                transform: Rotation { origin.x: width / 2; origin.y: core.rad - 6; angle: index * 3 }
                visible: index / 120 <= core.boot
            }
        }
    }

    // ── segmented ring A (three long arcs) ─────────────────────────────────
    Shape {
        anchors.centerIn: parent
        width: core.rad * 2; height: width
        rotation: core.phase * 0.6
        preferredRendererType: Shape.CurveRenderer
        opacity: core.boot
        ShapePath {
            strokeColor: Theme.alpha(core.tint, 0.85)
            strokeWidth: 5
            fillColor: "transparent"
            capStyle: ShapePath.FlatCap
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad * 0.84; radiusY: core.rad * 0.84; startAngle: 8; sweepAngle: 84 * core.boot }
        }
        ShapePath {
            strokeColor: Theme.alpha(core.tint, 0.85)
            strokeWidth: 5
            fillColor: "transparent"
            capStyle: ShapePath.FlatCap
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad * 0.84; radiusY: core.rad * 0.84; startAngle: 128; sweepAngle: 84 * core.boot }
        }
        ShapePath {
            strokeColor: Theme.alpha(core.tint, 0.85)
            strokeWidth: 5
            fillColor: "transparent"
            capStyle: ShapePath.FlatCap
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad * 0.84; radiusY: core.rad * 0.84; startAngle: 248; sweepAngle: 84 * core.boot }
        }
    }

    // ── dashed ring B (counter-rotating) ───────────────────────────────────
    Shape {
        anchors.centerIn: parent
        width: core.rad * 2; height: width
        rotation: -core.phase * 1.1
        preferredRendererType: Shape.CurveRenderer
        opacity: core.boot * 0.9
        ShapePath {
            strokeColor: Theme.alpha(core.tint, 0.55)
            strokeWidth: 9
            fillColor: "transparent"
            strokeStyle: ShapePath.DashLine
            dashPattern: [1.2, 2.4]
            capStyle: ShapePath.FlatCap
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad * 0.74; radiusY: core.rad * 0.74; startAngle: 0; sweepAngle: 360 * core.boot }
        }
    }

    // ── thin data ring with two bright markers ─────────────────────────────
    Shape {
        anchors.centerIn: parent
        width: core.rad * 2; height: width
        rotation: core.phase * 2.2
        preferredRendererType: Shape.CurveRenderer
        opacity: core.boot
        ShapePath {
            strokeColor: Theme.alpha(core.tint, 0.3)
            strokeWidth: 1
            fillColor: "transparent"
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad * 0.66; radiusY: core.rad * 0.66; startAngle: 0; sweepAngle: 360 }
        }
        ShapePath {
            strokeColor: core.tint
            strokeWidth: 3
            fillColor: "transparent"
            capStyle: ShapePath.FlatCap
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad * 0.66; radiusY: core.rad * 0.66; startAngle: 0; sweepAngle: 18 }
        }
        ShapePath {
            strokeColor: core.tint
            strokeWidth: 3
            fillColor: "transparent"
            capStyle: ShapePath.FlatCap
            PathAngleArc { centerX: core.rad; centerY: core.rad; radiusX: core.rad * 0.66; radiusY: core.rad * 0.66; startAngle: 180; sweepAngle: 18 }
        }
    }

    // ── voice bars ─────────────────────────────────────────────────────────
    Item {
        anchors.centerIn: parent
        width: core.rad * 2; height: width
        opacity: core.boot
        Repeater {
            model: 72
            Rectangle {
                required property int index
                readonly property real wob: Math.abs(Math.sin(index * 0.93 + core.wave * 0.11)) * 0.65
                                           + Math.abs(Math.sin(index * 0.37 - core.wave * 0.07)) * 0.35
                width: 3
                height: 3 + core.rad * 0.17 * core.waveLevel * wob
                radius: 1
                x: core.rad - width / 2
                y: core.rad - core.rad * 0.6
                color: core.tint
                opacity: 0.35 + 0.6 * core.waveLevel * wob
                transform: Rotation { origin.x: 1.5; origin.y: core.rad * 0.6; angle: index * 5 }
            }
        }
    }

    // ── inner ring + core ──────────────────────────────────────────────────
    Rectangle {
        anchors.centerIn: parent
        width: core.rad * 0.92; height: width; radius: width / 2
        color: "transparent"
        border.width: 2
        border.color: Theme.alpha(core.tint, 0.7)
        scale: core.boot
        Rectangle {
            anchors.centerIn: parent
            width: parent.width - 14; height: width; radius: width / 2
            color: "transparent"
            border.width: 1
            border.color: Theme.alpha(core.tint, 0.25)
        }
    }
    Shape {
        anchors.centerIn: parent
        width: core.rad * 0.74; height: width
        scale: (0.92 + 0.06 * core.breath + 0.12 * core.level) * core.boot
        ShapePath {
            strokeColor: "transparent"
            fillGradient: RadialGradient {
                centerX: core.rad * 0.37; centerY: core.rad * 0.37; centerRadius: core.rad * 0.37
                focalX: centerX; focalY: centerY
                GradientStop { position: 0; color: Qt.tint("#ffffff", Theme.alpha(core.tint, 0.25)) }
                GradientStop { position: 0.22; color: Theme.alpha(core.tint, 0.95) }
                GradientStop { position: 0.62; color: Theme.alpha(core.tint, 0.28) }
                GradientStop { position: 1; color: "transparent" }
            }
            PathAngleArc { centerX: core.rad * 0.37; centerY: core.rad * 0.37; radiusX: core.rad * 0.37; radiusY: core.rad * 0.37; startAngle: 0; sweepAngle: 360 }
        }
    }
    Text {
        anchors.centerIn: parent
        text: Backend.name.toUpperCase()
        color: "#ffffff"
        opacity: 0.92 * core.boot
        font.family: Theme.font
        font.pixelSize: Math.max(12, core.rad * 0.085)
        font.weight: Font.Black
        font.letterSpacing: Theme.wide * 1.6
        style: Text.Outline
        styleColor: Theme.alpha(core.tint, 0.6)
    }
}
