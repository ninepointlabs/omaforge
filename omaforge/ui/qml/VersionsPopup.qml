import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// An installed addon's releases, newest first: install any of them.
// Going back to an older one pins the addon so Update all doesn't undo it.
Popup {
    id: pop
    property var addon: ({})
    readonly property var v: backend.versionsInfo
    readonly property var rows: v.versions || []
    readonly property int installedIndex: rows.findIndex(function (r) { return r.installed })

    // Older than the installed release (the list is newest first).
    function isRevert(i) { return installedIndex >= 0 && i > installedIndex }

    function show(a) {
        addon = a
        backend.loadVersions(a.key)
        open()
    }
    function pick(r, revert) {
        var older = !r.latest
        confirm.ask((revert ? "Revert to " : "Install ") + pop.addon.name + " " + r.version + "?",
            "Replaces " + (pop.v.installed || "the installed version") + " with " + r.version
            + (r.date ? " from " + new Date(r.date * 1000).toLocaleDateString(Qt.locale(), Locale.ShortFormat) : "") + ".\n\n"
            + (older && !pop.v.pinned ? "It isn't the latest, so the addon is pinned: Update all leaves it alone until you unpin it."
                                      : older ? "The addon stays pinned." : "")
            + (backend.settings.backupBeforeUpdate ? "\nThe WTF folder is backed up first." : ""),
            revert ? "Revert" : "Install", false, function () { backend.installVersion(pop.addon.key, r.id, true) })
    }
    onClosed: backend.closeVersions()

    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(720, parent ? parent.width - 60 : 720)
    height: Math.min(560, parent ? parent.height - 60 : 560)
    modal: true
    focus: true
    padding: 0
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    Overlay.modal: Rectangle { color: Qt.rgba(0, 0, 0, 0.45) }
    background: Rectangle { color: theme.background; border.color: theme.accent; border.width: 1 }

    contentItem: ColumnLayout {
        spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Layout.margins: 20
            Layout.bottomMargin: 12
            spacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                Label2 { Layout.fillWidth: true; text: "Versions of " + (pop.addon.name || ""); font.pixelSize: 17; font.bold: true }
                Label2 {
                    Layout.fillWidth: true
                    dim: true
                    font.pixelSize: 11
                    text: "Installed " + (pop.v.installed || pop.addon.version || "?")
                          + (pop.addon.provider ? " · " + pop.addon.provider : "")
                          + (pop.v.pinned ? " · pinned" : "") + (pop.v.channel ? " · " + pop.v.channel + " channel" : "")
                }
            }
            Btn { text: "Close"; subtle: true; onClicked: pop.close() }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: theme.border }

        ListView {
            id: list
            objectName: "versionsList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: pop.rows
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            delegate: Rectangle {
                id: row
                required property var modelData
                required property int index
                readonly property var r: modelData
                width: list.width
                height: 50
                color: r.installed ? theme.surface : hover.hovered ? theme.surface : "transparent"
                HoverHandler { id: hover }
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.border; opacity: 0.5 }
                Rectangle { width: 3; height: parent.height; color: theme.accent; visible: row.r.installed }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 20
                    anchors.rightMargin: 20
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Label2 { Layout.fillWidth: true; text: row.r.version; font.pixelSize: 14 }
                        Label2 {
                            Layout.fillWidth: true
                            dim: !row.r.blocked
                            color: row.r.blocked ? theme.yellow : theme.dim
                            font.pixelSize: 11
                            text: row.r.blocked ? row.r.reason
                                  : [row.r.date ? new Date(row.r.date * 1000).toLocaleDateString(Qt.locale(), Locale.ShortFormat) : "",
                                     row.r.channel, row.r.filename].filter(function (s) { return !!s }).join("  ·  ")
                        }
                    }
                    Label2 {
                        font.pixelSize: 11
                        color: theme.accent
                        visible: row.r.installed || row.r.latest
                        text: row.r.installed && row.r.latest ? "installed · latest" : row.r.installed ? "installed" : "latest"
                    }
                    Btn {
                        objectName: "installVersion"
                        Layout.preferredWidth: 84
                        visible: !row.r.installed
                        text: pop.isRevert(row.index) ? "Revert" : "Install"
                        primary: row.r.latest
                        enabled: !backend.busy && !row.r.blocked
                        onClicked: pop.pick(row.r, pop.isRevert(row.index))
                        ToolTip.visible: hovered && row.r.blocked
                        ToolTip.text: row.r.reason
                    }
                }
            }

            Label2 {
                anchors.centerIn: parent
                width: Math.min(parent.width - 40, 480)
                visible: list.count === 0
                dim: !pop.v.error
                color: pop.v.error ? theme.red : theme.dim
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                elide: Text.ElideNone
                text: backend.versionsLoading ? "Loading versions…"
                      : pop.v.error ? pop.v.error
                      : pop.v.note ? pop.v.note
                      : "No releases for this game version."
            }
        }
    }

    Confirm { id: confirm }
}
