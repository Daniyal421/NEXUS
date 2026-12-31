import QtQuick

// The always-there pill in the top strip, built from the same black matte
// material and height as the tide island. It grows to say what NEXUS is doing.
Rectangle {
    id: capsule

    signal openPanel()
    signal togglePeek()

    property bool hovered: mouse.containsMouse
    readonly property bool showStop: Backend.working || Backend.speaking
    readonly property string label: {
        if (!Backend.online) return hovered ? Backend.name + " offline" : "";
        if (Backend.approval) return "Needs your OK";
        if (Backend.listening) return "Listening";
        if (Backend.speaking) return "Speaking";
        if (Backend.working) return Backend.currentStep || "Thinking";
        if (hovered) return Backend.voiceRunning ? "Say “" + Backend.wakeWord + "”" : "Voice off";
        return "";
    }
    readonly property bool showWave: Backend.listening || Backend.speaking

    height: Theme.capsuleHeight
    radius: height / 2
    color: Theme.black
    width: Math.max(height, content.implicitWidth + (label === "" && !showWave && (Backend.voiceRunning || !Backend.online) ? 0 : 26))
    clip: true

    Behavior on width { NumberAnimation { duration: Theme.morph; easing.type: Easing.OutQuint } }

    AdaptiveSurface {
        anchors.fill: parent
        radius: capsule.radius
        intensity: 1.1
    }

    Row {
        id: content
        anchors.centerIn: parent
        spacing: 8

        Orb {
            anchors.verticalCenter: parent.verticalCenter
            size: 13
        }

        Text {
            anchors.verticalCenter: parent.verticalCenter
            visible: Backend.online && !Backend.voiceRunning
            text: Theme.iMicOff
            color: Theme.redSoft
            font.family: Theme.font
            font.pixelSize: 11
        }

        Wave {
            anchors.verticalCenter: parent.verticalCenter
            visible: capsule.showWave
            level: Backend.listening ? Backend.micLevel : Backend.ttsLevel
            color: Backend.listening ? Theme.accentSoft : Theme.textPrimary
        }

        Text {
            id: labelText
            anchors.verticalCenter: parent.verticalCenter
            visible: text !== ""
            text: capsule.label
            width: Math.min(implicitWidth, 230)
            elide: Text.ElideRight
            color: Backend.approval ? Theme.yellow : Theme.textPrimary
            font.family: Theme.font
            font.pixelSize: 12
            font.weight: Font.DemiBold

            SequentialAnimation on opacity {
                running: labelText.visible && Backend.working && !Backend.approval && Theme.motion > 0.5
                loops: Animation.Infinite
                NumberAnimation { to: 0.55; duration: 700; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1; duration: 700; easing.type: Easing.InOutSine }
                onStopped: labelText.opacity = 1
            }
        }

        // stop / cancel
        Rectangle {
            visible: capsule.showStop
            anchors.verticalCenter: parent.verticalCenter
            width: 22; height: 22; radius: 11
            color: stopMouse.containsMouse ? Theme.moduleActive : Theme.module
            Text {
                anchors.centerIn: parent
                text: Theme.iStop
                font.family: Theme.font
                font.pixelSize: 9
                color: Theme.textPrimary
            }
            MouseArea {
                id: stopMouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: Backend.cancel()
            }
        }
    }

    MouseArea {
        id: mouse
        anchors.fill: parent
        z: -1
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
        onClicked: event => {
            if (event.button === Qt.RightButton)
                Backend.talk();
            else if (event.button === Qt.MiddleButton)
                capsule.togglePeek();
            else
                capsule.openPanel();
        }
    }
}
