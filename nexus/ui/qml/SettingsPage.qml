import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

Page {
    id: sp
    title: "Settings"
    subtitle: "Saved to ~/.config/nexus/config.toml. Everything here is a real setting the backend uses."
    property int current: 0
    Component.onCompleted: nexus.refreshSettings()

    RowLayout {
        Layout.fillWidth: true; Layout.fillHeight: true; spacing: 12
        ListView {
            Layout.preferredWidth: 160; Layout.fillHeight: true
            model: nexus.settingsPages; spacing: 2; clip: true
            delegate: ItemDelegate {
                required property var modelData
                required property int index
                width: ListView.view.width; height: 32
                highlighted: sp.current === index
                contentItem: Text { text: modelData.title; color: highlighted ? Theme.accent : Theme.text; font.pixelSize: 13; verticalAlignment: Text.AlignVCenter }
                background: Rectangle { radius: 8; color: highlighted ? Theme.raised : (hovered ? Theme.panel : "transparent") }
                onClicked: sp.current = index
            }
        }
        Rectangle { Layout.fillHeight: true; width: 1; color: Theme.line }
        ScrollView {
            id: scroller
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true
            contentWidth: availableWidth
            ColumnLayout {
                width: scroller.availableWidth; spacing: 12
                readonly property var page: nexus.settingsPages[sp.current] || ({ fields: [], id: "" })

                // model management on the AI models page
                ColumnLayout {
                    visible: parent.page.id === "models"; Layout.fillWidth: true; spacing: 6
                    Text { text: "Installed Ollama models"; color: Theme.muted; font.pixelSize: 12 }
                    Repeater {
                        model: nexus.models
                        RowLayout {
                            required property var modelData
                            Layout.fillWidth: true
                            Text { text: modelData.name; color: modelData.name === nexus.activeModel ? Theme.accent : Theme.text; font.pixelSize: 13; Layout.preferredWidth: 220; elide: Text.ElideRight }
                            Text { text: modelData.params + " · " + modelData.size; color: Theme.faint; font.pixelSize: 11; Layout.preferredWidth: 110 }
                            Text { text: modelData.caps; color: Theme.faint; font.pixelSize: 11; Layout.fillWidth: true; elide: Text.ElideRight }
                            Btn { text: modelData.name === nexus.activeModel ? "Active" : "Use"; enabled: modelData.name !== nexus.activeModel; onClicked: nexus.switchModel(modelData.name) }
                        }
                    }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }
                }
                Repeater {
                    model: parent.page.fields
                    SettingsField { required property var modelData; f: modelData; available: scroller.availableWidth; Layout.fillWidth: true }
                }
            }
        }
    }
}
