import QtQuick

// What NEXUS is doing, one row per tool call: spinner → ✓ / ✗.
Column {
    id: list

    property int maxRows: 6
    spacing: 5

    Repeater {
        model: Backend.steps
        delegate: Row {
            required property int index
            required property string phase
            required property string summary
            visible: index >= Backend.steps.count - list.maxRows
            spacing: 8
            width: list.width

            Item {
                width: 14; height: 14
                anchors.verticalCenter: parent.verticalCenter
                Canvas {
                    id: spin
                    anchors.fill: parent
                    visible: phase === "started"
                    onPaint: {
                        const ctx = getContext("2d");
                        ctx.reset();
                        ctx.lineWidth = 1.6;
                        ctx.lineCap = "round";
                        ctx.strokeStyle = Theme.accentSoft;
                        ctx.beginPath();
                        ctx.arc(7, 7, 5.5, 0, Math.PI * 1.3);
                        ctx.stroke();
                    }
                    RotationAnimation on rotation {
                        running: spin.visible
                        from: 0; to: 360; duration: 800
                        loops: Animation.Infinite
                    }
                }
                Text {
                    anchors.centerIn: parent
                    visible: phase !== "started"
                    text: phase === "completed" ? Theme.iCheck : Theme.iClose
                    color: phase === "completed" ? Theme.green : Theme.red
                    font.family: Theme.font
                    font.pixelSize: 11
                }
            }
            Text {
                width: parent.width - 22
                anchors.verticalCenter: parent.verticalCenter
                text: summary
                elide: Text.ElideRight
                color: phase === "started" ? Theme.textPrimary : Theme.textSecondary
                font.family: Theme.font
                font.pixelSize: 11
            }
        }
    }
}
