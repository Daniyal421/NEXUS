import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io

// Searchable list of things to say. Clicking one puts it in the chat box
// (it is never sent on its own — edit the details, then press Enter).
ColumnLayout {
    id: page
    spacing: 10

    signal picked(string text)

    property var groups: []
    property var shortcuts: []
    readonly property string query: search.text.trim().toLowerCase()

    FileView {
        path: Quickshell.shellPath("commands.json")
        onLoaded: {
            try {
                const data = JSON.parse(text());
                page.groups = data.groups || [];
                page.shortcuts = data.shortcuts || [];
            } catch (e) {
                console.warn("commands.json:", e);
            }
        }
    }

    function matches(item) {
        if (query === "") return true;
        return (item.say + " " + item.does + " " + item.tools.join(" ")).toLowerCase().indexOf(query) >= 0;
    }

    Rectangle {
        Layout.fillWidth: true
        height: 36
        radius: Theme.rM
        color: Theme.glass
        border.width: 1
        border.color: Theme.glassRim
        Text {
            x: 14
            anchors.verticalCenter: parent.verticalCenter
            text: Theme.iSearch
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 12
        }
        TextInput {
            id: search
            x: 36
            width: parent.width - 50
            anchors.verticalCenter: parent.verticalCenter
            color: Theme.textPrimary
            font.family: Theme.font
            font.pixelSize: 12
            clip: true
            Text {
                visible: search.text === ""
                text: "Search — e.g. email, tab, volume, file"
                color: Theme.textTertiary
                font: search.font
            }
        }
    }

    Flickable {
        Layout.fillWidth: true
        Layout.fillHeight: true
        contentHeight: content.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: content
            width: parent.width
            spacing: 16

            Repeater {
                model: page.groups
                Column {
                    id: group
                    required property var modelData
                    readonly property var visibleItems: modelData.items.filter(i => page.matches(i))
                    width: content.width
                    spacing: 6
                    visible: visibleItems.length > 0

                    Text {
                        text: group.modelData.icon + "  " + group.modelData.section.toUpperCase()
                        color: Theme.textTertiary
                        font.family: Theme.font
                        font.pixelSize: 10
                        font.weight: Font.Bold
                        font.letterSpacing: 1.2
                    }

                    Repeater {
                        model: group.visibleItems
                        Rectangle {
                            id: row
                            required property var modelData
                            width: group.width
                            height: rowCol.implicitHeight + 18
                            radius: Theme.rM
                            color: rowMouse.containsMouse ? Theme.moduleHover : Theme.module
                            Behavior on color { ColorAnimation { duration: Theme.fast } }

                            Column {
                                id: rowCol
                                x: 12; y: 9
                                width: parent.width - 24
                                spacing: 3
                                Text {
                                    width: parent.width
                                    text: row.modelData.say.startsWith("(") ? row.modelData.say : "“" + row.modelData.say + "”"
                                    color: Theme.textPrimary
                                    wrapMode: Text.Wrap
                                    font.family: Theme.font
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    width: parent.width
                                    text: row.modelData.does
                                    color: Theme.textSecondary
                                    wrapMode: Text.Wrap
                                    font.family: Theme.font
                                    font.pixelSize: 11
                                }
                                Text {
                                    width: parent.width
                                    visible: row.modelData.asks !== ""
                                    text: Theme.iWarn + "  " + row.modelData.asks
                                    color: Theme.yellow
                                    opacity: 0.8
                                    wrapMode: Text.Wrap
                                    font.family: Theme.font
                                    font.pixelSize: 10
                                }
                            }
                            MouseArea {
                                id: rowMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    const say = row.modelData.say;
                                    if (say.startsWith("("))
                                        return;
                                    page.picked(say.split("  /  ")[0]);
                                }
                            }
                        }
                    }
                }
            }

            // capsule + keyboard
            Column {
                width: content.width
                spacing: 6
                visible: page.query === ""
                Text {
                    text: Theme.iBolt + "  CAPSULE & KEYS"
                    color: Theme.textTertiary
                    font.family: Theme.font
                    font.pixelSize: 10
                    font.weight: Font.Bold
                    font.letterSpacing: 1.2
                }
                Repeater {
                    model: page.shortcuts
                    Row {
                        required property var modelData
                        spacing: 10
                        Text {
                            width: 170
                            text: modelData.key
                            color: Theme.textPrimary
                            wrapMode: Text.Wrap
                            font.family: Theme.font
                            font.pixelSize: 11
                        }
                        Text {
                            width: content.width - 180
                            text: modelData.does
                            color: Theme.textSecondary
                            wrapMode: Text.Wrap
                            font.family: Theme.font
                            font.pixelSize: 11
                        }
                    }
                }
            }
        }
    }
}
