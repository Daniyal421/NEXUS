import QtQuick
import QtQuick.Controls
import "."

TextField {
    id: f
    color: Theme.text
    placeholderTextColor: Theme.faint
    selectByMouse: true
    font.pixelSize: 13
    padding: 9
    background: Rectangle {
        radius: 9; color: Theme.bg
        border.color: f.activeFocus ? Theme.accent : Theme.line
    }
}
