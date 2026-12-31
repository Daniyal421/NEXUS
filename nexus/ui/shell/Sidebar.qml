import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland

// Slide-in panel on the right edge, below the island's strip: chat, commands,
// activity and settings. Takes keyboard focus only while open.
PanelWindow {
    id: win

    property bool open: false
    property real slide: open ? 1 : 0
    property int page: 0

    // Hovering the capsule opens the panel in "peek" mode: it closes again when the
    // pointer leaves, and it doesn't take the keyboard until you click into it.
    property bool hoverMode: false
    property bool pinned: false
    property bool capsuleHovered: false
    readonly property bool peeking: open && hoverMode && !pinned
    function hoverOpen() {
        if (open) return;
        hoverMode = true;
        pinned = false;
        open = true;
    }
    function pin() {
        pinned = true;
        if (page === 0) Qt.callLater(chat.focusInput);
    }
    function checkHoverClose() { if (peeking) hoverClose.restart(); }
    Timer {
        id: hoverClose
        interval: 650
        onTriggered: if (win.peeking && !panelHover.hovered && !win.capsuleHovered) win.open = false
    }
    onCapsuleHoveredChanged: if (!capsuleHovered) checkHoverClose()

    // [label, icon, page name]; the StackLayout below holds the pages in the same order
    readonly property var tabs: [["Chat", Theme.iChat, "chat"], ["Agents", Theme.iRobot, "agent"], ["Memory", Theme.iBook, "memory"], ["Phone", Theme.iPhone, "phone"],
                                 ["Commands", Theme.iList, "commands"], ["Status", Theme.iPulse, "activity"],
                                 ["Settings", Theme.iGear, "settings"]]
    function toggle() { open = !open; }
    readonly property int mainTabs: 4         // Chat · Agents · Memory · Phone; the rest sit behind the gear
    readonly property bool inMore: page >= mainTabs
    function show(pageName) {
        const pages = win.tabs.map(t => t[2]);
        const i = pages.indexOf(pageName);
        if (i >= 0) page = i;
        open = true;
    }
    function prefill(text) {
        chat.setInput(text);
        page = 0;
    }

    Behavior on slide { NumberAnimation { duration: Theme.morph; easing.type: Easing.OutQuint } }

    visible: slide > 0.001
    color: "transparent"
    anchors { top: true; right: Backend.position !== "top-left"; left: Backend.position === "top-left"; bottom: true }
    margins { top: 6; right: 10; left: 10; bottom: 10 }
    implicitWidth: 410
    exclusionMode: ExclusionMode.Normal
    exclusiveZone: 0
    WlrLayershell.namespace: "nexus-sidebar"
    WlrLayershell.layer: WlrLayer.Top
    WlrLayershell.keyboardFocus: open && !peeking ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None

    onPageChanged: if (open && tabs[page][2] === "settings") Backend.refreshModels()
    onOpenChanged: {
        if (!open) {
            hoverMode = false;
            pinned = false;
        }
        if (open) {
            if (page === 0 && !peeking) chat.focusInput();
            if (tabs[page][2] === "settings") Backend.refreshModels();
        }
    }

    Rectangle {
        id: panel
        width: parent.width
        height: parent.height
        x: (Backend.position === "top-left" ? -1 : 1) * (1 - win.slide) * (width + 24)
        opacity: Math.min(1, win.slide * 1.6)
        radius: 26
        color: "transparent"
        focus: true
        Keys.onEscapePressed: win.inMore ? (win.page = 0) : (win.open = false)

        AdaptiveSurface {
            anchors.fill: parent
            radius: panel.radius
            intensity: 1.0
        }

        HoverHandler {
            id: panelHover
            onHoveredChanged: if (!hovered) win.checkHoverClose()
        }
        // any click inside keeps a hover-opened panel open
        TapHandler {
            gesturePolicy: TapHandler.DragThreshold
            onPressedChanged: if (pressed && win.peeking) win.pin()
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 16
            anchors.topMargin: 18
            spacing: Theme.gap

            // ── header: who, what it's doing, and four quiet buttons ──
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Item {
                    implicitWidth: 34
                    implicitHeight: 34
                    Rectangle {      // soft halo in the accent behind the orb
                        anchors.centerIn: parent
                        width: 34; height: 34; radius: 17
                        color: Theme.alpha(Theme.accent, Backend.working || Backend.listening || Backend.speaking ? 0.22 : 0.1)
                        Behavior on color { ColorAnimation { duration: Theme.medium } }
                    }
                    Orb { anchors.centerIn: parent; size: 18 }
                }
                Column {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: Backend.name.toUpperCase()
                        color: Theme.textPrimary
                        font.family: Theme.font
                        font.pixelSize: 15
                        font.weight: Font.Bold
                        font.letterSpacing: 2
                    }
                    Row {
                        width: parent.width
                        spacing: 6
                        Rectangle {
                            anchors.verticalCenter: parent.verticalCenter
                            width: 6; height: 6; radius: 3
                            color: !Backend.online ? Theme.red
                                 : Backend.approval ? Theme.yellow
                                 : Backend.micMuted && Backend.voiceRunning ? Theme.yellow
                                 : Backend.working || Backend.listening || Backend.speaking ? Theme.accent
                                 : Backend.voiceRunning ? Theme.green : Theme.textTertiary
                        }
                        Text {
                            width: parent.width - 12
                            elide: Text.ElideRight
                            text: !Backend.online ? "offline · start it with `nexus`"
                                : Backend.approval ? "waiting for your OK"
                                : Backend.listening ? "listening…"
                                : Backend.speaking ? "speaking"
                                : Backend.working ? "working"
                                : Backend.micMuted && Backend.voiceRunning ? "your microphone is muted"
                                : Backend.voiceRunning ? "say “" + Backend.wakeWord + "”  ·  " + Backend.model
                                : "voice off  ·  " + Backend.model
                            color: Theme.textSecondary
                            font.family: Theme.font
                            font.pixelSize: 11
                        }
                    }
                }
                IconButton {
                    visible: Backend.online && Backend.cuteEnabled
                    icon: Backend.mode === "normal" ? Theme.iUser : Theme.iHeart
                    fill: "transparent"
                    tint: Backend.mode === "normal" ? Theme.textSecondary : Theme.accent
                    tip: Backend.mode === "normal" ? "Normal mode: switch to cute" : "Cute mode: switch to normal"
                    onClicked: Backend.setMode(Backend.mode === "normal" ? "cute" : "normal")
                }
                IconButton {
                    icon: Backend.voiceRunning ? Theme.iMic : Theme.iMicOff
                    visible: Backend.online
                    fill: "transparent"
                    tint: Backend.voiceRunning ? Theme.textSecondary : Theme.red
                    tip: Backend.voiceRunning ? "Stop listening (closes the mic)" : "Start listening"
                    onClicked: Backend.setVoice(!Backend.voiceRunning)
                }
                IconButton {
                    icon: Theme.iGear
                    fill: win.inMore ? Theme.glassHover : "transparent"
                    tint: win.inMore ? Theme.textPrimary : Theme.textSecondary
                    tip: "Settings, status and commands"
                    onClicked: win.page = win.inMore ? 0 : win.tabs.length - 1
                }
                IconButton {
                    icon: Theme.iClose
                    fill: "transparent"
                    tint: Theme.textSecondary
                    onClicked: win.open = false
                }
            }

            // ── main tabs, island style: labelled, with a tinted glass thumb ──
            Rectangle {
                Layout.fillWidth: true
                visible: !win.inMore
                height: 38
                radius: 19
                color: Theme.glass
                border.width: 1
                border.color: Theme.glassRim
                Glass {
                    accent: true
                    width: (parent.width - 8) / win.mainTabs
                    height: parent.height - 8
                    y: 4
                    x: 4 + win.page * width
                    radius: height / 2
                    Behavior on x { NumberAnimation { duration: Theme.medium; easing.type: Easing.OutCubic } }
                }
                Row {
                    anchors.fill: parent
                    anchors.margins: 4
                    Repeater {
                        model: win.tabs.slice(0, win.mainTabs)
                        Item {
                            required property var modelData
                            required property int index
                            width: parent.width / win.mainTabs
                            height: parent.height
                            Row {
                                anchors.centerIn: parent
                                spacing: 6
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData[1]
                                    color: win.page === index ? Theme.accent : Theme.textTertiary
                                    font.family: Theme.font
                                    font.pixelSize: 11
                                }
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData[0]
                                    color: win.page === index ? Theme.textPrimary : Theme.textSecondary
                                    font.family: Theme.font
                                    font.pixelSize: 11
                                    font.weight: Font.DemiBold
                                }
                            }
                            Rectangle {   // live agent / away indicators
                                visible: (modelData[2] === "agent" && Backend.activeAgent !== null) || (modelData[2] === "phone" && Backend.away.on === true)
                                anchors.right: parent.right
                                anchors.rightMargin: 8
                                anchors.top: parent.top
                                anchors.topMargin: 6
                                width: 6; height: 6; radius: 3
                                color: Theme.accent
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    win.page = index;
                                    if (index === 0) chat.focusInput();
                                }
                            }
                        }
                    }
                }
            }

            // ── behind the gear: back + Settings · Status · Commands ──
            RowLayout {
                Layout.fillWidth: true
                visible: win.inMore
                spacing: 8
                IconButton {
                    icon: Theme.iBack
                    fill: Theme.glass
                    tip: "Back to chat"
                    onClicked: win.page = 0
                }
                Rectangle {
                    Layout.fillWidth: true
                    height: 34
                    radius: 17
                    color: Theme.glass
                    border.width: 1
                    border.color: Theme.glassRim
                    readonly property var more: [win.tabs.length - 1, win.mainTabs + 1, win.mainTabs]   // Settings, Status, Commands
                    Glass {
                        accent: true
                        readonly property int slot: Math.max(0, parent.more.indexOf(win.page))
                        width: (parent.width - 8) / 3
                        height: parent.height - 8
                        y: 4
                        x: 4 + slot * width
                        radius: height / 2
                        Behavior on x { NumberAnimation { duration: Theme.medium; easing.type: Easing.OutCubic } }
                    }
                    Row {
                        anchors.fill: parent
                        anchors.margins: 4
                        Repeater {
                            model: parent.parent.more
                            Item {
                                required property int modelData
                                width: parent.width / 3
                                height: parent.height
                                Text {
                                    anchors.centerIn: parent
                                    text: win.tabs[modelData][0]
                                    color: win.page === modelData ? Theme.textPrimary : Theme.textSecondary
                                    font.family: Theme.font
                                    font.pixelSize: 11
                                    font.weight: Font.DemiBold
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: win.page = modelData
                                }
                            }
                        }
                    }
                }
            }

            // ── what it's doing right now ──
            Glass {
                Layout.fillWidth: true
                accent: Backend.working || Backend.speaking || Backend.listening
                visible: Backend.online && (Backend.working || Backend.speaking || Backend.listening
                         || Backend.observing !== "" || Backend.clipping || Backend.timers.length > 0)
                implicitHeight: 40
                radius: 20
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 14
                    anchors.rightMargin: 5
                    spacing: 10
                    Wave {
                        visible: Backend.listening || Backend.speaking
                        level: Backend.listening ? Backend.micLevel : Backend.ttsLevel
                        color: Theme.accent
                        maxHeight: 16
                    }
                    Text {
                        visible: !(Backend.listening || Backend.speaking)
                        text: Backend.working ? Theme.iBolt : Backend.observing !== "" ? Theme.iEye : Backend.clipping ? "⏺" : "⏱"
                        color: Theme.accent
                        font.family: Theme.font
                        font.pixelSize: 12
                    }
                    Text {
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                        text: Backend.listening ? (Backend.heard !== "" ? Backend.heard : "Listening…")
                            : Backend.speaking ? "Speaking"
                            : Backend.working ? (Backend.currentStep || "Thinking…")
                            : Backend.observing !== "" ? "Watching the screen for “" + Backend.observing + "”"
                            : Backend.clipping ? "Clipping: keeping the last 30 s"
                            : Backend.timers.map(t => t.label).join(" · ") + " running"
                        color: Theme.textPrimary
                        font.family: Theme.font
                        font.pixelSize: 12
                    }
                    IconButton {
                        visible: Backend.working || Backend.speaking || Backend.listening
                        icon: Theme.iStop
                        size: 30
                        fill: Theme.alpha(Theme.accent, 0.25)
                        tip: "Stop"
                        onClicked: Backend.cancel()
                    }
                }
            }

            ApprovalView {
                Layout.fillWidth: true
            }

            StackLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                currentIndex: win.page
                ChatPage { id: chat }
                AgentPage {}
                MemoryPage {}
                PhonePage {}
                CommandsPage { onPicked: text => win.prefill(text) }
                ActivityPage {}
                SettingsPage {}
            }

            Glass {
                Layout.fillWidth: true
                visible: Backend.toast !== ""
                implicitHeight: toastText.implicitHeight + 18
                radius: Theme.rS
                border.color: Backend.toastKind === "error" ? Theme.alpha(Theme.red, 0.4) : Theme.glassRim
                Text {
                    id: toastText
                    anchors.fill: parent
                    anchors.margins: 9
                    anchors.leftMargin: 12
                    text: Backend.toast
                    wrapMode: Text.Wrap
                    color: Backend.toastKind === "error" ? Theme.redSoft : Theme.textSecondary
                    font.family: Theme.font
                    font.pixelSize: 11
                }
            }
        }
    }
}
