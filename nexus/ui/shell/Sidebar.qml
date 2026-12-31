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
    readonly property var tabs: [["Chat", Theme.iChat, "chat"], ["Agent", Theme.iRobot, "agent"], ["Memory", Theme.iBook, "memory"], ["Phone", Theme.iPhone, "phone"],
                                 ["Commands", Theme.iList, "commands"], ["Activity", Theme.iPulse, "activity"],
                                 ["Settings", Theme.iGear, "settings"]]
    function toggle() { open = !open; }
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
        Keys.onEscapePressed: win.open = false

        AdaptiveSurface {
            anchors.fill: parent
            radius: panel.radius
            intensity: 0.8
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
            spacing: 14

            // header
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Orb { size: 14 }
                Column {
                    Layout.fillWidth: true
                    spacing: 1
                    Text {
                        text: "NEXUS"
                        color: Theme.textPrimary
                        font.family: Theme.font
                        font.pixelSize: 15
                        font.weight: Font.Bold
                        font.letterSpacing: 1.5
                    }
                    Text {
                        width: parent.width
                        elide: Text.ElideRight
                        text: !Backend.online ? "offline — start it with `nexus`"
                            : Backend.approval ? "waiting for your OK"
                            : Backend.listening ? "listening…"
                            : Backend.speaking ? "speaking"
                            : Backend.working ? (Backend.currentStep || "thinking…")
                            : Backend.micMuted && Backend.voiceRunning ? "⚠ your microphone is muted"
                            : Backend.observing !== "" ? "👁 watching the screen for “" + Backend.observing + "”"
                            : Backend.clipping ? "⏺ clipping: keeping the last 30 s"
                            : Backend.timers.length > 0 ? "⏱ " + Backend.timers.map(t => t.label).join(", ") + " running · " + Backend.model
                            : Backend.voiceRunning ? "say “" + Backend.wakeWord + "” · " + Backend.model
                            : "voice off · " + Backend.model
                        color: Theme.textSecondary
                        font.family: Theme.font
                        font.pixelSize: 11
                    }
                }
                IconButton {
                    icon: Theme.iStop
                    visible: Backend.working || Backend.speaking
                    tip: "Stop"
                    onClicked: Backend.cancel()
                }
                IconButton {
                    // cute ⇄ normal: personality and voice together
                    visible: Backend.online && Backend.cuteEnabled
                    icon: Backend.mode === "normal" ? Theme.iUser : Theme.iHeart
                    tint: Backend.mode === "normal" ? Theme.textPrimary : Theme.accent
                    tip: Backend.mode === "normal" ? "Normal mode: switch to cute" : "Cute mode: switch to normal"
                    onClicked: Backend.setMode(Backend.mode === "normal" ? "cute" : "normal")
                }
                IconButton {
                    icon: Backend.voiceRunning ? Theme.iMic : Theme.iMicOff
                    visible: Backend.online
                    tint: Backend.voiceRunning ? Theme.textPrimary : Theme.red
                    tip: Backend.voiceRunning ? "Stop listening (closes the mic)" : "Start listening"
                    onClicked: Backend.setVoice(!Backend.voiceRunning)
                }
                IconButton {
                    icon: Theme.iPlus
                    tip: "New conversation"
                    onClicked: Backend.newConversation()
                }
                IconButton {
                    icon: Theme.iClose
                    onClicked: win.open = false
                }
            }

            // segmented tabs, island style
            Rectangle {
                Layout.fillWidth: true
                height: 34
                radius: 17
                color: Theme.module
                Rectangle {
                    width: (parent.width - 6) / win.tabs.length
                    height: parent.height - 6
                    y: 3
                    x: 3 + win.page * width
                    radius: height / 2
                    color: Theme.moduleActive
                    Behavior on x { NumberAnimation { duration: Theme.medium; easing.type: Easing.OutCubic } }
                }
                Row {
                    anchors.fill: parent
                    anchors.margins: 3
                    Repeater {
                        model: win.tabs
                        Item {
                            required property var modelData
                            required property int index
                            width: parent.width / win.tabs.length
                            height: parent.height
                            Text {
                                anchors.centerIn: parent
                                text: win.page === index || win.tabs.length <= 4 ? modelData[1] + "  " + modelData[0] : modelData[1]
                                color: win.page === index ? Theme.textPrimary : Theme.textSecondary
                                font.family: Theme.font
                                font.pixelSize: win.tabs.length <= 4 ? 11 : 10
                                font.weight: Font.DemiBold
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    win.page = index;
                                    if (index === 0) chat.focusInput();
                                    if (modelData[2] === "settings") Backend.refreshModels();
                                }
                            }
                        }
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

            Text {
                Layout.fillWidth: true
                visible: Backend.toast !== ""
                text: Backend.toast
                wrapMode: Text.Wrap
                color: Backend.toastKind === "error" ? Theme.redSoft : Theme.textSecondary
                font.family: Theme.font
                font.pixelSize: 11
            }
        }
    }
}
