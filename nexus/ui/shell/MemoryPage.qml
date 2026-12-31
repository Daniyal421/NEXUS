import QtQuick
import QtQuick.Layouts

// Memory: files and notes NEXUS answers from (stored and indexed on this computer), and the facts it remembers.
Flickable {
    id: page
    contentHeight: col.implicitHeight + 20
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    property int section: 0          // 0 = files & notes, 1 = remembered facts
    property string query: ""
    property int editing: -1         // item id being renamed/tagged
    property int viewing: -1         // item id whose text is shown
    property bool noteOpen: false
    readonly property var shown: query !== "" && Backend.librarySearch && Backend.librarySearch.query === query
                                 ? Backend.librarySearch.items : Backend.library

    function kindIcon(k) { return k === "image" ? Theme.iImage : k === "note" ? Theme.iEdit : Theme.iFile; }
    function sizeText(b) { return b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : b > 1024 ? Math.round(b / 1024) + " KB" : b + " B"; }
    function search() {
        if (section === 0) { if (query !== "") Backend.libraryCommand("list", { query: query }); }
        else Backend.memoriesCommand("list", { query: query });
    }
    onSectionChanged: { query = ""; if (section === 1) Backend.memoriesCommand("list"); }

    component Chip: Rectangle {
        property string label: ""
        property bool on: false
        signal clicked()
        height: 26
        width: chipText.implicitWidth + 22
        radius: Theme.rM
        color: on ? Theme.moduleActive : chipHover.containsMouse ? Theme.moduleHover : Theme.module
        Text {
            id: chipText
            anchors.centerIn: parent
            text: parent.label
            color: parent.on ? Theme.textPrimary : Theme.textSecondary
            font.family: Theme.font
            font.pixelSize: 11
        }
        MouseArea { id: chipHover; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: parent.clicked() }
    }
    component MiniIcon: Text {
        property color hot: Theme.textPrimary
        signal clicked()
        color: mi.containsMouse ? hot : Theme.textTertiary
        font.family: Theme.font
        font.pixelSize: 12
        MouseArea { id: mi; anchors.fill: parent; anchors.margins: -5; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: parent.clicked() }
    }

    Column {
        id: col
        width: page.width
        spacing: 12

        Row {
            spacing: 6
            Chip { label: "Files & notes  " + Backend.library.length; on: page.section === 0; onClicked: page.section = 0 }
            Chip { label: "Remembered facts"; on: page.section === 1; onClicked: page.section = 1 }
        }

        // search
        Rectangle {
            width: parent.width
            height: 34
            radius: Theme.rM
            color: Theme.glass
            border.width: 1
            border.color: Theme.glassRim
            Text {
                x: 12
                anchors.verticalCenter: parent.verticalCenter
                text: Theme.iSearch
                color: Theme.textTertiary
                font.family: Theme.font
                font.pixelSize: 11
            }
            TextInput {
                id: searchBox
                x: 32
                width: parent.width - 44
                anchors.verticalCenter: parent.verticalCenter
                color: Theme.textPrimary
                font.family: Theme.font
                font.pixelSize: 12
                clip: true
                onTextChanged: { page.query = text.trim(); searchTimer.restart(); }
                Text {
                    visible: searchBox.text === ""
                    text: page.section === 0 ? "Search names, tags and contents" : "Search what " + Backend.name + " remembers"
                    color: Theme.textTertiary
                    font: searchBox.font
                }
            }
            Timer { id: searchTimer; interval: 300; onTriggered: page.search() }
        }

        // ── files & notes ───────────────────────────────────────────
        Rectangle {
            id: drop
            visible: page.section === 0
            width: parent.width
            height: 92
            radius: Theme.rM
            color: dropArea.containsDrag ? Theme.moduleActive : Theme.module
            border.width: 1
            border.color: dropArea.containsDrag ? Theme.accent : Theme.hairline
            Behavior on color { ColorAnimation { duration: 140 } }
            Column {
                anchors.centerIn: parent
                spacing: 4
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: Theme.iUpload + "   " + (dropArea.containsDrag ? "Drop to add" : "Drop files here, or click to choose")
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 12
                }
                Text {
                    width: drop.width - 24
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    text: "PDF · DOCX · TXT · MD · CSV · XLSX · images\nkept and indexed on this computer"
                    color: Theme.textTertiary
                    font.family: Theme.font
                    font.pixelSize: 10
                }
            }
            DropArea {
                id: dropArea
                anchors.fill: parent
                keys: ["text/uri-list"]
                onDropped: (d) => {
                    const paths = (d.urls || []).map(u => u.toString());
                    if (paths.length) Backend.libraryCommand("add", { paths: paths });
                    d.accept();
                }
            }
            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: Backend.libraryCommand("pick") }
        }

        // note
        Column {
            visible: page.section === 0
            width: parent.width
            spacing: 6
            Chip { label: page.noteOpen ? "Cancel note" : Theme.iPlus + "  Type or paste a note"; onClicked: page.noteOpen = !page.noteOpen }
            Rectangle {
                visible: page.noteOpen
                width: parent.width
                height: Math.max(90, noteEdit.implicitHeight + 20)
                radius: Theme.rM
                color: Theme.glass
                border.width: 1
                border.color: Theme.glassRim
                TextEdit {
                    id: noteEdit
                    x: 12; y: 10
                    width: parent.width - 24
                    wrapMode: TextEdit.Wrap
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 12
                    Text {
                        visible: noteEdit.text === ""
                        text: "The first line becomes the title. Don't put passwords here."
                        color: Theme.textTertiary
                        font: noteEdit.font
                    }
                }
            }
            IconButton {
                visible: page.noteOpen
                icon: Theme.iPlus
                text: "Save note"
                fill: Theme.accent
                fillHover: Theme.accentSoft
                onClicked: {
                    if (noteEdit.text.trim() === "") return;
                    Backend.libraryCommand("note", { text: noteEdit.text });
                    noteEdit.text = "";
                    page.noteOpen = false;
                }
            }
        }

        Text {
            visible: page.section === 0 && page.shown.length === 0
            width: parent.width
            text: page.query !== "" ? "Nothing matches." : "Nothing here yet. Add your notes, manuals, timetables or screenshots and ask about them in chat: " + Backend.name + " uses only the parts that match, and says which items it used."
            wrapMode: Text.Wrap
            color: Theme.textSecondary
            font.family: Theme.font
            font.pixelSize: 12
        }

        Repeater {
            model: page.section === 0 ? page.shown : []
            Rectangle {
                id: card
                required property var modelData
                width: col.width
                height: itemCol.implicitHeight + 20
                radius: Theme.rM
                color: Theme.glass
                border.width: 1
                border.color: Theme.glassRim
                opacity: modelData.enabled ? 1 : 0.55

                Column {
                    id: itemCol
                    x: 12; y: 10
                    width: parent.width - 24
                    spacing: 6

                    Row {
                        width: parent.width
                        spacing: 8
                        Text {
                            text: page.kindIcon(card.modelData.kind)
                            color: card.modelData.status === "error" ? Theme.red : Theme.accent
                            font.family: Theme.font
                            font.pixelSize: 13
                        }
                        Column {
                            width: parent.width - 120
                            Text {
                                width: parent.width
                                text: card.modelData.title
                                elide: Text.ElideRight
                                color: Theme.textPrimary
                                font.family: Theme.font
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                            Text {
                                width: parent.width
                                text: card.modelData.status === "indexing" ? "indexing…"
                                    : card.modelData.status === "error" ? card.modelData.error
                                    : card.modelData.kind + " · " + page.sizeText(card.modelData.size) + " · " + card.modelData.chunks + " passages"
                                    + (card.modelData.enabled ? "" : " · off")
                                wrapMode: Text.Wrap
                                color: card.modelData.status === "error" ? Theme.redSoft : Theme.textTertiary
                                font.family: Theme.font
                                font.pixelSize: 10
                            }
                        }
                        Row {
                            spacing: 12
                            anchors.verticalCenter: parent.verticalCenter
                            MiniIcon {
                                text: card.modelData.enabled ? Theme.iEye : Theme.iEyeOff
                                onClicked: Backend.libraryCommand("toggle", { id: card.modelData.id, enabled: !card.modelData.enabled })
                            }
                            MiniIcon {
                                text: Theme.iEdit
                                onClicked: page.editing = page.editing === card.modelData.id ? -1 : card.modelData.id
                            }
                            MiniIcon {
                                text: Theme.iBook
                                onClicked: {
                                    page.viewing = page.viewing === card.modelData.id ? -1 : card.modelData.id;
                                    if (page.viewing >= 0) Backend.libraryCommand("view", { id: card.modelData.id });
                                }
                            }
                            MiniIcon {
                                text: Theme.iTrash
                                hot: Theme.red
                                onClicked: delConfirm.visible = true
                            }
                        }
                    }

                    // tags
                    Flow {
                        visible: card.modelData.tags.length > 0
                        width: parent.width
                        spacing: 4
                        Repeater {
                            model: card.modelData.tags
                            Text {
                                required property string modelData
                                text: "#" + modelData
                                color: Theme.accent2
                                font.family: Theme.font
                                font.pixelSize: 10
                            }
                        }
                    }

                    // rename / tag
                    Column {
                        visible: page.editing === card.modelData.id
                        width: parent.width
                        spacing: 6
                        Repeater {
                            model: [["Name", card.modelData.title], ["Tags (comma-separated)", card.modelData.tags.join(", ")]]
                            Rectangle {
                                id: field
                                required property var modelData
                                required property int index
                                width: itemCol.width
                                height: 30
                                radius: Theme.rS
                                color: Theme.glassHover
                                TextInput {
                                    x: 10
                                    width: parent.width - 20
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: field.modelData[1]
                                    color: Theme.textPrimary
                                    font.family: Theme.font
                                    font.pixelSize: 11
                                    clip: true
                                    onAccepted: {
                                        if (field.index === 0) Backend.libraryCommand("rename", { id: card.modelData.id, title: text });
                                        else Backend.libraryCommand("tags", { id: card.modelData.id, tags: text.split(",") });
                                    }
                                    onEditingFinished: accepted()
                                }
                            }
                        }
                        Text {
                            text: "Enter saves."
                            color: Theme.textTertiary
                            font.family: Theme.font
                            font.pixelSize: 10
                        }
                    }

                    // contents
                    Text {
                        visible: page.viewing === card.modelData.id
                        width: parent.width
                        text: Backend.libraryText && Backend.libraryText.id === card.modelData.id
                              ? (Backend.libraryText.text || "(no text)") : "loading…"
                        wrapMode: Text.Wrap
                        maximumLineCount: 40
                        elide: Text.ElideRight
                        color: Theme.textSecondary
                        font.family: "monospace"
                        font.pixelSize: 10
                    }

                    Row {
                        id: delConfirm
                        visible: false
                        spacing: 8
                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            text: "Delete it and its index?"
                            color: Theme.textPrimary
                            font.family: Theme.font
                            font.pixelSize: 11
                        }
                        IconButton { text: "Delete"; fill: Theme.red; fillHover: Theme.redSoft; onClicked: Backend.libraryCommand("delete", { id: card.modelData.id }) }
                        IconButton { text: "Keep"; onClicked: delConfirm.visible = false }
                    }
                }
            }
        }

        // ── remembered facts ────────────────────────────────────────
        Text {
            visible: page.section === 1 && Backend.memoryFacts.length === 0
            width: parent.width
            text: page.query !== "" ? "Nothing matches." : Backend.name + " hasn't remembered anything yet (in this mode)."
            wrapMode: Text.Wrap
            color: Theme.textSecondary
            font.family: Theme.font
            font.pixelSize: 12
        }
        Repeater {
            model: page.section === 1 ? Backend.memoryFacts : []
            Rectangle {
                id: fact
                required property var modelData
                width: col.width
                height: factText.implicitHeight + 18
                radius: Theme.rM
                color: Theme.glass
                border.width: 1
                border.color: Theme.glassRim
                Text {
                    id: factText
                    x: 12; y: 9
                    width: parent.width - 70
                    text: (fact.modelData.pinned ? Theme.iPin + "  " : "") + fact.modelData.content
                    wrapMode: Text.Wrap
                    color: Theme.textPrimary
                    font.family: Theme.font
                    font.pixelSize: 11
                }
                Row {
                    anchors.right: parent.right
                    anchors.rightMargin: 12
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 12
                    MiniIcon {
                        text: Theme.iPin
                        color: fact.modelData.pinned ? Theme.accent : Theme.textTertiary
                        onClicked: Backend.memoriesCommand("pin", { id: fact.modelData.id, pinned: !fact.modelData.pinned, query: page.query })
                    }
                    MiniIcon {
                        text: Theme.iTrash
                        hot: Theme.red
                        onClicked: Backend.memoriesCommand("delete", { id: fact.modelData.id, query: page.query })
                    }
                }
            }
        }
    }
}
