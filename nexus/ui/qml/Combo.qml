import QtQuick
import QtQuick.Controls
import "."

ComboBox {
    id: c
    implicitHeight: 36
    font.pixelSize: 13
    contentItem: Text {
        leftPadding: 10; rightPadding: 26
        text: c.displayText; color: Theme.text; font: c.font
        verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight
    }
    indicator: Text { x: c.width - width - 10; anchors.verticalCenter: parent.verticalCenter; text: "▾"; color: Theme.muted; font.pixelSize: 12 }
    background: Rectangle { radius: 9; color: Theme.bg; border.color: c.activeFocus || c.popup.visible ? Theme.accent : Theme.line }
    delegate: ItemDelegate {
        required property var modelData
        required property int index
        width: c.width
        highlighted: c.highlightedIndex === index
        contentItem: Text { text: modelData === "" ? "(system default)" : modelData; color: highlighted ? Theme.accent : Theme.text; font.pixelSize: 13; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { color: highlighted ? Theme.raised : Theme.panel }
    }
    popup: Popup {
        y: c.height + 2; width: c.width; padding: 2
        implicitHeight: Math.min(contentItem.implicitHeight + 4, 300)
        contentItem: ListView { clip: true; implicitHeight: contentHeight; model: c.popup.visible ? c.delegateModel : null; currentIndex: c.highlightedIndex; ScrollIndicator.vertical: ScrollIndicator {} }
        background: Rectangle { radius: 9; color: Theme.panel; border.color: Theme.line }
    }
}
