import QtQuick
import QtQuick.Layouts
import QtQuick.Shapes

// The fullscreen HUD. Left: systems and the conversation. Centre: the core, what NEXUS is doing,
// timers and controls. Right: agents, memory, phone, commands, status and settings.
Item {
    id: hud

    property bool interactive: true         // false: summoned by voice, see-through to clicks
    property real boot: 1                   // 0..1 start-up sequence progress
    property bool booting: false
    property int page: 0
    signal closeRequested()

    readonly property var tabs: [["Agents", "agent"], ["Memory", "memory"], ["Phone", "phone"],
                                 ["Commands", "commands"], ["Status", "activity"], ["Settings", "settings"]]
    function show(name) {
        if (name === "chat" || name === "") { chat.focusInput(); return; }
        const i = tabs.map(t => t[1]).indexOf(name);
        if (i >= 0) page = i;
    }
    function prefill(text) { chat.setInput(text); chat.focusInput(); }
    function focusChat() { chat.focusInput(); }

    readonly property var sys: Backend.sys || ({})
    readonly property real m: Math.max(18, width * 0.0146)          // outer margin
    readonly property real colW: Math.min(560, (width - m * 2) * 0.27)
    property date now: new Date()
    Timer { interval: 1000; running: hud.visible; repeat: true; triggeredOnStart: true; onTriggered: hud.now = new Date() }

    function pad2(n) { return n < 10 ? "0" + n : "" + n; }
    function fmtRate(kbs) { return kbs >= 1024 ? (kbs / 1024).toFixed(1) + "M" : Math.round(kbs) + "K"; }
    function fmtUptime(s) {
        if (!s) return "--";
        const h = Math.floor(s / 3600), mi = Math.floor((s % 3600) / 60);
        return h > 0 ? h + "H " + pad2(mi) + "M" : mi + "M";
    }

    // ── backdrop ───────────────────────────────────────────────────────────
    Rectangle { anchors.fill: parent; color: Theme.hudBg }
    Shape {                                  // light falls off towards the edges
        anchors.fill: parent
        ShapePath {
            strokeColor: "transparent"
            fillGradient: RadialGradient {
                centerX: hud.width / 2; centerY: hud.height * 0.46; centerRadius: hud.width * 0.62
                focalX: centerX; focalY: centerY
                GradientStop { position: 0; color: Theme.alpha(Theme.accent, 0.10) }
                GradientStop { position: 0.55; color: Theme.alpha(Theme.accent, 0.025) }
                GradientStop { position: 1; color: "#80000000" }
            }
            startX: 0; startY: 0
            PathLine { x: hud.width; y: 0 }
            PathLine { x: hud.width; y: hud.height }
            PathLine { x: 0; y: hud.height }
            PathLine { x: 0; y: 0 }
        }
    }
    Canvas {                                 // dot grid + scanlines, painted once per size/colour
        id: grid
        anchors.fill: parent
        property color c: Theme.accent
        onCChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d");
            ctx.reset();
            ctx.fillStyle = Qt.rgba(c.r, c.g, c.b, 0.10);
            for (let x = 16; x < width; x += 32)
                for (let y = 16; y < height; y += 32)
                    ctx.fillRect(x, y, 1.2, 1.2);
            ctx.fillStyle = "rgba(255,255,255,0.018)";
            for (let y = 0; y < height; y += 3) ctx.fillRect(0, y, width, 1);
        }
    }

    // ── top bar ────────────────────────────────────────────────────────────
    Item {
        id: topbar
        x: hud.m; y: hud.m * 0.8
        width: hud.width - hud.m * 2
        height: 66
        opacity: hud.boot

        Column {
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            Row {
                spacing: 10
                Rectangle {
                    width: 8; height: 8; radius: 4
                    anchors.verticalCenter: parent.verticalCenter
                    color: Backend.online ? Theme.green : Theme.red
                }
                Text {
                    text: Backend.name.toUpperCase() + "  //  " + (Backend.online ? "ONLINE" : "OFFLINE")
                    color: Theme.hudText
                    font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold; font.letterSpacing: Theme.wide
                }
            }
            Text {
                text: "MODEL " + (Backend.model || "--").toUpperCase() + "   ·   VOICE " + (Backend.voiceRunning ? Backend.voiceMode.toUpperCase() : "OFF")
                      + "   ·   MODE " + (Backend.mode || "normal").toUpperCase()
                color: Theme.hudDim
                font.family: Theme.font; font.pixelSize: 10; font.letterSpacing: 1.6
            }
        }

        Column {
            anchors.centerIn: parent
            spacing: 2
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 4
                Text {
                    text: hud.pad2(hud.now.getHours()) + ":" + hud.pad2(hud.now.getMinutes())
                    color: Theme.hudText
                    font.family: Theme.font; font.pixelSize: 38; font.weight: Font.Light
                }
                Text {
                    anchors.baseline: parent.children[0].baseline
                    text: hud.pad2(hud.now.getSeconds())
                    color: Theme.accent
                    font.family: Theme.font; font.pixelSize: 15
                }
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: Qt.formatDate(hud.now, "dddd d MMMM yyyy").toUpperCase()
                color: Theme.hudDim
                font.family: Theme.font; font.pixelSize: 10; font.letterSpacing: Theme.wide
            }
        }

        Row {
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 22
            Repeater {
                model: [["UPTIME", hud.fmtUptime(hud.sys.uptime_s)],
                        ["PHONE", Backend.remote && Backend.remote.running ? ((Backend.remote.devices || []).length + " LINKED") : "OFF"],
                        ["STATUS", Backend.state === "error" ? "FAULT" : "NOMINAL"]]
                Column {
                    required property var modelData
                    spacing: 3
                    Text { text: modelData[0]; color: Theme.hudDim; font.family: Theme.font; font.pixelSize: 9; font.letterSpacing: Theme.wide }
                    Text { text: modelData[1]; color: Theme.hudText; font.family: Theme.font; font.pixelSize: 14; font.weight: Font.Bold }
                }
            }
            HudButton {
                visible: hud.interactive
                anchors.verticalCenter: parent.verticalCenter
                icon: Theme.iClose
                label: "ESC"
                onClicked: hud.closeRequested()
            }
        }

        Rectangle {
            anchors.bottom: parent.bottom
            width: parent.width; height: 1
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Theme.alpha(Theme.accent, 0.04) }
                GradientStop { position: 0.5; color: Theme.alpha(Theme.accent, 0.55) }
                GradientStop { position: 1; color: Theme.alpha(Theme.accent, 0.04) }
            }
        }
    }

    // ── left column: systems + comms ───────────────────────────────────────
    ColumnLayout {
        id: leftCol
        x: hud.m - (1 - hud.boot) * 60
        y: topbar.y + topbar.height + hud.m * 0.8
        width: hud.colW
        height: hud.height - y - hud.m
        spacing: hud.m * 0.7
        opacity: hud.boot

        HudFrame {
            title: "Systems"
            tag: hud.sys.load !== undefined ? "LOAD " + hud.sys.load : ""
            Layout.fillWidth: true
            Layout.preferredHeight: 214
            ColumnLayout {
                anchors.fill: parent
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 0
                    Gauge {
                        Layout.fillWidth: true; Layout.preferredHeight: 92
                        label: "CPU"; value: (hud.sys.cpu || 0) / 100
                        text: hud.sys.cpu !== undefined && hud.sys.cpu !== null ? Math.round(hud.sys.cpu) + "%" : "--"
                        sub: hud.sys.temp ? Math.round(hud.sys.temp) + "°C" : ""
                    }
                    Gauge {
                        readonly property var gpu: hud.sys.gpu || null
                        Layout.fillWidth: true; Layout.preferredHeight: 92
                        label: "GPU"; value: gpu && !gpu.asleep ? gpu.pct / 100 : 0
                        text: !gpu ? "--" : gpu.asleep ? "ZZ" : Math.round(gpu.pct) + "%"
                        sub: !gpu ? "" : gpu.asleep ? "asleep" : gpu.vram_gb + "/" + gpu.vram_total_gb + "G"
                    }
                    Gauge {
                        readonly property var mem: hud.sys.mem || null
                        Layout.fillWidth: true; Layout.preferredHeight: 92
                        label: "RAM"; value: mem ? mem.pct / 100 : 0
                        text: mem ? Math.round(mem.pct) + "%" : "--"
                        sub: mem ? mem.used_gb + "/" + mem.total_gb + "G" : ""
                    }
                    Gauge {
                        readonly property var bat: hud.sys.bat || null
                        Layout.fillWidth: true; Layout.preferredHeight: 92
                        label: bat && bat.charging ? "CHG" : "BAT"; value: bat ? bat.pct / 100 : 0
                        tint: !bat ? Theme.accent : bat.pct <= 15 ? Theme.red : bat.pct <= 30 ? Theme.amber : Theme.green
                        text: bat ? bat.pct + "%" : "AC"
                        sub: bat && bat.watts ? bat.watts + "W" : ""
                    }
                }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.hudLineSoft }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Repeater {
                        model: [["NET ↓", hud.sys.net ? hud.fmtRate(hud.sys.net.down_kbs) + "/s" : "--"],
                                ["↑", hud.sys.net ? hud.fmtRate(hud.sys.net.up_kbs) + "/s" : "--"],
                                ["GPU", hud.sys.gpu && hud.sys.gpu.temp ? Math.round(hud.sys.gpu.temp) + "°C" : "--"],
                                ["TIMERS", (Backend.timers || []).length]]
                        Row {
                            required property var modelData
                            Layout.fillWidth: true
                            spacing: 6
                            Text { text: modelData[0]; color: Theme.hudDim; font.family: Theme.font; font.pixelSize: 10; font.letterSpacing: 1.4 }
                            Text { text: modelData[1]; color: Theme.hudText; font.family: Theme.font; font.pixelSize: 11; font.weight: Font.Bold }
                        }
                    }
                }
            }
        }

        HudFrame {
            title: "Comms"
            tag: Backend.conversation.count + " MSG"
            Layout.fillWidth: true
            Layout.fillHeight: true
            ChatPage {
                id: chat
                anchors.fill: parent
            }
        }
    }

    // ── right column: tabbed panels ────────────────────────────────────────
    HudFrame {
        id: rightCol
        x: hud.width - hud.m - width + (1 - hud.boot) * 60
        y: leftCol.y
        width: hud.colW
        height: leftCol.height
        opacity: hud.boot
        title: hud.tabs[hud.page][0]
        tag: "PANEL " + (hud.page + 1) + "/" + hud.tabs.length

        ColumnLayout {
            anchors.fill: parent
            spacing: 10
            Flow {
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: hud.tabs
                    Rectangle {
                        required property var modelData
                        required property int index
                        readonly property bool current: hud.page === index
                        width: tabText.implicitWidth + 18
                        height: 24
                        color: current ? Theme.alpha(Theme.accent, 0.18) : tabMouse.containsMouse ? Theme.glassHover : "transparent"
                        border.width: 1
                        border.color: current ? Theme.accent : Theme.hudLineSoft
                        Text {
                            id: tabText
                            anchors.centerIn: parent
                            text: modelData[0].toUpperCase()
                            color: current ? Theme.hudText : Theme.hudDim
                            font.family: Theme.font; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 1.6
                        }
                        MouseArea {
                            id: tabMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: { hud.page = index; Sfx.play("listen"); }
                        }
                    }
                }
            }
            StackLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                currentIndex: hud.page
                AgentPage {}
                MemoryPage {}
                PhonePage {}
                CommandsPage { onPicked: text => hud.prefill(text) }
                ActivityPage {}
                SettingsPage {}
            }
        }
    }

    // ── centre: the core and what it's doing ───────────────────────────────
    Item {
        id: centre
        x: leftCol.x + hud.colW + hud.m
        width: rightCol.x - x - hud.m
        y: leftCol.y
        height: leftCol.height

        Reactor {
            id: reactor
            boot: hud.boot
            // leave room either side for the callouts when the screen is wide enough
            width: Math.min(centre.height * 0.62, centre.width >= 760 ? centre.width - 350 : centre.width * 0.92)
            height: width
            anchors.horizontalCenter: parent.horizontalCenter
            y: Math.max(0, centre.height * 0.33 - height / 2)
        }

        Column {
            id: status
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: reactor.bottom
            anchors.topMargin: hud.m * 0.5
            width: centre.width * 0.9
            spacing: 10
            opacity: hud.boot

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: ({ idle: "STANDING BY", listening: "LISTENING", thinking: "PROCESSING", speaking: "SPEAKING",
                         approval: "AWAITING AUTHORISATION", error: "FAULT", offline: "OFFLINE" })[reactor.st]
                color: reactor.tint
                font.family: Theme.font; font.pixelSize: 20; font.weight: Font.Bold; font.letterSpacing: Theme.wide * 2.2
            }
            Text {                               // what was heard, the live step, or the reply as it streams
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
                maximumLineCount: 3
                elide: Text.ElideRight
                readonly property string caption: Backend.listening && Backend.heard !== "" ? "“" + Backend.heard + "”"
                    : Backend.speaking || Backend.streaming !== "" ? (Backend.streaming || Backend.reply)
                    : Backend.working ? (Backend.currentStep || "Working…")
                    : Backend.online ? "Say “" + Backend.wakeWord + "” or type below" : "Start NEXUS with  nexus"
                text: caption.length > 220 ? "…" + caption.slice(caption.length - 220) : caption
                color: Theme.hudText
                opacity: 0.86
                font.family: Theme.font; font.pixelSize: 14
                lineHeight: 1.25
            }

            Flow {                               // timers and focus rounds
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 8
                visible: (Backend.timers || []).length > 0
                Repeater {
                    model: Backend.timers || []
                    Rectangle {
                        required property var modelData
                        readonly property real secs: modelData.paused_left !== null && modelData.paused_left !== undefined
                            ? modelData.paused_left : Math.max(0, (modelData.ends_at - hud.now.getTime()) / 1000)
                        width: timerRow.implicitWidth + 20
                        height: 28
                        color: Theme.alpha(Theme.accent, 0.08)
                        border.width: 1
                        border.color: Theme.hudLine
                        Row {
                            id: timerRow
                            anchors.centerIn: parent
                            spacing: 8
                            Text { text: modelData.label.toUpperCase(); color: Theme.hudDim; font.family: Theme.font; font.pixelSize: 10; font.letterSpacing: 1.4; anchors.verticalCenter: parent.verticalCenter }
                            Text {
                                text: Math.floor(parent.parent.secs / 60) + ":" + hud.pad2(Math.floor(parent.parent.secs % 60))
                                color: Theme.hudText; font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Bold
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                    }
                }
            }

            Row {                                // controls
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 10
                visible: hud.interactive
                HudButton {
                    icon: Backend.voiceRunning ? Theme.iMic : Theme.iMicOff
                    label: Backend.voiceRunning ? "MIC ON" : "MIC OFF"
                    lit: Backend.voiceRunning
                    onClicked: Backend.setVoice(!Backend.voiceRunning)
                }
                HudButton { icon: Theme.iWave; label: "TALK"; onClicked: Backend.talk() }
                HudButton {
                    visible: Backend.working || Backend.speaking
                    icon: Theme.iStop; label: "STOP"; danger: true
                    onClicked: Backend.cancel()
                }
                HudButton {
                    visible: Backend.cuteEnabled
                    icon: Theme.iHeart; label: (Backend.mode || "normal").toUpperCase()
                    onClicked: Backend.setMode("toggle")
                }
                HudButton { icon: Theme.iPlus; label: "NEW"; onClicked: Backend.newConversation() }
            }
        }

        // callouts either side of the core, joined to it by leader lines
        Repeater {
            model: [
                { side: -1, dy: -0.16, title: "VOICE", value: Backend.voiceRunning ? Math.round(reactor.waveLevel * 100) + "%" : "OFF",
                  sub: Backend.speaking ? "OUTPUT" : "INPUT  ·  WAKE “" + Backend.wakeWord.toUpperCase() + "”" },
                { side: -1, dy: 0.16, title: "MODEL", value: (Backend.model || "--").split(":")[0].toUpperCase(),
                  sub: Backend.working ? "INFERENCE ACTIVE" : "READY" },
                { side: 1, dy: -0.16, title: "AGENTS", value: (Backend.agents || []).filter(a => a.state === "running").length + " ACTIVE",
                  sub: Backend.activeAgent ? Backend.activeAgent.goal.slice(0, 28).toUpperCase() : "NONE RUNNING" },
                { side: 1, dy: 0.16, title: "MEMORY", value: (Backend.library || []).length + " FILES",
                  sub: (Backend.memoryFacts || []).length + " FACTS REMEMBERED" }
            ]
            Item {
                id: callout
                required property var modelData
                readonly property real cy: reactor.y + reactor.height * (0.5 + modelData.dy)
                readonly property real edge: modelData.side < 0 ? reactor.x + reactor.width * 0.08 : reactor.x + reactor.width * 0.92
                readonly property real tip: modelData.side < 0 ? Math.max(0, reactor.x - 170) : Math.min(centre.width - 170, reactor.x + reactor.width + 20)
                visible: centre.width >= reactor.width + 340
                opacity: hud.boot
                Rectangle {                        // leader line
                    x: callout.modelData.side < 0 ? callout.tip + 150 : callout.edge
                    y: callout.cy
                    width: Math.abs((callout.modelData.side < 0 ? callout.edge : callout.tip) - x) + 4
                    height: 1
                    color: Theme.hudLine
                }
                Rectangle {
                    x: callout.edge - 3; y: callout.cy - 3
                    width: 7; height: 7; radius: 3.5
                    color: Theme.accent
                }
                Column {
                    x: callout.tip
                    y: callout.cy - height - 4
                    width: 150
                    spacing: 1
                    Text { width: parent.width; horizontalAlignment: callout.modelData.side < 0 ? Text.AlignLeft : Text.AlignRight
                           text: callout.modelData.title; color: Theme.hudDim; font.family: Theme.font; font.pixelSize: 9; font.letterSpacing: Theme.wide }
                    Text { width: parent.width; horizontalAlignment: callout.modelData.side < 0 ? Text.AlignLeft : Text.AlignRight
                           text: callout.modelData.value; color: Theme.hudText; font.family: Theme.font; font.pixelSize: 15; font.weight: Font.Bold; elide: Text.ElideRight }
                }
                Text {
                    x: callout.tip; y: callout.cy + 5
                    width: 150
                    horizontalAlignment: callout.modelData.side < 0 ? Text.AlignLeft : Text.AlignRight
                    text: callout.modelData.sub
                    color: Theme.alpha(Theme.accent, 0.75)
                    font.family: Theme.font; font.pixelSize: 8; font.letterSpacing: 1.2
                    elide: Text.ElideRight
                }
            }
        }

        // voice oscilloscope along the bottom
        Item {
            id: scope
            visible: !hud.booting
            anchors.bottom: parent.bottom
            anchors.horizontalCenter: parent.horizontalCenter
            width: centre.width * 0.9
            height: 70
            opacity: hud.boot
            Rectangle { anchors.verticalCenter: parent.verticalCenter; width: parent.width; height: 1; color: Theme.hudLineSoft }
            Row {
                anchors.centerIn: parent
                spacing: 3
                Repeater {
                    id: scopeBars
                    model: Math.max(0, Math.floor(scope.width / 6))
                    Rectangle {
                        required property int index
                        readonly property real k: Math.abs(Math.sin(index * 0.45 + reactor.wave * 0.09)) * 0.6
                                                 + Math.abs(Math.sin(index * 0.13 - reactor.wave * 0.05)) * 0.4
                        readonly property real env: Math.sin(Math.PI * index / Math.max(1, scopeBars.count - 1))
                        width: 3
                        height: 2 + (scope.height - 6) * env * (0.06 + reactor.waveLevel * 0.94) * k
                        anchors.verticalCenter: parent.verticalCenter
                        color: reactor.tint
                        opacity: 0.22 + 0.7 * reactor.waveLevel * k
                    }
                }
            }
            Text { anchors.left: parent.left; anchors.bottom: parent.bottom; text: "AUDIO " + (Backend.speaking ? "OUT" : "IN")
                   color: Theme.hudDim; font.family: Theme.font; font.pixelSize: 9; font.letterSpacing: Theme.wide }
            Text { anchors.right: parent.right; anchors.bottom: parent.bottom; text: "48 kHz  ·  " + (Backend.voiceRunning ? "LIVE" : "MUTED")
                   color: Theme.hudDim; font.family: Theme.font; font.pixelSize: 9; font.letterSpacing: Theme.wide }
        }

        // the start-up readout
        Column {
            visible: hud.booting
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            spacing: 5
            Repeater {
                model: [["CORE", "ONLINE"], ["VOICE", Backend.voiceRunning ? "LISTENING" : "STANDBY"],
                        ["MODEL", (Backend.model || "--").toUpperCase()], ["MEMORY", (Backend.library || []).length + " ITEMS"],
                        ["AGENTS", (Backend.agents || []).filter(a => a.state === "running").length + " ACTIVE"],
                        ["LINK", Backend.remote && Backend.remote.running ? "TAILNET" : "LOCAL"]]
                Text {
                    required property var modelData
                    required property int index
                    opacity: hud.boot > index / 7 ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: 120 } }
                    text: (modelData[0] + " ").padEnd(14, ".") + " " + modelData[1]
                    color: index === 0 ? Theme.accent : Theme.hudText
                    font.family: Theme.font; font.pixelSize: 12; font.letterSpacing: 1.5
                }
            }
        }
    }

    // ── approval: front and centre, over the core ──────────────────────────
    readonly property Item approvalCard: approvalFrame
    HudFrame {
        id: approvalFrame
        visible: Backend.approval !== null
        title: "Authorisation required"
        tag: Backend.approval ? (Number(Backend.approval.level) >= 3 ? "LEVEL 3" : "LEVEL " + Backend.approval.level) : ""
        line: Theme.amber
        pulse: true
        width: Math.min(520, centre.width * 0.9)
        height: approvalBody.implicitHeight + headerH + 30
        x: centre.x + (centre.width - width) / 2
        y: centre.y + reactor.y + reactor.height / 2 - height / 2
        z: 10
        ApprovalView { id: approvalBody; width: parent.width; framed: true }
    }

    // ── toast ──────────────────────────────────────────────────────────────
    Rectangle {
        visible: Backend.toast !== ""
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: hud.m
        width: Math.min(620, toastText.implicitWidth + 32)
        height: toastText.implicitHeight + 16
        color: Theme.hudPanel
        border.width: 1
        border.color: Backend.toastKind === "error" ? Theme.red : Theme.hudLine
        z: 11
        Text {
            id: toastText
            anchors.centerIn: parent
            width: Math.min(588, implicitWidth)
            wrapMode: Text.Wrap
            text: Backend.toast
            color: Backend.toastKind === "error" ? Theme.redSoft : Theme.hudText
            font.family: Theme.font; font.pixelSize: 12
        }
    }

    component HudButton: Rectangle {
        id: btn
        property string icon: ""
        property string label: ""
        property bool lit: false
        property bool danger: false
        signal clicked()
        readonly property color c: danger ? Theme.red : Theme.accent
        width: btnRow.implicitWidth + 22
        height: 32
        color: btnMouse.pressed ? Theme.alpha(c, 0.3) : btnMouse.containsMouse || lit ? Theme.alpha(c, 0.14) : Theme.alpha(c, 0.04)
        border.width: 1
        border.color: btnMouse.containsMouse || lit ? c : Theme.alpha(c, 0.4)
        Row {
            id: btnRow
            anchors.centerIn: parent
            spacing: 7
            Text { text: btn.icon; color: btn.c; font.family: Theme.font; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
            Text { text: btn.label; color: Theme.hudText; font.family: Theme.font; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 1.6; anchors.verticalCenter: parent.verticalCenter }
        }
        MouseArea {
            id: btnMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: { Sfx.play("listen"); btn.clicked(); }
        }
    }
}
