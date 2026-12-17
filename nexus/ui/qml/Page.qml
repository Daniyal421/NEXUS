import QtQuick
import QtQuick.Layouts
import "."

// Common page chrome: title, optional actions row, content.
ColumnLayout {
    id: page
    property string title: ""
    property string subtitle: ""
    default property alias content: body.data
    property alias actions: actionRow.data
    spacing: 12
    RowLayout {
        Layout.fillWidth: true
        ColumnLayout {
            spacing: 2; Layout.fillWidth: true
            Text { text: page.title; color: Theme.text; font.pixelSize: 18; font.weight: Font.DemiBold }
            Text { visible: page.subtitle.length > 0; text: page.subtitle; color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
        }
        RowLayout { id: actionRow; spacing: 6 }
    }
    ColumnLayout { id: body; Layout.fillWidth: true; Layout.fillHeight: true; spacing: 10 }
}
