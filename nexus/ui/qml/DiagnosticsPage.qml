import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "."

Page {
    title: "Diagnostics"
    subtitle: "Live checks of every component, resource use and the security audit log."
    actions: [ Btn { text: "Re-run checks"; onClicked: nexus.refreshDiagnostics() } ]
    readonly property var d: nexus.diagnostics

    ScrollView {
        id: sv
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; contentWidth: availableWidth
        ColumnLayout {
            width: sv.availableWidth; spacing: 14
            GridLayout {
                columns: 2; columnSpacing: 14; rowSpacing: 6; Layout.fillWidth: true
                Repeater {
                    model: (d.checks || [])
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Rectangle { width: 9; height: 9; radius: 5; color: Theme.healthColor(modelData.status) }
                        Text { text: modelData.name; color: Theme.text; font.pixelSize: 13; Layout.preferredWidth: 80 }
                        Text { text: modelData.detail; color: Theme.muted; font.pixelSize: 11; elide: Text.ElideRight; Layout.fillWidth: true
                               ToolTip.visible: ma.containsMouse; ToolTip.text: modelData.detail
                               MouseArea { id: ma; anchors.fill: parent; hoverEnabled: true } }
                    }
                }
            }
            Text { text: "Runtime components"; color: Theme.muted; font.pixelSize: 12 }
            Flow {
                Layout.fillWidth: true; spacing: 6
                Repeater { model: nexus.health; Chip { required property var modelData; text: modelData.name + ": " + modelData.status; tint: Theme.healthColor(modelData.status); ToolTip.visible: hh.containsMouse; ToolTip.text: modelData.detail; MouseArea { id: hh; anchors.fill: parent; hoverEnabled: true } } }
            }
            Text { text: "Resources"; color: Theme.muted; font.pixelSize: 12 }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.text; font.family: Theme.mono; font.pixelSize: 12
                readonly property var r: d.resources || ({})
                text: "renderer        " + nexus.graphicsApi
                      + "\nprocess memory  " + (r.process_rss_mb || "?") + " MB"
                      + "\nload average    " + (r.load_average || "?") + "  (" + (r.cpu_count || "?") + " CPUs)"
                      + "\nGPU             " + (r.gpu ? r.gpu.name + " — " + r.gpu.vram_used_mb + "/" + r.gpu.vram_total_mb + " MB VRAM, " + r.gpu.util_percent + "% util" : "not reported")
                      + "\nloaded models   " + ((r.loaded_models || []).map(function (m) { return m.name + (m.processor ? " [" + m.processor + "]" : "") }).join(", ") || "none")
                      + "\ndatabase        " + (r.database_mb || 0) + " MB"
                      + "\nversion         " + nexus.version
            }
            Text {
                visible: (d.resources && d.resources.loaded_models || []).some(function (m) { return m.processor === "CPU" })
                text: "⚠ The model is running on the CPU. Installing Ollama's CUDA build (ollama-cuda) lets it use the GPU and makes replies several times faster. See TROUBLESHOOTING.md."
                color: Theme.warn; wrapMode: Text.Wrap; font.pixelSize: 12; Layout.fillWidth: true
            }
            Text { text: "Files"; color: Theme.muted; font.pixelSize: 12 }
            Text {
                Layout.fillWidth: true; color: Theme.text; font.family: Theme.mono; font.pixelSize: 11; wrapMode: Text.WrapAnywhere
                text: Object.keys(d.paths || {}).map(function (k) { return k + ": " + d.paths[k] }).join("\n")
            }
            Text { text: "Audit log (latest first)"; color: Theme.muted; font.pixelSize: 12 }
            Repeater {
                model: d.audit || []
                Text {
                    required property var modelData
                    Layout.fillWidth: true; elide: Text.ElideRight; font.family: Theme.mono; font.pixelSize: 11
                    color: modelData.event === "denied" || modelData.ok === false || modelData.approved === false ? Theme.danger : Theme.muted
                    text: (modelData.ts || "").slice(11, 19) + "  " + (modelData.event || "") + (modelData.approved !== undefined ? (modelData.approved ? " ✓" : " ✗") : "")
                          + "  L" + (modelData.level !== undefined ? modelData.level : "?") + "  " + (modelData.tool || "") + " " + JSON.stringify(modelData.args || {}).slice(0, 120)
                }
            }
        }
    }
}
