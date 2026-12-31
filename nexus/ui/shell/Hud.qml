import QtQuick
import Quickshell
import Quickshell.Wayland
import Quickshell.Hyprland

// The fullscreen HUD window.
//   summon(false)  SUPER+A / the capsule: interactive, typing goes to the chat, Esc closes
//   summon(true)   the wake word: see-through to clicks, closes itself after the reply
//   startBoot()    the start-up sequence when NEXUS comes online
PanelWindow {
    id: win

    property bool open: false
    property bool passive: false
    property bool booting: false
    property real bootP: 1
    property real shown: open ? 1 : 0
    // what the old sidebar offered the rest of the shell
    readonly property bool peeking: false
    property bool capsuleHovered: false
    function hoverOpen() {}
    function pin() { passive = false; }

    Behavior on shown { NumberAnimation { duration: Math.round(300 * Theme.motion); easing.type: Easing.OutCubic } }

    function summon(byVoice) {
        if (open && !passive) return;        // already up and interactive
        passive = byVoice;
        if (!open) Sfx.play("open");
        open = true;
        if (byVoice) autoClose.restart();   // closes once things go quiet, even if nothing was said
        else focusLater.restart();
    }
    function toggle() { if (open && !passive) close(); else summon(false); }
    function show(page) { summon(false); view.show(page || "chat"); }
    function close() { open = false; passive = false; booting = false; }
    function startBoot() {
        if (open) return;
        booting = true;
        passive = true;
        bootP = 0;
        open = true;
        Sfx.play("boot");
        bootAnim.restart();
    }

    onOpenChanged: Backend.send({ cmd: "hud", open: open })

    // the focused monitor (one HUD, where you're looking)
    screen: {
        const name = Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : "";
        for (const s of Quickshell.screens) if (s.name === name) return s;
        return Quickshell.screens[0];
    }
    visible: shown > 0.001
    color: "transparent"
    anchors { top: true; bottom: true; left: true; right: true }
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.namespace: "nexus-hud"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: open && !passive ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
    // summoned by voice: every click goes through to whatever is underneath, except on an
    // approval card. The keyboard is never taken in this mode, so typing elsewhere can't land here.
    mask: !passive ? null : Backend.approval !== null ? approvalOnly : clickThrough
    Region { id: clickThrough }
    Region { id: approvalOnly; item: view.approvalCard }

    HudView {
        id: view
        anchors.fill: parent
        opacity: win.shown
        scale: 0.985 + 0.015 * win.shown
        interactive: !win.passive
        boot: win.booting ? win.bootP : 1
        booting: win.booting
        onCloseRequested: win.close()
        focus: true
        Keys.onEscapePressed: win.close()
    }

    Timer { id: focusLater; interval: 60; onTriggered: view.focusChat() }

    SequentialAnimation {
        id: bootAnim
        NumberAnimation { target: win; property: "bootP"; from: 0; to: 1; duration: Math.round(2600 * Theme.motion); easing.type: Easing.InOutCubic }
        PauseAnimation { duration: 1400 }
        ScriptAction { script: { win.booting = false; if (win.passive) win.close(); } }
    }

    // voice-summoned: fade out a few seconds after the reply, once nothing else is happening
    readonly property bool busy: Backend.active || Backend.speaking || Backend.state === "listening" || Backend.working || Backend.approval !== null
    onBusyChanged: if (passive && open && !busy && !booting) autoClose.restart()
    Timer {
        id: autoClose
        interval: 6000
        onTriggered: if (win.passive && !win.busy && !win.booting) win.close()
    }
}
