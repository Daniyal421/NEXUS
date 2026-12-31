import QtQuick
import QtQuick.Layouts

// Phone: Away mode, pairing the NEXUS phone app (QR code), and the phones that can reach NEXUS.
Flickable {
    id: page
    contentHeight: col.implicitHeight + 20
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    readonly property var away: Backend.away || ({ on: false })
    readonly property var remote: Backend.remote || ({ enabled: false, running: false, devices: [] })
    readonly property var pairing: Backend.remotePair
    property int secsLeft: 0

    function ago(ms) {
        if (!ms) return "never";
        const m = Math.round((Date.now() - ms) / 60000);
        return m < 1 ? "just now" : m < 60 ? m + " min ago" : m < 1440 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " d ago";
    }

    Timer {  // pairing code countdown
        interval: 1000; repeat: true; running: page.pairing !== null && page.secsLeft > 0
        onTriggered: { page.secsLeft -= 1; if (page.secsLeft <= 0) Backend.remotePair = null; }
    }
    onPairingChanged: if (pairing) secsLeft = pairing.seconds || 300

    component Card: Rectangle {
        default property alias content: inner.data
        width: col.width
        height: inner.implicitHeight + 28
        radius: Theme.rM
        color: Theme.glass
        border.width: 1
        border.color: Theme.glassRim
        Column { id: inner; x: 14; y: 14; width: parent.width - 28; spacing: 8 }
    }
    component Label: Text {
        width: parent ? parent.width : 0
        wrapMode: Text.Wrap
        color: Theme.textSecondary
        font.family: Theme.font
        font.pixelSize: 11
    }
    component Btn: Rectangle {
        property string label: ""
        property bool primary: false
        property color fg: primary ? "#ffffff" : Theme.textPrimary
        signal clicked()
        height: 30
        width: bt.implicitWidth + 26
        radius: Theme.rM
        color: primary ? (bh.containsMouse ? Qt.lighter(Theme.accent, 1.15) : Theme.accent) : (bh.containsMouse ? Theme.moduleHover : Theme.moduleActive)
        Text { id: bt; anchors.centerIn: parent; text: parent.label; color: parent.fg; font.family: Theme.font; font.pixelSize: 11; font.weight: Font.DemiBold }
        MouseArea { id: bh; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: parent.clicked() }
    }

    Column {
        id: col
        width: page.width
        spacing: 12

        // ── Away mode ───────────────────────────────────────────────
        Rectangle {
            width: col.width
            height: awayCol.implicitHeight + 30
            radius: Theme.rM
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: page.away.on ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.30) : Theme.module }
                GradientStop { position: 1; color: page.away.on ? Qt.rgba(Theme.accent2.r, Theme.accent2.g, Theme.accent2.b, 0.20) : Theme.module }
            }
            border.width: 1
            border.color: page.away.on ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.55) : Theme.hairline
            Behavior on border.color { ColorAnimation { duration: 220 } }

            Column {
                id: awayCol
                x: 15; y: 15
                width: parent.width - 30
                spacing: 8
                RowLayout {
                    width: parent.width
                    spacing: 10
                    Text { text: Theme.iMoon; color: page.away.on ? Theme.accentSoft : Theme.textSecondary; font.family: Theme.mono; font.pixelSize: 18 }
                    Column {
                        Layout.fillWidth: true
                        spacing: 2
                        Text { text: "Away mode"; color: Theme.textPrimary; font.family: Theme.font; font.pixelSize: 13; font.weight: Font.DemiBold }
                        Text {
                            width: parent.width
                            wrapMode: Text.Wrap
                            text: page.away.on ? "On since " + new Date(page.away.since).toTimeString().slice(0, 5)
                                                 + (page.away.agentsRunning ? "  ·  " + page.away.agentsRunning + " agent(s) working" : "")
                                               : "Minimum power. " + Backend.name + " and agents keep running for your phone."
                            color: Theme.textSecondary; font.family: Theme.font; font.pixelSize: 10
                        }
                    }
                    // switch
                    Rectangle {
                        width: 44; height: 26; radius: Theme.rS
                        color: page.away.on ? Theme.green : Theme.moduleActive
                        Behavior on color { ColorAnimation { duration: 180 } }
                        Rectangle {
                            width: 20; height: 20; radius: Theme.rS; y: 3
                            x: page.away.on ? 21 : 3
                            color: "#ffffff"
                            Behavior on x { NumberAnimation { duration: 180; easing.type: Easing.OutBack } }
                        }
                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: Backend.send({ cmd: "away", on: !page.away.on }) }
                    }
                }
                Flow {
                    width: parent.width
                    spacing: 6
                    visible: page.away.on && (page.away.steps || []).length > 0
                    Repeater {
                        model: page.away.steps || []
                        Rectangle {
                            height: 22; radius: Theme.rS
                            width: st.implicitWidth + 16
                            color: "#55000000"
                            Text { id: st; anchors.centerIn: parent; text: modelData; color: Theme.textSecondary; font.family: Theme.font; font.pixelSize: 10 }
                        }
                    }
                }
                Label {
                    visible: !page.away.on
                    text: "Power-saver profile · screen dimmed and locked · mic off · GPU idle · lid can close · agents pause below "
                          + (page.away.minBattery || 20) + "% battery. Unlock the laptop to come back."
                    color: Theme.textTertiary
                    font.pixelSize: 10
                }
            }
        }

        // ── the phone app ───────────────────────────────────────────
        Card {
            RowLayout {
                width: parent.width
                Text { text: Theme.iPhone + "   Phone app"; color: Theme.textPrimary; font.family: Theme.font; font.pixelSize: 13; font.weight: Font.DemiBold; Layout.fillWidth: true }
                Rectangle {
                    Layout.preferredHeight: 20; radius: Theme.rS; Layout.preferredWidth: badge.implicitWidth + 14
                    color: page.remote.running ? Qt.rgba(0.2, 0.78, 0.35, 0.18) : Theme.moduleActive
                    Text { id: badge; anchors.centerIn: parent; text: page.remote.running ? (page.remote.listen === "lan" ? "LAN" : "Tailscale") : "off"
                           color: page.remote.running ? Theme.green : Theme.textTertiary; font.family: Theme.font; font.pixelSize: 9; font.weight: Font.Bold }
                }
            }
            Label {
                visible: !page.remote.running
                text: "Chat, talk, run agents and add to memory from your iPhone, over your own private network. "
                      + "Run  nexus --setup-phone  in a terminal (it asks before changing anything), then restart NEXUS."
            }
            Label {
                visible: page.remote.running
                text: (page.remote.url || "") + "\nOpen it on the iPhone in Safari → Share → Add to Home Screen."
                color: Theme.textTertiary
                font.pixelSize: 10
            }
            Btn {
                visible: page.remote.running && page.pairing === null
                primary: true
                label: Theme.iPlus + "  Pair a phone"
                onClicked: Backend.send({ cmd: "remote", action: "pair" })
            }

            // pairing: QR + code
            Column {
                visible: page.pairing !== null
                width: parent.width
                spacing: 8
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 172; height: 172; radius: Theme.rM
                    color: "#ffffff"
                    visible: page.pairing !== null && page.pairing.qr !== ""
                    Image {
                        anchors.centerIn: parent
                        width: 156; height: 156
                        source: page.pairing ? page.pairing.qr : ""
                        smooth: false
                        fillMode: Image.PreserveAspectFit
                    }
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: page.pairing ? page.pairing.code : ""
                    color: Theme.accentSoft
                    font.family: Theme.font
                    font.pixelSize: 22
                    font.letterSpacing: 4
                    font.weight: Font.Bold
                }
                Label {
                    horizontalAlignment: Text.AlignHCenter
                    text: "Scan with the iPhone camera, or type the code in the NEXUS app.\nWorks once · "
                          + Math.floor(page.secsLeft / 60) + ":" + String(page.secsLeft % 60).padStart(2, "0") + " left"
                    color: Theme.textTertiary
                    font.pixelSize: 10
                }
                Btn { anchors.horizontalCenter: parent.horizontalCenter; label: "Cancel"; onClicked: Backend.remotePair = null }
            }
        }

        // ── paired phones ───────────────────────────────────────────
        Card {
            visible: (page.remote.devices || []).length > 0
            Text { text: "Paired phones"; color: Theme.textPrimary; font.family: Theme.font; font.pixelSize: 12; font.weight: Font.DemiBold }
            Repeater {
                model: page.remote.devices || []
                Rectangle {
                    width: parent.width
                    height: 54
                    radius: Theme.rM
                    color: Theme.moduleActive
                    readonly property bool online: (page.remote.connected || []).indexOf(modelData.id) >= 0
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 10
                        Rectangle { width: 8; height: 8; radius: 4; color: parent.parent.online ? Theme.green : Theme.textTertiary }
                        Column {
                            Layout.fillWidth: true
                            spacing: 2
                            Text { text: modelData.name; color: Theme.textPrimary; font.family: Theme.font; font.pixelSize: 12 }
                            Text {
                                text: (parent.parent.parent.online ? "connected" : "last seen " + page.ago(modelData.lastSeen))
                                      + "  ·  " + (modelData.canApprove ? "can approve" : "can't approve")
                                color: Theme.textSecondary; font.family: Theme.font; font.pixelSize: 10
                            }
                        }
                        Text {
                            text: modelData.canApprove ? Theme.iCheck : Theme.iWarn
                            color: ah.containsMouse ? Theme.textPrimary : Theme.textSecondary
                            font.family: Theme.font; font.pixelSize: 13
                            MouseArea { id: ah; anchors.fill: parent; anchors.margins: -6; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: Backend.send({ cmd: "remote", action: "approvals", id: modelData.id, on: !modelData.canApprove }) }
                        }
                        Text {
                            text: Theme.iTrash
                            color: dh.containsMouse ? Theme.redSoft : Theme.textTertiary
                            font.family: Theme.font; font.pixelSize: 13
                            MouseArea { id: dh; anchors.fill: parent; anchors.margins: -6; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: Backend.send({ cmd: "remote", action: "revoke", id: modelData.id }) }
                        }
                    }
                }
            }
            Label {
                text: Theme.iCheck + " = may approve actions " + Backend.name + " asks about (each is logged). Click to switch; " + Theme.iTrash + " unpairs."
                color: Theme.textTertiary
                font.pixelSize: 10
            }
        }
    }
}
