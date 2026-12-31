pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// Small UI sounds (open, listen, done, error, boot), made for NEXUS. Off with ui.hud_sounds = false.
Singleton {
    id: sfx
    readonly property string dir: Qt.resolvedUrl("sounds").toString().replace("file://", "")
    property double _last: 0
    function play(name) {
        if (!Backend.hudSounds) return;
        const now = Date.now();
        if (now - _last < 120) return;          // never stack sounds
        _last = now;
        player.command = ["sh", "-c", "command -v pw-play >/dev/null && exec pw-play \"$1\" || exec paplay \"$1\"", "sfx", sfx.dir + "/" + name + ".wav"];
        player.running = false;
        player.running = true;
    }
    Process { id: player }
}
