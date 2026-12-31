import QtQuick
import QtQuick.Layouts

Flickable {
    id: page
    contentHeight: col.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    function stateColor(s) {
        if (s === "completed") return Theme.green;
        if (s === "failed" || s === "interrupted") return Theme.red;
        if (s === "cancelled") return Theme.textTertiary;
        if (s === "awaiting_approval") return Theme.yellow;
        return Theme.accent;
    }

    Column {
        id: col
        width: page.width
        spacing: 16

        Text {
            text: "RIGHT NOW"
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 10
            font.weight: Font.Bold
            font.letterSpacing: 1.2
        }
        Text {
            visible: Backend.steps.count === 0
            text: Backend.working ? "Thinking…" : "Nothing running."
            color: Theme.textSecondary
            font.family: Theme.font
            font.pixelSize: 12
        }
        Steps { width: parent.width; maxRows: 20 }

        Text {
            text: "RECENT TASKS"
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 10
            font.weight: Font.Bold
            font.letterSpacing: 1.2
        }
        Text {
            visible: Backend.tasks.count === 0
            text: "Multi-step requests show up here."
            color: Theme.textSecondary
            font.family: Theme.font
            font.pixelSize: 12
        }
        Repeater {
            model: Backend.tasks
            Rectangle {
                required property string goal
                required property string status
                required property int steps
                required property string error
                width: col.width
                height: taskCol.implicitHeight + 18
                radius: Theme.rM
                color: Theme.glass
                border.width: 1
                border.color: Theme.glassRim
                Column {
                    id: taskCol
                    x: 12; y: 9
                    width: parent.width - 24
                    spacing: 3
                    Text {
                        width: parent.width
                        text: goal
                        color: Theme.textPrimary
                        wrapMode: Text.Wrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        font.family: Theme.font
                        font.pixelSize: 12
                    }
                    Row {
                        spacing: 6
                        Rectangle { width: 7; height: 7; radius: 4; color: page.stateColor(status); anchors.verticalCenter: parent.verticalCenter }
                        Text {
                            text: status.replace("_", " ") + " · " + steps + (steps === 1 ? " step" : " steps")
                            color: Theme.textSecondary
                            font.family: Theme.font
                            font.pixelSize: 10
                        }
                    }
                    Text {
                        width: parent.width
                        visible: error !== ""
                        text: error
                        color: Theme.redSoft
                        wrapMode: Text.Wrap
                        font.family: Theme.font
                        font.pixelSize: 10
                    }
                }
            }
        }

        Text {
            text: "COMPONENTS"
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 10
            font.weight: Font.Bold
            font.letterSpacing: 1.2
        }
        Repeater {
            model: Backend.health
            Row {
                required property string name
                required property string status
                required property string detail
                width: col.width
                spacing: 8
                Rectangle {
                    width: 7; height: 7; radius: 4
                    anchors.verticalCenter: parent.verticalCenter
                    color: status === "ok" ? Theme.green : status === "degraded" ? Theme.yellow
                         : status === "unavailable" ? Theme.red : Theme.textTertiary
                }
                Text {
                    width: 78
                    text: name
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 11
                }
                Text {
                    width: parent.width - 100
                    text: detail
                    elide: Text.ElideRight
                    color: Theme.textSecondary
                    font.family: Theme.font
                    font.pixelSize: 11
                }
            }
        }
    }
}
