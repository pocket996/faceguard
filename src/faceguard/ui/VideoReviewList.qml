pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: panel
    objectName: "videoReviewList"
    implicitWidth: 324; implicitHeight: 412
    readonly property var session: controller.review
    readonly property var groups: session.videoReviewGroups
    readonly property var readKeys: session.readReviewKeys
    readonly property var read: {
        const known = {}
        for (const key of readKeys) known[key] = true
        return known
    }
    readonly property var categories: [
        {kind: "", label: "全部类别"}, {kind: "window", label: "片段提示"},
        {kind: "alert", label: "单帧提示"}, {kind: "skipped", label: "有脸未分类"},
        {kind: "empty", label: "未找到人脸"}, {kind: "clear", label: "已分类未提示"}
    ]
    readonly property var choices: categories.map(c => ({
        kind: c.kind, label: c.label + "  " + groups.filter(g => !c.kind || g.kind === c.kind).length
    }))
    readonly property string category: choices[categoryPicker.currentIndex]?.kind || ""
    property string expandedKey: ""
    readonly property var rows: {
        const result = []
        for (const group of groups) {
            if ((category && category !== group.kind) || (unread.checked && read[group.key])) continue
            result.push({group: group, point: null})
            if (expandedKey === group.key)
                for (const point of group.items) result.push({group: group, point: point})
        }
        return result
    }
    readonly property var checks: {
        // Give each eligible frame one chance, even when it contains many faces.
        const unique = new Map()
        for (const group of groups) {
            if (group.kind !== "clear") continue
            for (const point of group.items)
                if (point.spot && !unique.has(point.frame)) unique.set(point.frame, {group: group, point: point})
        }
        return Array.from(unique.values())
    }
    readonly property int frame: session.reviewFrame
    readonly property int detail: session.selectedDetailIndex
    readonly property var activeGroup: groups.find(g => g.items.some(p => p.frame === frame && p.detail === detail))
    readonly property string activeKey: activeGroup ? activeGroup.key : ""
    readonly property int activeRow: rows.findIndex(r => r.group.key === activeKey
                    && (r.point ? r.point.frame === frame && r.point.detail === detail : expandedKey !== activeKey))

    function go(point) {
        session.selectReviewFrame(point.frame, point.detail)
    }
    function toggle(group) {
        expandedKey = expandedKey === group.key ? "" : group.key
        const index = rows.findIndex(r => r.group.key === group.key)
        if (index >= 0) list.positionViewAtIndex(index, ListView.Beginning)
    }
    function randomCheck() {
        if (!checks.length) return
        const others = checks.filter(r => r.point.frame !== frame)
        const pool = others.length ? others : checks
        const choice = pool[Math.floor(Math.random() * pool.length)]
        categoryPicker.currentIndex = choices.findIndex(c => c.kind === "clear")
        unread.checked = false
        expandedKey = choice.group.items.length > 1 ? choice.group.key : ""
        go(choice.point)
        Qt.callLater(reveal)
    }
    function reveal() {
        if (activeRow >= 0 && activeRow < list.count)
            list.positionViewAtIndex(activeRow, ListView.Contain)
    }
    Connections {
        target: panel.session
        function onGroupsChanged() {
            panel.expandedKey = ""
            categoryPicker.currentIndex = 0
            unread.checked = false
        }
    }
    onActiveRowChanged: Qt.callLater(reveal)
    onVisibleChanged: if (visible) Qt.callLater(reveal)

    ColumnLayout {
        anchors.fill: parent; spacing: 9
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Text {
                text: "复核清单"; color: "#254f40"
                font.family: "SimSun"; font.bold: true; font.pixelSize: 19
            }
            Text {
                Layout.fillWidth: true; elide: Text.ElideRight
                text: "已读 " + panel.groups.filter(g => panel.read[g.key]).length + "/" + panel.groups.length
                font.pixelSize: 12; color: "#586e62"
            }
            AppButton {
                objectName: "randomVideoCheck"
                implicitWidth: 96; implicitHeight: 32
                text: "抽查无提示"; enabled: panel.checks.length > 0
                onClicked: panel.randomCheck()
                ToolTip.visible: hovered; ToolTip.delay: 500
                ToolTip.text: "随机查看一个全部人脸均已分类、未触发提示的采样帧"
            }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 10
            AppComboBox {
                id: categoryPicker
                objectName: "videoReviewFilter"
                popup.objectName: "videoReviewFilterPopup"
                Layout.fillWidth: true; Layout.preferredHeight: 35
                textRole: "label"; model: panel.choices
                onActivated: list.positionViewAtBeginning()
            }
            AppSwitch {
                id: unread
                objectName: "videoReviewUnread"
                text: "只看未读"; Layout.preferredHeight: 35
                onClicked: list.positionViewAtBeginning()
            }
        }
        ListView {
            id: list
            objectName: "videoReviewRows"
            Layout.fillWidth: true; Layout.fillHeight: true
            clip: true; boundsBehavior: Flickable.StopAtBounds
            model: panel.rows; spacing: 3
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            Text {
                anchors.centerIn: parent
                visible: !list.count
                text: unread.checked ? "此类别没有未读条目" : "此类别没有复核条目"
                color: "#586e62"; font.pixelSize: 13
            }
            delegate: Rectangle {
                id: row
                required property var modelData
                readonly property var group: modelData.group
                readonly property var point: modelData.point
                readonly property bool childRow: !!point
                readonly property bool expanded: panel.expandedKey === group.key
                readonly property bool selected: panel.activeKey === group.key &&
                                                (!childRow || (point.frame === panel.frame && point.detail === panel.detail))
                readonly property bool seen: !!panel.read[group.key]
                readonly property bool flagged: group.kind === "alert" || group.kind === "window"
                readonly property color ink: flagged ? "#94412e" : group.kind === "skipped" ? "#855b20" : "#295343"
                width: list.width - 10; height: childRow ? 34 : 66
                radius: 8; color: selected ? "#e3eddf" : destination.hovered ? "#f0f2e9" : "transparent"
                border.color: destination.visualFocus ? "#9c8758" : selected && !childRow ? "#afc7b3" : "transparent"
                Rectangle {
                    x: row.childRow ? 13 : 1; width: row.childRow ? 1 : 3; radius: 1
                    anchors.verticalCenter: parent.verticalCenter
                    height: row.childRow ? parent.height : parent.height - 20
                    color: row.childRow ? "#becfc0" : row.seen ? "#c3c9bb" : row.ink
                }
                ItemDelegate {
                    id: destination
                    objectName: row.childRow ? "videoReviewPoint" : "videoReviewGroup"
                    anchors.fill: parent
                    anchors.rightMargin: row.childRow ? 0 : 61
                    padding: 0; hoverEnabled: true
                    Accessible.name: row.group.id + " " + row.group.title + " " + (row.childRow ? row.point.label : row.group.label)
                    background: Item {}
                    onClicked: panel.go(row.childRow ? row.point : row.group.items[0])
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    contentItem: Item {
                        Column {
                            x: 12; width: parent.width - x; anchors.verticalCenter: parent.verticalCenter; spacing: 5
                            visible: !row.childRow
                            Text {
                                width: parent.width; elide: Text.ElideRight
                                text: row.group.id + "   " + row.group.title + (row.group.track >= 0 ? " · 轨迹 " + row.group.track : "")
                                font.pixelSize: 13; font.bold: !row.seen || row.selected; color: row.ink
                            }
                            Text {
                                width: parent.width; elide: Text.ElideRight; font.pixelSize: 12; color: "#506557"
                                text: row.group.label + (row.group.items.length > 1 ? " · " + row.group.items.length + " 帧"
                                     : row.group.items[0].number ? " · 人脸 #" + row.group.items[0].number
                                     : row.group.items[0].skipped ? " · " + row.group.items[0].skipped + " 张未分类" : "")
                            }
                        }
                        Text {
                            visible: row.childRow
                            anchors.verticalCenter: parent.verticalCenter; x: 25; width: parent.width - x - 5
                            color: row.ink; font.bold: row.selected; font.pixelSize: 12; elide: Text.ElideRight
                            text: !row.point ? "" : row.point.label + (row.point.label.startsWith("帧 ") ? "" : " · 帧 " + row.point.frame)
                                + (row.point.number ? " · 人脸 #" + row.point.number : row.point.skipped ? " · " + row.point.skipped + " 张未分类" : "")
                                + (row.point.alert ? " · 提示" : "")
                        }
                    }
                }
                Column {
                    visible: !row.childRow
                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                    AppButton {
                        objectName: "markVideoRead"
                        text: row.seen ? "已读" : "标已读"
                        Accessible.name: row.seen ? "改为未读" : "标为已读"
                        implicitWidth: 60; implicitHeight: 29; font.pixelSize: 12; quiet: true
                        onClicked: panel.session.setReviewRead(row.group.key, !row.seen)
                        ToolTip.visible: hovered && row.seen; ToolTip.text: "改为未读"
                    }
                    AppButton {
                        objectName: "expandVideoGroup"
                        visible: row.group.items.length > 1
                        text: row.expanded ? "收起" : "展开"
                        implicitWidth: 60; implicitHeight: 29; font.pixelSize: 12; quiet: true
                        onClicked: panel.toggle(row.group)
                    }
                }
            }
        }
        Text {
            visible: !activeControls.visible
            Layout.fillWidth: true; wrapMode: Text.Wrap
            text: "轨迹仅按位置关联。帧数只统计已采样画面。"
            color: "#586e62"; font.pixelSize: 12
        }
        RowLayout {
            id: activeControls
            visible: panel.activeRow >= 0 && panel.expandedKey === panel.activeKey
            Layout.fillWidth: true; spacing: 6
            Text {
                Layout.fillWidth: true; color: "#34584b"; font.pixelSize: 12; elide: Text.ElideRight
                text: panel.activeGroup ? "当前组 " + panel.activeGroup.id + " · " + panel.activeGroup.items.length + " 帧" : ""
            }
            AppButton {
                objectName: "markCurrentGroup"
                implicitHeight: 31; implicitWidth: 106
                text: panel.read[panel.activeKey] ? "整组改为未读" : "整组标为已读"
                onClicked: panel.session.setReviewRead(panel.activeKey, !panel.read[panel.activeKey])
            }
            AppButton {
                text: "收起"; implicitHeight: 31; implicitWidth: 52
                onClicked: panel.toggle(panel.activeGroup)
            }
        }
    }
}
