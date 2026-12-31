import QtQuick
import QtQuick.Layouts

// Agent mode: give NEXUS a goal, watch the plan and every action live, pause or stop it.
Flickable {
    id: page
    contentHeight: col.implicitHeight + 20
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    property string openId: ""   // the run whose log is expanded
    readonly property var current: {
        if (openId !== "")
            for (let i = 0; i < Backend.agents.length; i++)
                if (Backend.agents[i].id === openId) return Backend.agents[i];
        return Backend.activeAgent || (Backend.agents.length ? Backend.agents[0] : null);
    }

    function stateColor(s) {
        if (s === "done") return Theme.green;
        if (s === "failed") return Theme.red;
        if (s === "stopped" || s === "skipped") return Theme.textTertiary;
        if (s === "paused") return Theme.yellow;
        return Theme.accent;
    }
    function stepMark(s) {
        return s === "done" ? "✓" : s === "failed" ? "✗" : s === "running" ? "▸" : s === "skipped" ? "–" : "○";
    }
    function clock(t) {
        const d = new Date(t * 1000);
        return ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2) + ":" + ("0" + d.getSeconds()).slice(-2);
    }

    Column {
        id: col
        width: page.width
        spacing: 14

        // ── new goal ────────────────────────────────────────────────
        Rectangle {
            width: parent.width
            height: Math.max(goalInput.implicitHeight, goalHint.visible ? goalHint.implicitHeight : 0, startBtn.height) + 22
            radius: Theme.rM
            color: Theme.glass
            border.width: 1
            border.color: Theme.glassRim
            TextEdit {
                id: goalInput
                x: 14; y: 11
                width: parent.width - 28 - startBtn.width - 8
                wrapMode: TextEdit.Wrap
                color: Theme.textPrimary
                font.family: Theme.font
                font.pixelSize: 12
                Text {
                    id: goalHint
                    visible: goalInput.text === ""
                    text: "Give the agent a goal… e.g. “find three budget mechanical keyboards and save a comparison to ~/Documents/keyboards.md”"
                    width: parent.width
                    wrapMode: Text.Wrap
                    color: Theme.textTertiary
                    font: goalInput.font
                }
            }
            IconButton {
                id: startBtn
                anchors.right: parent.right
                anchors.rightMargin: 8
                anchors.verticalCenter: parent.verticalCenter
                icon: Theme.iPlay
                text: "Start"
                fill: Theme.accent
                fillHover: Theme.accentSoft
                onClicked: {
                    if (goalInput.text.trim().length < 5) return;
                    Backend.agentCommand("start", "", goalInput.text.trim());
                    goalInput.text = "";
                    page.openId = "";
                }
            }
        }

        Text {
            visible: page.current === null
            width: parent.width
            text: "Agent mode works through multi-step goals in the background: it plans, uses apps, files, the browser and the terminal, and recovers when a step fails. Risky actions still ask you. You can also say “work on this in the background: …”."
            wrapMode: Text.Wrap
            color: Theme.textSecondary
            font.family: Theme.font
            font.pixelSize: 12
        }

        // ── the run ─────────────────────────────────────────────────
        Rectangle {
            visible: page.current !== null
            width: parent.width
            height: runCol.implicitHeight + 24
            radius: Theme.rM
            color: Theme.glass
            border.width: 1
            border.color: Theme.glassRim

            Column {
                id: runCol
                x: 12; y: 12
                width: parent.width - 24
                spacing: 10

                Row {
                    width: parent.width
                    spacing: 8
                    Rectangle {
                        width: 8; height: 8; radius: 4
                        anchors.verticalCenter: parent.verticalCenter
                        color: page.current ? page.stateColor(page.current.state) : Theme.accent
                    }
                    Text {
                        width: parent.width - 16
                        text: page.current ? page.current.goal : ""
                        wrapMode: Text.Wrap
                        color: Theme.textPrimary
                        font.family: Theme.font
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                    }
                }
                Text {
                    text: page.current ? page.current.state.toUpperCase() + (page.current.model ? "  ·  " + page.current.model : "") : ""
                    color: page.current ? page.stateColor(page.current.state) : Theme.textTertiary
                    font.family: Theme.font
                    font.pixelSize: 10
                    font.weight: Font.Bold
                    font.letterSpacing: 1.1
                }

                // plan
                Repeater {
                    model: page.current ? page.current.steps : []
                    Row {
                        required property var modelData
                        required property int index
                        width: runCol.width
                        spacing: 8
                        Text {
                            text: page.stepMark(modelData.state)
                            color: page.stateColor(modelData.state)
                            font.family: Theme.font
                            font.pixelSize: 12
                            font.weight: Font.Bold
                        }
                        Column {
                            width: runCol.width - 20
                            Text {
                                width: parent.width
                                text: (index + 1) + ". " + modelData.text
                                wrapMode: Text.Wrap
                                color: modelData.state === "running" ? Theme.textPrimary : Theme.textSecondary
                                font.family: Theme.font
                                font.pixelSize: 12
                            }
                            Text {
                                visible: modelData.result !== ""
                                width: parent.width
                                text: modelData.result
                                wrapMode: Text.Wrap
                                maximumLineCount: 3
                                elide: Text.ElideRight
                                color: Theme.textTertiary
                                font.family: Theme.font
                                font.pixelSize: 10
                            }
                        }
                    }
                }

                Text {
                    visible: page.current && page.current.report !== ""
                    width: parent.width
                    text: page.current ? page.current.report : ""
                    wrapMode: Text.Wrap
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 12
                }

                // controls
                Row {
                    spacing: 8
                    visible: page.current && ["planning", "running", "paused"].indexOf(page.current.state) >= 0
                    IconButton {
                        icon: page.current && page.current.state === "paused" ? Theme.iPlay : Theme.iPause
                        text: page.current && page.current.state === "paused" ? "Resume" : "Pause"
                        onClicked: Backend.agentCommand(page.current.state === "paused" ? "resume" : "pause", page.current.id)
                    }
                    IconButton {
                        icon: Theme.iStop
                        text: "Stop"
                        fill: Theme.red
                        fillHover: Theme.redSoft
                        onClicked: Backend.agentCommand("stop", page.current.id)
                    }
                }

                // action log
                Text {
                    text: "ACTION LOG"
                    color: Theme.textTertiary
                    font.family: Theme.font
                    font.pixelSize: 10
                    font.weight: Font.Bold
                    font.letterSpacing: 1.2
                }
                Repeater {
                    model: page.current ? page.current.log.slice().reverse().slice(0, 40) : []
                    Text {
                        required property var modelData
                        width: runCol.width
                        text: page.clock(modelData.t) + "  " + modelData.text
                        wrapMode: Text.Wrap
                        color: modelData.kind === "action" ? Theme.textPrimary
                             : modelData.ok === false || modelData.kind === "error" ? Theme.redSoft : Theme.textSecondary
                        font.family: "monospace"
                        font.pixelSize: 10
                    }
                }
            }
        }

        // ── scheduled goals ─────────────────────────────────────────
        Text {
            visible: Backend.agentSchedules.length > 0
            text: "SCHEDULED"
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 10
            font.weight: Font.Bold
            font.letterSpacing: 1.2
        }
        Repeater {
            model: Backend.agentSchedules
            Rectangle {
                required property var modelData
                width: col.width
                height: Math.max(schedText.implicitHeight + 16, 34)
                radius: Theme.rM
                color: Theme.glass
                border.width: 1
                border.color: Theme.glassRim
                Text {
                    id: schedText
                    x: 12
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - 60
                    text: modelData.text
                    wrapMode: Text.Wrap
                    color: Theme.textSecondary
                    font.family: Theme.font
                    font.pixelSize: 11
                }
                Text {
                    anchors.right: parent.right
                    anchors.rightMargin: 12
                    anchors.verticalCenter: parent.verticalCenter
                    text: Theme.iClose
                    color: delHover.containsMouse ? Theme.red : Theme.textTertiary
                    font.family: Theme.font
                    font.pixelSize: 12
                    MouseArea {
                        id: delHover
                        anchors.fill: parent
                        anchors.margins: -6
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: Backend.agentCommand("unschedule", modelData.id)
                    }
                }
            }
        }

        // ── earlier runs ────────────────────────────────────────────
        Text {
            visible: Backend.agents.length > 1
            text: "EARLIER RUNS"
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 10
            font.weight: Font.Bold
            font.letterSpacing: 1.2
        }
        Repeater {
            model: Backend.agents.filter(r => !page.current || r.id !== page.current.id)
            Rectangle {
                required property var modelData
                width: col.width
                height: earlier.implicitHeight + 16
                radius: Theme.rM
                color: hov.containsMouse ? Theme.moduleHover : Theme.module
                Text {
                    id: earlier
                    x: 12; y: 8
                    width: parent.width - 24
                    text: modelData.goal
                    elide: Text.ElideRight
                    color: Theme.textSecondary
                    font.family: Theme.font
                    font.pixelSize: 11
                }
                Rectangle {
                    width: 6; height: 6; radius: 3
                    anchors.right: parent.right; anchors.rightMargin: 8
                    anchors.verticalCenter: parent.verticalCenter
                    color: page.stateColor(modelData.state)
                }
                MouseArea {
                    id: hov
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: page.openId = modelData.id
                }
            }
        }
    }
}
