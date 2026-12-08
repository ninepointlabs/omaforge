import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import QtQuick.Layouts

// What the CurseForge app tracks, previewed per client before anything is recorded.
// Importing only records the addons as curseforge:<id>; nothing is downloaded or installed,
// and the app's own file is only read.
Popup {
    id: pop
    readonly property var r: backend.cfImport
    readonly property int willTrack: (r.counts || {})["will track"] || 0
    readonly property bool done: r.dry_run === false
    readonly property var items: {
        var out = []
        ;(r.clients || []).forEach(function (g) {
            out.push({ header: true, label: g.label, path: g.path, count: g.rows.length })
            g.rows.forEach(function (row) { out.push(Object.assign({ header: false }, row)) })
        })
        ;(r.unmapped || []).forEach(function (u) {
            out.push({ header: true, label: "Not matched to a client", path: u.install_path, count: u.addons })
        })
        return out
    }
    readonly property var statusColor: ({
        "will track": theme.accent,
        "already tracked": theme.dim,
        "not on disk": theme.yellow,
        "conflict": theme.red
    })

    function show() {
        backend.previewCurseForgeImport("")
        open()
    }
    onClosed: backend.closeCurseForgeImport()

    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(820, parent ? parent.width - 60 : 820)
    height: Math.min(620, parent ? parent.height - 60 : 620)
    modal: true
    focus: true
    padding: 0
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, 0.45) }
    background: Rectangle { color: theme.background; border.color: theme.accent; border.width: 1 }

    contentItem: ColumnLayout {
        spacing: 0
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: 20
            Layout.bottomMargin: 12
            spacing: 4
            Label2 { Layout.fillWidth: true; text: "Import from the CurseForge app"; font.pixelSize: 17; font.bold: true }
            Label2 {
                Layout.fillWidth: true
                dim: true
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                font.pixelSize: 11
                text: (pop.r.source ? "Read from " + pop.r.source + ". " : "")
                      + "Addons the app installed are tracked as CurseForge addons, so omaforge can update them. "
                      + "Nothing is downloaded or installed, pins and ignores stay as they are, and the app's file is not changed."
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: theme.border }

        ListView {
            id: list
            objectName: "cfImportList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: pop.items
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            delegate: Rectangle {
                id: row
                required property var modelData
                readonly property var it: modelData
                width: list.width
                height: it.header ? 40 : 48
                color: it.header ? theme.surface : "transparent"
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.border; opacity: 0.5 }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 20
                    anchors.rightMargin: 20
                    spacing: 12
                    visible: row.it.header
                    Label2 { text: row.it.label || ""; font.bold: true }
                    Label2 { Layout.fillWidth: true; dim: true; font.pixelSize: 11; elide: Text.ElideMiddle; text: row.it.path || "" }
                    Label2 { dim: true; font.pixelSize: 11; text: (row.it.count || 0) + " addons" }
                }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 20
                    anchors.rightMargin: 20
                    spacing: 12
                    visible: !row.it.header
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Label2 { Layout.fillWidth: true; text: (row.it.name || "") + (row.it.version ? "  " + row.it.version : "") }
                        Label2 {
                            Layout.fillWidth: true
                            dim: true
                            font.pixelSize: 11
                            text: (row.it.folders && row.it.folders.length ? row.it.folders.join(", ")
                                   : row.it.missing && row.it.missing.length ? "missing: " + row.it.missing.join(", ") : "no folders")
                                  + (row.it.reason ? "  ·  " + row.it.reason : "")
                        }
                    }
                    Label2 {
                        font.pixelSize: 11
                        color: pop.statusColor[row.it.status] || theme.dim
                        text: row.it.applied ? "tracked now" : (row.it.status || "")
                    }
                }
            }
            Label2 {
                anchors.centerIn: parent
                width: Math.min(parent.width - 40, 520)
                visible: list.count === 0
                color: pop.r.error ? theme.red : theme.dim
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WrapAnywhere
                elide: Text.ElideNone
                text: pop.r.loading ? "Reading the CurseForge app's list…"
                      : pop.r.error ? pop.r.error
                      : "The CurseForge app tracks no addons in the clients omaforge knows."
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: theme.border }
        RowLayout {
            Layout.fillWidth: true
            Layout.margins: 16
            spacing: 8
            Btn { text: "Choose file…"; subtle: true; enabled: !backend.busy; onClicked: fileDialog.open() }
            Label2 {
                Layout.fillWidth: true
                dim: true
                font.pixelSize: 11
                text: pop.done ? "Imported." : pop.willTrack ? pop.willTrack + " to track" : ""
            }
            Btn { text: "Close"; subtle: true; onClicked: pop.close() }
            Btn {
                objectName: "cfImportApply"
                text: pop.willTrack ? "Import " + pop.willTrack : "Import"
                primary: true
                enabled: !backend.busy && !pop.done && pop.willTrack > 0
                onClicked: backend.applyCurseForgeImport()
            }
        }
    }

    FileDialog {
        id: fileDialog
        title: "The CurseForge app's AddonGameInstance.json"
        fileMode: FileDialog.OpenFile
        nameFilters: ["AddonGameInstance.json (AddonGameInstance.json)", "JSON (*.json)"]
        onAccepted: backend.previewCurseForgeImport(selectedFile.toString())
    }
}
