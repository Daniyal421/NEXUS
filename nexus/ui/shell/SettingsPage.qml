import QtQuick
import Quickshell

Flickable {
    id: page
    contentHeight: col.implicitHeight
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    component Header: Text {
        color: Theme.textTertiary
        font.family: Theme.font
        font.pixelSize: 10
        font.weight: Font.Bold
        font.letterSpacing: 1.2
    }

    Column {
        id: col
        width: page.width
        spacing: 12

        Header { text: "VOICE" }
        Rectangle {
            width: col.width
            height: 56
            radius: Theme.rM
            color: Theme.glass
            border.width: 1
            border.color: Theme.glassRim
            Column {
                x: 14
                anchors.verticalCenter: parent.verticalCenter
                spacing: 2
                Text {
                    text: "Always listening for “" + Backend.wakeWord + "”"
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 12
                }
                Text {
                    text: !Backend.voiceRunning ? "Off — microphone closed"
                        : Backend.voiceMode === "sleep" ? "Waiting for the wake word"
                        : Backend.voiceMode === "followup" ? "Listening for a follow-up"
                        : "Listening"
                    color: Theme.textSecondary
                    font.family: Theme.font
                    font.pixelSize: 10
                }
            }
            // iOS-style switch
            Rectangle {
                anchors.right: parent.right
                anchors.rightMargin: 14
                anchors.verticalCenter: parent.verticalCenter
                width: 44; height: 26; radius: Theme.rS
                color: Backend.voiceRunning ? Theme.green : Theme.moduleActive
                Behavior on color { ColorAnimation { duration: Theme.fast } }
                Rectangle {
                    width: 22; height: 22; radius: Theme.rS
                    y: 2
                    x: Backend.voiceRunning ? parent.width - width - 2 : 2
                    color: "white"
                    Behavior on x { NumberAnimation { duration: Theme.medium; easing.type: Easing.OutCubic } }
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: Backend.setVoice(!Backend.voiceRunning)
                }
            }
        }

        Header { text: "HUD" }
        Repeater {
            model: [["on_wake", "Open on the wake word", "Shows over everything, clicks pass through, fades after the reply", Backend.hudOnWake],
                    ["boot", "Start-up sequence", "Plays once when NEXUS comes online", Backend.hudBoot],
                    ["sounds", "Sound effects", "Short tones on open, listen, done and error", Backend.hudSounds]]
            Rectangle {
                required property var modelData
                readonly property bool on: modelData[3]
                width: col.width
                height: 52
                radius: Theme.rM
                color: Theme.glass
                border.width: 1
                border.color: Theme.glassRim
                Column {
                    x: 14
                    width: parent.width - 80
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2
                    Text { text: modelData[1]; color: Theme.textPrimary; font.family: Theme.font; font.pixelSize: 12; font.weight: Font.DemiBold }
                    Text { width: parent.width; text: modelData[2]; color: Theme.textTertiary; font.family: Theme.font; font.pixelSize: 10; elide: Text.ElideRight }
                }
                Rectangle {
                    anchors.right: parent.right
                    anchors.rightMargin: 14
                    anchors.verticalCenter: parent.verticalCenter
                    width: 44; height: 26; radius: Theme.rS
                    color: parent.on ? Theme.green : Theme.moduleActive
                    Rectangle {
                        width: 22; height: 22; radius: Theme.rS
                        y: 2
                        x: parent.parent.on ? parent.width - width - 2 : 2
                        color: "white"
                    }
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: Backend.send({ cmd: "hud_pref", key: modelData[0], on: !parent.parent.on })
                    }
                }
            }
        }

        Header { text: "MODEL" }
        Text {
            visible: Backend.models.length === 0
            text: "Loading installed models…"
            color: Theme.textSecondary
            font.family: Theme.font
            font.pixelSize: 11
        }
        Repeater {
            model: Backend.models
            Rectangle {
                required property string modelData
                readonly property bool current: modelData === Backend.model
                width: col.width
                height: 38
                radius: Theme.rM
                color: current ? Theme.moduleActive : (m.containsMouse ? Theme.moduleHover : Theme.module)
                Text {
                    x: 14
                    anchors.verticalCenter: parent.verticalCenter
                    text: modelData
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 12
                }
                Text {
                    anchors.right: parent.right
                    anchors.rightMargin: 14
                    anchors.verticalCenter: parent.verticalCenter
                    visible: parent.current
                    text: Theme.iCheck
                    color: Theme.accent
                    font.family: Theme.font
                    font.pixelSize: 12
                }
                MouseArea {
                    id: m
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: if (!parent.current) Backend.switchModel(modelData)
                }
            }
        }

        Header { text: "MORE" }
        Row {
            spacing: 8
            IconButton {
                text: "Edit config file"
                icon: Theme.iGear
                onClicked: Backend.send({ cmd: "config" })
            }
            IconButton {
                text: "Clear chat"
                icon: Theme.iPlus
                onClicked: Backend.newConversation()
            }
        }
        Text {
            width: col.width
            wrapMode: Text.Wrap
            text: "Safety level, browser, email service, wake word and everything else live in the config file. "
                + "Changes to the model and voice above apply immediately; the rest after restarting NEXUS."
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 10
        }
        Text {
            text: "NEXUS " + Backend.version
            color: Theme.textTertiary
            font.family: Theme.font
            font.pixelSize: 10
        }
    }
}
