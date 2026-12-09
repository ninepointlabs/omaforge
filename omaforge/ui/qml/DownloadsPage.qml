import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "Format.js" as Fmt

// Addon zips in the downloads folder, compared with the selected client.
// Installing one swaps its folders in the same way an update does; the zip is left where it is.
ColumnLayout {
    id: page
    spacing: 0
    signal confirm(string title, string message, string confirmText, bool dangerous, var action)
    // The width the window has for this page. The narrow layouts follow this, not the page's
    // own width, which can't shrink below what the wide layout needs.
    property real room: width

    readonly property var statusText: ({
        "new": "not installed",
        "update": "newer than installed",
        "older": "older than installed",
        "installed": "already installed",
        "different": "differs from installed"
    })

    function install(z) {
        if (z.target.fits) {
            backend.installZip(z.path, z.target.key, false)
            return
        }
        page.confirm("Install " + z.title + " into " + z.target.label + "?",
            z.file + " is built for " + (z.clients.length ? z.clients.map(function (c) { return c.label }).join(", ") : "no client you have")
            + ", not " + z.target.label + " (its TOC says interface " + (z.interfaces.join(", ") || "?") + ").\n\n"
            + "The game may not load it, or may flag it as out of date.",
            "Install anyway", true, function () { backend.installZip(z.path, z.target.key, true) })
    }

    GridLayout {
        id: bar
        readonly property bool roomy: page.room - 32 >= 260 + openBtn.implicitWidth + refreshBtn.implicitWidth + 2 * columnSpacing
        Layout.fillWidth: true
        Layout.margins: 16
        Layout.bottomMargin: 8
        columns: roomy ? 3 : 2
        columnSpacing: 8
        rowSpacing: 8
        Label2 {
            objectName: "downloadsIntro"
            Layout.fillWidth: true
            Layout.columnSpan: bar.roomy ? 1 : 2
            dim: true
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            text: "Addon zips in " + (backend.downloadsFolder || "your downloads folder")
                  + ". Installing one never moves or deletes the zip. You can also drop a zip on the window."
        }
        Btn { id: openBtn; text: "Open folder"; subtle: true; enabled: !!backend.downloadsFolder; onClicked: backend.openPath(backend.downloadsFolder) }
        Btn { id: refreshBtn; text: "Refresh"; enabled: !backend.busy; onClicked: backend.loadDownloads() }
    }
    Rectangle { Layout.fillWidth: true; height: 1; color: theme.border }

    ListView {
        id: list
        objectName: "downloadsList"
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        model: backend.downloads
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        delegate: Rectangle {
            id: row
            required property var modelData
            readonly property var zip: modelData
            readonly property bool wanted: z.status === "new" || z.status === "update"
            readonly property bool roomy: page.room >= 640
            width: list.width
            height: 58
            color: hover.hovered ? theme.surface : "transparent"
            HoverHandler { id: hover }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.border; opacity: 0.5 }
            Rectangle { width: 3; height: parent.height; color: theme.accent; visible: row.zip.status === "update" }

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 16
                spacing: 12

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 10000
                    Layout.minimumWidth: 100
                    spacing: 3
                    Label2 { Layout.fillWidth: true; text: row.zip.title; font.pixelSize: 14 }
                    Label2 {
                        Layout.fillWidth: true
                        dim: true
                        font.pixelSize: 11
                        text: row.zip.file + " · " + Fmt.age(row.zip.mtime)
                              + " · fits " + (row.zip.clients.length ? row.zip.clients.map(function (c) { return c.label }).join(", ") : "no client")
                        HoverHandler { id: fileHover }
                        ToolTip.visible: fileHover.hovered
                        ToolTip.delay: 400
                        ToolTip.text: row.zip.path + "\n\n" + row.zip.folders.join("\n")
                    }
                }
                ColumnLayout {
                    spacing: 3
                    Layout.preferredWidth: row.roomy ? 170 : 110
                    Label2 {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignRight
                        text: (row.zip.version || "?") + (row.zip.installed_version ? "  ·  installed " + row.zip.installed_version : "")
                    }
                    Label2 {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignRight
                        font.pixelSize: 11
                        color: row.zip.status === "update" || row.zip.status === "new" ? theme.accent
                             : row.zip.status === "older" ? theme.yellow : theme.dim
                        text: page.statusText[row.zip.status] || row.zip.status
                    }
                }
                Btn {
                    objectName: "installZip"
                    Layout.maximumWidth: row.roomy ? 220 : 140
                    text: "Install to " + row.zip.target.label + (row.zip.target.fits ? "" : "…")
                    primary: row.wanted && row.zip.target.fits
                    enabled: !backend.busy
                    onClicked: page.install(row.zip)
                    ToolTip.visible: hovered
                    ToolTip.delay: 600
                    ToolTip.text: row.zip.target.fits ? "Install " + row.zip.file + " into " + row.zip.target.label
                                                    : "Built for another game version: asks first"
                }
            }
        }

        Label2 {
            anchors.centerIn: parent
            width: Math.min(parent.width - 40, 520)
            visible: list.count === 0 && !backend.busy
            dim: true
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            elide: Text.ElideNone
            text: (backend.downloadsFolder ? "No addon zips in " + backend.downloadsFolder + "." : "No addon zips.")
                  + "\nDownload one from an addon site, or drop a zip on this window."
        }
    }

    Label2 {
        Layout.fillWidth: true
        Layout.margins: 16
        Layout.topMargin: 6
        Layout.bottomMargin: 6
        visible: backend.downloadsSkipped.length > 0
        dim: true
        font.pixelSize: 11
        text: backend.downloadsSkipped.length + " other zip" + (backend.downloadsSkipped.length === 1 ? "" : "s")
              + " skipped (not addons, damaged or unsafe)"
        HoverHandler { id: skippedHover }
        ToolTip.visible: skippedHover.hovered
        ToolTip.delay: 300
        ToolTip.text: backend.downloadsSkipped.map(function (s) { return s.file + ": " + s.reason }).join("\n")
    }
}
