import QtQuick

// A glass module: translucent white over the panel's tinted surface, with a hairline rim.
// accent: tinted with the wallpaper accent (selected rows, your own messages, live work).
Rectangle {
    id: g
    property bool accent: false
    property bool hovered: false
    radius: Theme.rM
    color: accent ? Theme.alpha(Theme.accent, hovered ? 0.2 : 0.14) : (hovered ? Theme.glassHover : Theme.glass)
    border.width: 1
    border.color: accent ? Theme.alpha(Theme.accent, 0.34) : Theme.glassRim
    Behavior on color { ColorAnimation { duration: Theme.fast } }
}
