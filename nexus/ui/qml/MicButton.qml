import QtQuick
import QtQuick.Controls
import "."

// Microphone toggle drawn as vector shapes (emoji fonts vary between systems).
AbstractButton {
    id: b
    property bool on: false
    property string tip: ""
    implicitWidth: 32; implicitHeight: 32
    hoverEnabled: true
    Accessible.name: tip
    readonly property color ink: on ? Theme.accent : (hovered ? Theme.text : Theme.muted)
    background: Rectangle { radius: 9; color: b.down ? Theme.line : (b.hovered ? Theme.raised : "transparent") }
    contentItem: Item {
        Rectangle { x: 12; y: 7; width: 8; height: 12; radius: 4; color: b.on ? b.ink : "transparent"; border.color: b.ink; border.width: 1.5 }
        Rectangle { x: 9; y: 13; width: 14; height: 9; radius: 7; color: "transparent"; border.color: b.ink; border.width: 1.5
                    Rectangle { anchors.top: parent.top; width: parent.width; height: 4; color: Theme.bg; opacity: 1; visible: false } }
        Rectangle { x: 15.25; y: 22; width: 1.5; height: 3; color: b.ink }
        Rectangle { visible: !b.on; x: 6; y: 15; width: 20; height: 1.5; rotation: -45; color: Theme.danger }
    }
    ToolTip.visible: hovered && tip.length > 0
    ToolTip.text: tip
    ToolTip.delay: 500
}
