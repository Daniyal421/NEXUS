import QtQuick
import "."

// Audio-reactive visualiser. Driven only by real data: microphone level while
// listening, synthesized-speech output level while speaking, token arrival
// while thinking, tool activity while executing.
Item {
    id: orb
    property string assistantState: "idle"
    property real micLevel: 0
    property real ttsLevel: 0
    property bool speech: false
    property real energy: 0          // smoothed 0..1
    property real phase: 0
    property real tokenKick: 0
    readonly property int bars: 64
    property var heights: []
    property color tint: Theme.stateColor(assistantState)
    readonly property bool active: visible && Qt.application.state === Qt.ApplicationActive || visible

    function kick() { tokenKick = Math.min(1, tokenKick + 0.35) }

    Behavior on tint { ColorAnimation { duration: 260 } }

    Timer {
        interval: Theme.reduceMotion ? 66 : (orb.assistantState === "idle" ? 33 : 16)
        running: orb.visible
        repeat: true
        onTriggered: {
            var target = 0
            if (orb.assistantState === "speaking") target = orb.ttsLevel
            else if (orb.assistantState === "listening") target = orb.micLevel * (orb.speech ? 1.0 : 0.55)
            else if (orb.assistantState === "thinking" || orb.assistantState === "processing") target = 0.18 + orb.tokenKick * 0.4
            else if (orb.assistantState === "executing") target = 0.35
            else if (orb.assistantState === "awaiting_approval") target = 0.25 + 0.15 * Math.sin(orb.phase * 3)
            else target = 0.05 + orb.micLevel * 0.15
            var k = target > orb.energy ? 0.45 : 0.12
            orb.energy += (target - orb.energy) * k
            orb.tokenKick *= 0.88
            var speed = orb.assistantState === "thinking" ? 0.05 : orb.assistantState === "executing" ? 0.08 : 0.015 + orb.energy * 0.05
            orb.phase += Theme.reduceMotion ? speed * 0.3 : speed
            var h = orb.heights.length === orb.bars ? orb.heights : new Array(orb.bars).fill(0)
            for (var i = 0; i < orb.bars; i++) {
                var a = i / orb.bars * Math.PI * 2
                var wave = 0.5 + 0.5 * Math.sin(a * 3 + orb.phase * 2.1) * Math.cos(a * 5 - orb.phase * 1.3)
                var jitter = (orb.assistantState === "listening" || orb.assistantState === "speaking") ? Math.random() * 0.5 : 0
                var t = orb.energy * (0.35 + 0.65 * wave) + jitter * orb.energy
                h[i] += (t - h[i]) * 0.35
            }
            orb.heights = h
            canvas.requestPaint()
        }
    }

    Canvas {
        id: canvas
        anchors.fill: parent
        renderTarget: Canvas.FramebufferObject
        renderStrategy: Canvas.Cooperative
        onPaint: {
            var ctx = getContext("2d")
            var w = width, hgt = height, cx = w / 2, cy = hgt / 2
            var R = Math.min(w, hgt) * 0.29
            ctx.reset()
            var c = orb.tint
            function rgba(a) { return Qt.rgba(c.r, c.g, c.b, a) }

            // glow
            var g = ctx.createRadialGradient(cx, cy, R * 0.2, cx, cy, R * (1.7 + orb.energy * 0.5))
            g.addColorStop(0, rgba(0.30 + orb.energy * 0.35))
            g.addColorStop(0.55, rgba(0.07 + orb.energy * 0.1))
            g.addColorStop(1, rgba(0))
            ctx.fillStyle = g
            ctx.fillRect(0, 0, w, hgt)

            // radial bars
            ctx.lineCap = "round"
            ctx.lineWidth = Math.max(2, R * 0.045)
            for (var i = 0; i < orb.bars; i++) {
                var a = i / orb.bars * Math.PI * 2 - Math.PI / 2
                var len = R * (0.05 + orb.heights[i] * 0.75 || 0.05)
                var r0 = R * 1.08
                ctx.strokeStyle = rgba(0.35 + 0.65 * Math.min(1, orb.heights[i] * 1.6 || 0))
                ctx.beginPath()
                ctx.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0)
                ctx.lineTo(cx + Math.cos(a) * (r0 + len), cy + Math.sin(a) * (r0 + len))
                ctx.stroke()
            }

            // core
            var pulse = 1 + orb.energy * 0.12 + (orb.assistantState === "idle" ? 0.03 * Math.sin(orb.phase * 2) : 0)
            var core = ctx.createRadialGradient(cx - R * 0.25, cy - R * 0.3, R * 0.1, cx, cy, R * pulse)
            core.addColorStop(0, Qt.lighter(c, 1.6))
            core.addColorStop(0.6, rgba(0.85))
            core.addColorStop(1, Qt.darker(c, 2.2))
            ctx.fillStyle = core
            ctx.beginPath(); ctx.arc(cx, cy, R * pulse, 0, Math.PI * 2); ctx.fill()

            // thinking / executing rings
            if (orb.assistantState === "thinking" || orb.assistantState === "processing" || orb.assistantState === "executing") {
                ctx.lineWidth = 3
                ctx.strokeStyle = rgba(0.9)
                var segs = orb.assistantState === "executing" ? 3 : 1
                for (var s = 0; s < segs; s++) {
                    var start = orb.phase * (orb.assistantState === "executing" ? 2.4 : 1.6) + s * Math.PI * 2 / segs
                    ctx.beginPath(); ctx.arc(cx, cy, R * 1.0, start, start + (segs > 1 ? 0.9 : 1.6)); ctx.stroke()
                }
            }
        }
    }
}
