import QtQuick
import QtQuick.Layouts
import QtQuick.Shapes

// The fullscreen HUD. Left: system and the conversation. Centre: the core, what NEXUS is doing,
// timers and controls. Right: agents, memory, phone, commands, activity and settings.
// Only real information is shown; type is sentence case, numbers use tabular figures.
Item {
    id: hud

    property bool interactive: true         // false: summoned by voice, see-through to clicks
    property real boot: 1                   // 0..1 start-up progress
    property bool booting: false
    property int page: 0
    signal closeRequested()

    readonly property var tabs: [["Agents", "agent"], ["Memory", "memory"], ["Phone", "phone"],
                                 ["Skills", "commands"], ["Activity", "activity"], ["Settings", "settings"]]
    function show(name) {
        if (name === "chat" || name === "") { chat.focusInput(); return; }
        const i = tabs.map(t => t[1]).indexOf(name);
        if (i >= 0) page = i;
    }
    function prefill(text) { chat.setInput(text); chat.focusInput(); }
    function focusChat() { chat.focusInput(); }

    readonly property var sys: Backend.sys || ({})
    readonly property real m: Math.max(24, width * 0.02)                 // outer margin
    readonly property real gap: 16
    readonly property real colW: Math.min(440, (width - m * 2) * 0.25)
    property date now: new Date()
    Timer { interval: 1000; running: hud.visible; repeat: true; triggeredOnStart: true; onTriggered: hud.now = new Date() }

    function pad2(n) { return n < 10 ? "0" + n : "" + n; }
    function rate(kbs) { return kbs >= 1024 ? (kbs / 1024).toFixed(1) + " MB/s" : Math.round(kbs) + " KB/s"; }
    function uptime(s) {
        if (!s) return "";
        const h = Math.floor(s / 3600), mi = Math.floor((s % 3600) / 60);
        return h > 0 ? h + " h " + mi + " min" : mi + " min";
    }
    readonly property string stateText: ({ idle: "Ready", listening: "Listening", thinking: "Thinking",
                                           speaking: "Speaking", approval: "Needs your approval",
                                           error: "Something went wrong", offline: "Not running" })[reactor.st]

    // ── backdrop: dark glass with a faint light behind the core ─────────────
    Rectangle { anchors.fill: parent; color: Theme.hudBg }
    Shape {
        anchors.fill: parent
        ShapePath {
            strokeColor: "transparent"
            fillGradient: RadialGradient {
                centerX: hud.width / 2; centerY: centre.y + reactor.y + reactor.height / 2; centerRadius: hud.height * 0.6
                focalX: centerX; focalY: centerY
                GradientStop { position: 0; color: Theme.alpha(reactor.tint, 0.07) }
                GradientStop { position: 1; color: "transparent" }
            }
            startX: 0; startY: 0
            PathLine { x: hud.width; y: 0 }
            PathLine { x: hud.width; y: hud.height }
            PathLine { x: 0; y: hud.height }
            PathLine { x: 0; y: 0 }
        }
    }

    // ── top bar ────────────────────────────────────────────────────────────
    Item {
        id: topbar
        x: hud.m; y: hud.m * 0.75
        width: hud.width - hud.m * 2
        height: 56
        opacity: hud.boot

        Column {
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            Row {
                spacing: 8
                Rectangle {
                    width: 7; height: 7; radius: 3.5
                    anchors.verticalCenter: parent.verticalCenter
                    color: Backend.online ? Theme.green : Theme.textTertiary
                }
                Text {
                    text: Backend.name
                    color: Theme.textPrimary
                    font.family: Theme.font; font.pixelSize: 16; font.weight: Font.DemiBold
                }
            }
            Text {
                text: [Backend.model || "", Backend.voiceRunning ? "voice on" : "voice off",
                       Backend.mode && Backend.mode !== "normal" ? Backend.mode + " mode" : ""].filter(x => x).join("  ·  ")
                color: Theme.textTertiary
                font.family: Theme.font; font.pixelSize: 12
            }
        }

        Row {
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 20
            Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 0
                Text {
                    anchors.right: parent.right
                    text: hud.pad2(hud.now.getHours()) + ":" + hud.pad2(hud.now.getMinutes())
                    color: Theme.textPrimary
                    font.family: Theme.font; font.pixelSize: 26; font.weight: Font.Light
                    font.features: { "tnum": 1 }
                }
                Text {
                    anchors.right: parent.right
                    text: Qt.formatDate(hud.now, "dddd, d MMMM")
                    color: Theme.textTertiary
                    font.family: Theme.font; font.pixelSize: 12
                }
            }
            CircleButton {
                visible: hud.interactive
                anchors.verticalCenter: parent.verticalCenter
                icon: Theme.iClose
                tip: "Close (Esc)"
                onClicked: hud.closeRequested()
            }
        }
    }

    // ── left: system + conversation ────────────────────────────────────────
    ColumnLayout {
        id: leftCol
        x: hud.m
        y: topbar.y + topbar.height + hud.m * 0.6
        width: hud.colW
        height: hud.height - y - hud.m
        spacing: hud.gap
        opacity: hud.boot

        HudFrame {
            title: "System"
            tag: hud.uptime(hud.sys.uptime_s) ? "up " + hud.uptime(hud.sys.uptime_s) : ""
            Layout.fillWidth: true
            Layout.preferredHeight: headerH + 8 + 4 * 52 + 4 * 8 + 24 + 16
            Column {
                anchors.fill: parent
                spacing: 8
                Meter {
                    width: parent.width
                    label: "Processor"
                    value: (hud.sys.cpu || 0) / 100
                    text: hud.sys.cpu !== undefined && hud.sys.cpu !== null ? Math.round(hud.sys.cpu) + "%" : "–"
                    detail: [hud.sys.temp ? Math.round(hud.sys.temp) + " °C" : "", hud.sys.load !== undefined ? "load " + hud.sys.load : ""].filter(x => x).join("  ·  ")
                }
                Meter {
                    readonly property var mem: hud.sys.mem || null
                    width: parent.width
                    label: "Memory"
                    value: mem ? mem.pct / 100 : 0
                    text: mem ? Math.round(mem.pct) + "%" : "–"
                    detail: mem ? mem.used_gb + " of " + mem.total_gb + " GB" : ""
                }
                Meter {
                    readonly property var gpu: hud.sys.gpu || null
                    width: parent.width
                    label: "Graphics"
                    value: gpu && !gpu.asleep ? gpu.pct / 100 : 0
                    text: !gpu ? "–" : gpu.asleep ? "Asleep" : Math.round(gpu.pct) + "%"
                    detail: gpu && !gpu.asleep ? gpu.vram_gb + " of " + gpu.vram_total_gb + " GB" + (gpu.temp ? "  ·  " + Math.round(gpu.temp) + " °C" : "")
                          : gpu ? "powered down to save battery" : ""
                }
                Meter {
                    readonly property var bat: hud.sys.bat || null
                    width: parent.width
                    label: "Battery"
                    value: bat ? bat.pct / 100 : -1
                    tint: !bat ? Theme.accent : bat.pct <= 15 ? Theme.red : bat.pct <= 30 ? Theme.amber : Theme.green
                    text: bat ? bat.pct + "%" : "On power"
                    detail: bat ? (bat.charging ? "charging" : "on battery") + (bat.watts ? "  ·  " + bat.watts + " W" : "") : ""
                }
                Item {
                    width: parent.width; height: 24
                    Text {
                        anchors.left: parent.left; anchors.bottom: parent.bottom
                        text: "Network"
                        color: Theme.textSecondary
                        font.family: Theme.font; font.pixelSize: 12
                    }
                    Text {
                        anchors.right: parent.right; anchors.bottom: parent.bottom
                        text: hud.sys.net ? "↓ " + hud.rate(hud.sys.net.down_kbs) + "    ↑ " + hud.rate(hud.sys.net.up_kbs) : "–"
                        color: Theme.textPrimary
                        font.family: Theme.font; font.pixelSize: 12
                        font.features: { "tnum": 1 }
                    }
                }
            }
        }

        HudFrame {
            title: "Conversation"
            Layout.fillWidth: true
            Layout.fillHeight: true
            pad: 12
            ChatPage {
                id: chat
                anchors.fill: parent
            }
        }
    }

    // ── right: panels ──────────────────────────────────────────────────────
    HudFrame {
        id: rightCol
        x: hud.width - hud.m - width
        y: leftCol.y
        width: hud.colW
        height: leftCol.height
        opacity: hud.boot
        pad: 12

        ColumnLayout {
            anchors.fill: parent
            spacing: 12
            Rectangle {                          // a segmented control
                Layout.fillWidth: true
                Layout.preferredHeight: 32
                radius: Theme.rS + 2
                color: Theme.alpha(Theme.textPrimary, 0.05)
                Row {
                    id: seg
                    anchors.fill: parent
                    anchors.margins: 3
                    Repeater {
                        model: hud.tabs
                        Rectangle {
                            required property var modelData
                            required property int index
                            readonly property bool current: hud.page === index
                            width: seg.width / hud.tabs.length
                            height: seg.height
                            radius: Theme.rS
                            color: current ? Theme.alpha(Theme.textPrimary, 0.12) : tabMouse.containsMouse ? Theme.alpha(Theme.textPrimary, 0.05) : "transparent"
                            Text {
                                anchors.centerIn: parent
                                width: parent.width - 4
                                horizontalAlignment: Text.AlignHCenter
                                elide: Text.ElideRight
                                text: modelData[0]
                                color: parent.current ? Theme.textPrimary : Theme.textSecondary
                                font.family: Theme.font; font.pixelSize: 12; font.weight: parent.current ? Font.DemiBold : Font.Normal
                            }
                            MouseArea {
                                id: tabMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: hud.page = index
                            }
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

    // ── centre ─────────────────────────────────────────────────────────────
    Item {
        id: centre
        x: leftCol.x + hud.colW + hud.m
        width: rightCol.x - x - hud.m
        y: leftCol.y
        height: leftCol.height

        Reactor {
            id: reactor
            boot: hud.boot
            width: Math.min(centre.width * 0.7, centre.height * 0.5, 460)
            height: width
            anchors.horizontalCenter: parent.horizontalCenter
            y: Math.max(0, centre.height * 0.38 - height / 2)
        }

        Column {
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: reactor.bottom
            anchors.topMargin: 36
            width: Math.min(centre.width * 0.86, 620)
            spacing: 14
            opacity: hud.boot

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: hud.booting ? (hud.now.getHours() < 12 ? "Good morning" : hud.now.getHours() < 18 ? "Good afternoon" : "Good evening")
                                  : hud.stateText
                color: reactor.st === "approval" ? Theme.amber : reactor.st === "error" ? Theme.red : Theme.textPrimary
                font.family: Theme.font; font.pixelSize: 20; font.weight: Font.Medium
            }
            Text {                               // what was heard, the live step, or the reply as it streams
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
                maximumLineCount: 3
                elide: Text.ElideRight
                readonly property string caption: hud.booting ? Backend.name + " is ready. Say “" + Backend.wakeWord + "” or press Super+A."
                    : Backend.approval !== null ? "Allow or deny it above, or just say yes or no."
                    : Backend.listening && Backend.heard !== "" ? "“" + Backend.heard + "”"
                    : Backend.speaking || Backend.streaming !== "" ? (Backend.streaming || Backend.reply)
                    : Backend.working ? (Backend.currentStep || "Working on it…")
                    : Backend.online ? "Say “" + Backend.wakeWord + "” or type a message." : "Start it with: nexus"
                text: caption.length > 240 ? "…" + caption.slice(caption.length - 240) : caption
                color: Theme.textSecondary
                font.family: Theme.font; font.pixelSize: 15
                lineHeight: 1.3
            }

            Flow {                               // timers and focus rounds
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 8
                visible: !hud.booting && (Backend.timers || []).length > 0
                Repeater {
                    model: Backend.timers || []
                    Rectangle {
                        required property var modelData
                        readonly property real secs: modelData.paused_left !== null && modelData.paused_left !== undefined
                            ? modelData.paused_left : Math.max(0, (modelData.ends_at - hud.now.getTime()) / 1000)
                        width: timerRow.implicitWidth + 24
                        height: 30
                        radius: 15
                        color: Theme.alpha(Theme.textPrimary, 0.06)
                        Row {
                            id: timerRow
                            anchors.centerIn: parent
                            spacing: 8
                            Text { text: modelData.label; color: Theme.textSecondary; font.family: Theme.font; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                            Text {
                                text: Math.floor(parent.parent.secs / 60) + ":" + hud.pad2(Math.floor(parent.parent.secs % 60))
                                color: Theme.textPrimary; font.family: Theme.font; font.pixelSize: 13; font.weight: Font.Medium
                                font.features: { "tnum": 1 }
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                    }
                }
            }

            Row {                                // controls
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 12
                topPadding: 6
                visible: hud.interactive && !hud.booting
                CircleButton {
                    icon: Backend.voiceRunning ? Theme.iMic : Theme.iMicOff
                    tip: Backend.voiceRunning ? "Microphone on" : "Microphone off"
                    lit: Backend.voiceRunning
                    onClicked: Backend.setVoice(!Backend.voiceRunning)
                }
                CircleButton { icon: Theme.iChat; tip: "Talk now"; onClicked: Backend.talk() }
                CircleButton {
                    visible: Backend.working || Backend.speaking
                    icon: Theme.iStop; tip: "Stop"; danger: true
                    onClicked: Backend.cancel()
                }
                CircleButton {
                    visible: Backend.cuteEnabled
                    icon: Theme.iHeart; tip: Backend.mode === "cute" ? "Cute mode" : "Normal mode"
                    lit: Backend.mode === "cute"
                    onClicked: Backend.setMode("toggle")
                }
                CircleButton { icon: Theme.iPlus; tip: "New conversation"; onClicked: Backend.newConversation() }
            }
        }
    }

    // ── approval: over the core ────────────────────────────────────────────
    readonly property Item approvalCard: approvalFrame
    Rectangle {                                  // solid backing so the core doesn't show through
        visible: approvalFrame.visible
        x: approvalFrame.x; y: approvalFrame.y; width: approvalFrame.width; height: approvalFrame.height
        radius: Theme.rL
        color: "#f5101114"
        z: 9
    }
    HudFrame {
        id: approvalFrame
        visible: Backend.approval !== null
        title: "Approval needed"
        line: Theme.alpha(Theme.amber, 0.45)
        width: Math.min(500, centre.width * 0.9)
        height: approvalBody.implicitHeight + headerH + 32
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
        width: Math.min(620, toastText.implicitWidth + 36)
        height: toastText.implicitHeight + 20
        radius: height / 2
        color: "#f2161719"
        border.width: 1
        border.color: Backend.toastKind === "error" ? Theme.alpha(Theme.red, 0.5) : Theme.alpha(Theme.textPrimary, 0.08)
        z: 11
        Text {
            id: toastText
            anchors.centerIn: parent
            width: Math.min(584, implicitWidth)
            wrapMode: Text.Wrap
            text: Backend.toast
            color: Backend.toastKind === "error" ? Theme.redSoft : Theme.textPrimary
            font.family: Theme.font; font.pixelSize: 13
        }
    }

    component CircleButton: Rectangle {
        id: btn
        property string icon: ""
        property string tip: ""
        property bool lit: false
        property bool danger: false
        signal clicked()
        readonly property color c: danger ? Theme.red : Theme.textPrimary
        width: 40; height: 40; radius: 20
        color: mouse.pressed ? Theme.alpha(c, 0.2) : mouse.containsMouse ? Theme.alpha(c, 0.12)
             : lit ? Theme.alpha(Theme.accent, 0.18) : Theme.alpha(c, 0.06)
        Text {
            anchors.centerIn: parent
            text: btn.icon
            color: btn.danger ? Theme.red : btn.lit ? Theme.accent : Theme.textPrimary
            font.family: Theme.mono; font.pixelSize: 15
        }
        Rectangle {                              // tooltip
            visible: mouse.containsMouse && btn.tip !== ""
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.bottom
            anchors.topMargin: 8
            width: tipText.implicitWidth + 16; height: 24; radius: 6
            color: "#f2202124"
            z: 20
            Text { id: tipText; anchors.centerIn: parent; text: btn.tip; color: Theme.textPrimary; font.family: Theme.font; font.pixelSize: 11 }
        }
        MouseArea {
            id: mouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: { Sfx.play("listen"); btn.clicked(); }
        }
    }
}
