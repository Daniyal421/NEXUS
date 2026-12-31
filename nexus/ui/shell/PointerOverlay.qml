import QtQuick
import Quickshell
import Quickshell.Wayland

// "Where do I click?": a ring around the control for a few seconds. Click-through, never takes focus.
PanelWindow {
    id: overlay
    property var spot: Backend.point

    screen: {
        const name = spot ? spot.monitor : "";
        for (let i = 0; i < Quickshell.screens.length; i++)
            if (Quickshell.screens[i].name === name) return Quickshell.screens[i];
        return Quickshell.screens.length ? Quickshell.screens[0] : null;
    }
    visible: spot !== null
    color: "transparent"
    anchors { top: true; bottom: true; left: true; right: true }
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.namespace: "nexus-pointer"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    mask: Region {}

    Rectangle {
        id: ring
        visible: overlay.spot !== null
        x: overlay.spot ? overlay.spot.x - 10 : 0
        y: overlay.spot ? overlay.spot.y - 8 : 0
        width: overlay.spot ? overlay.spot.w + 20 : 0
        height: overlay.spot ? overlay.spot.h + 16 : 0
        radius: Math.min(height / 2, 14)
        color: "transparent"
        border.width: 3
        border.color: Theme.accent
        SequentialAnimation on opacity {
            running: ring.visible
            loops: Animation.Infinite
            NumberAnimation { from: 1; to: 0.35; duration: 550; easing.type: Easing.InOutQuad }
            NumberAnimation { from: 0.35; to: 1; duration: 550; easing.type: Easing.InOutQuad }
        }
    }
    Rectangle {
        visible: ring.visible
        x: ring.x
        y: ring.y + ring.height + 6 + label.height + 8 > overlay.height ? ring.y - label.height - 14 : ring.y + ring.height + 6
        width: label.implicitWidth + 16
        height: label.implicitHeight + 8
        radius: height / 2
        color: Theme.accent
        Text {
            id: label
            anchors.centerIn: parent
            text: overlay.spot ? "here: " + overlay.spot.label : ""
            color: "white"
            font.family: Theme.font
            font.pixelSize: 12
            font.weight: Font.Bold
        }
    }
}
