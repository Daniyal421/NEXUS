//@ pragma UseQApplication
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

// NEXUS front end for Hyprland + Quickshell, styled to sit next to tide-island.
//   quickshell -p ~/NEXUS/nexus/ui/shell        (the `nexus` command starts it for you)
//   quickshell ipc -p ~/NEXUS/nexus/ui/shell call nexus toggle | talk | cancel | peek
Scope {
    id: shell

    property bool peek: false          // card pinned open by the user
    property bool lingering: false     // card stays up for a moment after a reply
    property bool dismissed: false     // user closed the card for this request
    property bool booted: false        // the start-up sequence ran this session

    // With the island showing NEXUS, the card only drops down for approvals (and a manual peek).
    readonly property bool cardWanted: !sidebar.open && (
        peek || Backend.approval !== null
        || (!Backend.islandPresent && !dismissed && (lingering || Backend.active || (Backend.heard !== "" && Backend.working))))

    Connections {
        target: Backend
        function onRequestStarted() { shell.dismissed = false; }
        function onProactive() {
            // NEXUS spoke up on its own: drop the card down for a while
            shell.dismissed = false;
            shell.lingering = true;
            lingerTimer.interval = Math.min(25000, 9000 + Backend.reply.length * 50);
            lingerTimer.restart();
        }
        function onWakeDetected() {
            shell.dismissed = false;
            Sfx.play("listen");
            if (Backend.hudOnWake) sidebar.summon(true);
        }
        function onActiveChanged() {
            if (!Backend.active && sidebar.open) Sfx.play(Backend.replyOk ? "done" : "error");
            if (!Backend.active && Backend.reply !== "") {
                shell.lingering = true;
                lingerTimer.interval = Math.min(22000, 7000 + Backend.reply.length * 45);
                lingerTimer.restart();
            }
        }
        function onControlCommand(command, page) {
            if (command === "toggle") sidebar.toggle();
            else if (command === "show") sidebar.summon(false);
            else if (command === "hide") sidebar.close();
            else if (command === "expand") sidebar.show(page);
            else if (command === "compact") sidebar.close();
        }
    }

    // Away/back detection for "welcome back", breaks and the activity log.
    // ext-idle-notify respects idle inhibitors (video players), so a film doesn't count as away.
    IdleMonitor {
        id: idle
        timeout: 180
        respectInhibitors: true
        onIsIdleChanged: Backend.reportIdle(isIdle)
    }
    Connections {
        target: Backend
        function onOnlineChanged() {
            if (!Backend.online) return;
            Backend.reportIdle(idle.isIdle);
            if (Backend.hudBoot && !shell.booted) bootLater.restart();
            shell.booted = true;
        }
    }
    // Away mode: after 30 s without a key press the screen goes off (any key wakes it again)
    IdleMonitor {
        enabled: Backend.away !== null && Backend.away.on === true
        timeout: 30
        respectInhibitors: false
        onIsIdleChanged: if (isIdle) Backend.send({ cmd: "away_idle" })
    }

    // rest the pointer on the capsule to peek at the panel
    Timer {
        id: hoverOpenTimer
        interval: 450
        onTriggered: if (capsule.hovered && !sidebar.open) sidebar.hoverOpen()
    }

    Timer {
        id: lingerTimer
        onTriggered: {
            if (card.hovered) {
                restart();
                return;
            }
            shell.lingering = false;
        }
    }

    // hello carries the HUD settings, so wait for it before deciding on the start-up sequence
    Timer { id: bootLater; interval: 900; onTriggered: if (Backend.hudBoot) sidebar.startBoot() }

    PointerOverlay {}

    PanelWindow {
        id: top

        readonly property bool left: Backend.position === "top-left"

        color: "transparent"
        anchors { top: true; right: !top.left; left: top.left }
        implicitWidth: card.width + Theme.edgeMargin * 2
        implicitHeight: 620
        exclusionMode: ExclusionMode.Ignore
        WlrLayershell.namespace: "nexus"
        WlrLayershell.layer: WlrLayer.Top
        WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

        // only the capsule and the card take clicks; the rest is see-through
        mask: Region {
            Region {
                x: Math.floor(capsule.x); y: Math.floor(capsule.y)
                width: capsule.visible ? Math.ceil(capsule.width) : 0
                height: capsule.visible ? Math.ceil(capsule.height) : 0
            }
            Region {
                intersection: Intersection.Combine
                x: Math.floor(card.x); y: Math.floor(card.y)
                width: card.visible ? Math.ceil(card.width) : 0
                height: card.visible ? Math.ceil(card.height) : 0
            }
        }

        Capsule {
            id: capsule
            visible: !Backend.islandPresent
            y: Theme.capsuleTop
            x: top.left ? Theme.edgeMargin : top.width - width - Theme.edgeMargin
            // a click pins a hover-opened panel instead of closing it
            onOpenPanel: sidebar.peeking ? sidebar.pin() : sidebar.toggle()
            onHoveredChanged: {
                sidebar.capsuleHovered = hovered;
                if (hovered) hoverOpenTimer.restart();
                else hoverOpenTimer.stop();
            }
            onTogglePeek: {
                shell.peek = !shell.peek;
                if (!shell.peek) shell.lingering = false;
            }
        }

        DropCard {
            id: card
            y: capsule.visible ? capsule.y + capsule.height + 8 : Theme.capsuleTop
            x: top.left ? Theme.edgeMargin : top.width - width - Theme.edgeMargin
            shown: shell.cardWanted
            onDismiss: {
                shell.peek = false;
                shell.lingering = false;
                shell.dismissed = true;
            }
            onOpenPanel: {
                shell.peek = false;
                shell.lingering = false;
                sidebar.summon(false);
            }
        }
    }

    // the fullscreen HUD (it replaced the sidebar; the id stays so the capsule and card work as before)
    Hud {
        id: sidebar
    }

    IpcHandler {
        target: "nexus"

        function toggle(): void { sidebar.toggle(); }
        function open(): void { sidebar.summon(false); }
        function close(): void { sidebar.close(); }
        function hud(): void { sidebar.toggle(); }
        function boot(): void { sidebar.startBoot(); }
        function talk(): void { Backend.talk(); }
        // explain / fix / summarise the highlighted text, answer in the panel (SUPER+X)
        function explain(): void {
            sidebar.show("chat");
            sidebar.pin();
            Backend.explainSelection();
        }
        function cancel(): void { Backend.cancel(); }
        function peek(): void { shell.peek = !shell.peek; }
        function commands(): void { sidebar.show("commands"); }
        function page(name: string): void { sidebar.show(name); }
        // microphone: toggleMic for a keybind; mute / unmute when you want a fixed state
        function toggleMic(): void { Backend.setVoice(!Backend.voiceRunning); }
        function mute(): void { Backend.setVoice(false); }
        function unmute(): void { Backend.setVoice(true); }
        // personality + voice preset: mode cute | normal | toggle
        function mode(name: string): void { Backend.setMode(name); }
        function toggleMode(): void { Backend.setMode("toggle"); }
    }
}
