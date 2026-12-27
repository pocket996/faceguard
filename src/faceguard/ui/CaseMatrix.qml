pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: matrix
    required property var desk
    readonly property var stats: desk.library.analysis
    readonly property string axis: desk.matrixAxis
    readonly property string unit: desk.matrixUnit
    readonly property var groups: stats[axis] || []
    readonly property int peak: {
        let value = 1
        for (const group of groups)
            for (const cell of group.cells) value = Math.max(value, cell[unit])
        return value
    }
    readonly property int labelWidth: Math.floor(width * 0.25)
    readonly property int totalWidth: width < 650 ? 48 : 65
    readonly property bool compact: height < 370
    spacing: compact ? 5 : 9

    function description(cell) {
        return cell.notes + " 条意见，" + cell.files + " 份文件，" + cell.families + " 个来源组\n"
            + "待核实 " + cell.pending + "   已核实 " + cell.verified + "   依据不足 " + cell.insufficient
            + (cell.warnings ? "\n其中 " + cell.warnings + " 条有来源提示" : "")
    }
    RowLayout {
        Layout.fillWidth: true; spacing: 3
        Repeater {
            model: [{key: "sceneTag", label: "按场景"}, {key: "task", label: "按任务"},
                    {key: "batch", label: "按批次"}]
            AppButton {
                required property var modelData
                objectName: "matrixAxis_" + modelData.key
                visible: modelData.key !== "batch" || !!matrix.desk.batchScope
                text: modelData.label; primary: matrix.axis === modelData.key; quiet: !primary
                implicitHeight: 33; implicitWidth: 72
                onClicked: matrix.desk.matrixAxis = modelData.key
            }
        }
        Item { Layout.fillWidth: true }
        Text { text: "按"; color: "#627369"; font.pixelSize: 12 }
        Repeater {
            model: [{key: "notes", label: "意见"}, {key: "files", label: "文件"}, {key: "families", label: "来源组"}]
            Button {
                id: choice
                required property var modelData
                objectName: "matrixUnit_" + modelData.key
                readonly property bool chosen: matrix.unit === modelData.key
                implicitWidth: 60; implicitHeight: 31; padding: 4
                onClicked: matrix.desk.matrixUnit = modelData.key
                Accessible.name: "按" + modelData.label + "统计"
                contentItem: Text {
                    text: choice.modelData.label; color: choice.chosen ? "#214e3e" : "#5e7367"; font.pixelSize: 13
                    font.bold: choice.chosen; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    radius: 7; color: choice.chosen ? "#dfecdf" : choice.hovered ? "#ecf0e7" : "transparent"
                    border.color: "#a68a4f"; border.width: choice.visualFocus ? 1 : 0
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
            }
        }
        Text { text: "统计"; color: "#627369"; font.pixelSize: 12 }
    }

    component Heading: Text {
        font.pixelSize: 12; color: "#61746a"; horizontalAlignment: Text.AlignHCenter
    }
    RowLayout {
        Layout.fillWidth: true; Layout.rightMargin: 12; spacing: 5; Layout.preferredHeight: 25
        Heading {
            text: matrix.axis === "sceneTag" ? "场景标签" : matrix.axis === "task" ? "检测任务" : "对比批次"
            Layout.preferredWidth: matrix.labelWidth; horizontalAlignment: Text.AlignLeft; leftPadding: 7
        }
        Repeater {
            model: matrix.stats.columns
            Heading {
                required property var modelData
                text: modelData.label; Layout.fillWidth: true; Layout.preferredWidth: 1
                color: matrix.desk.problem?.key === modelData.key ? "#214e3e" : "#586d61"
                font.bold: matrix.desk.problem?.key === modelData.key
            }
        }
        Heading { text: "合计"; Layout.preferredWidth: matrix.totalWidth }
    }

    component MatrixRow: RowLayout {
        id: line
        required property var group
        property bool total: false
        spacing: 5
        Text {
            id: rowLabel
            Layout.preferredWidth: matrix.labelWidth; elide: Text.ElideRight
            text: line.total ? "筛选合计" : matrix.axis === "batch" && matrix.desk.batchScope
                ? (matrix.desk.batchScope.ids[0] === line.group.key ? "甲  ·  " : "乙  ·  ") + line.group.label : line.group.label
            textFormat: Text.PlainText
            leftPadding: 7; color: "#315342"; font.bold: line.total; font.pixelSize: 13
            ToolTip.visible: rowHover.hovered && truncated
            ToolTip.text: text.replace(/&/g, "&amp;").replace(/</g, "&lt;")
            HoverHandler { id: rowHover }
        }
        Repeater {
            model: line.group.cells
            Button {
                id: tile
                required property var modelData
                readonly property int value: modelData[matrix.unit]
                readonly property bool chosen: matrix.desk.problem?.key === modelData.key &&
                    (line.total || matrix.desk.selectedKey(matrix.axis) === line.group.key)
                readonly property real level: Math.sqrt(value / matrix.peak)
                objectName: (line.total ? "matrixSum_" : "matrixCell_") + modelData.key
                readonly property string groupKey: line.group.key
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 1
                padding: 0; enabled: value > 0
                Accessible.name: line.group.label + " " + modelData.label + " " + matrix.description(modelData)
                onClicked: matrix.desk.drillCell(matrix.axis, line.group, modelData)
                background: Rectangle {
                    radius: 6
                    color: line.total ? "#ecf1e8" : !tile.enabled ? "#f4f5ef" :
                        Qt.rgba(.11, .37, .29, .07 + .85 * tile.level)
                    border.color: tile.visualFocus || tile.chosen ? "#a27834" : "#406d58"
                    border.width: tile.chosen || tile.visualFocus ? 2 : tile.hovered && tile.enabled ? 1 : 0
                }
                contentItem: Text {
                    font.pixelSize: 14; font.bold: tile.value > 0
                    color: !tile.enabled ? "#9aab9e" : !line.total && tile.level >= .68 ? "#ffffff" : "#163c30"
                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    text: tile.value || "–"
                }
                ToolTip.visible: hovered && enabled; ToolTip.delay: 300
                ToolTip.text: matrix.description(modelData)
                HoverHandler { cursorShape: tile.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
            }
        }
        Button {
            id: subtotal
            objectName: "matrixSubtotal"
            Layout.preferredWidth: matrix.totalWidth; Layout.fillHeight: true
            enabled: !line.total && line.group.notes > 0; padding: 0
            Accessible.name: line.group.label + " 合计 " + matrix.description(line.group)
            onClicked: matrix.desk.drillCell(matrix.axis, line.group, null)
            contentItem: Text {
                text: line.group[matrix.unit]; font.pixelSize: 14; font.bold: true; color: "#335645"
                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
            }
            background: Rectangle {
                radius: 6; color: subtotal.hovered || subtotal.visualFocus ? "#e8efe5" : "transparent"
            }
            ToolTip.visible: hovered; ToolTip.text: matrix.description(line.group)
            HoverHandler { cursorShape: subtotal.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
        }
    }

    ListView {
        id: grid
        objectName: "matrixRows"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 55
        clip: true; boundsBehavior: Flickable.StopAtBounds; spacing: 5; model: matrix.groups
        onModelChanged: positionViewAtBeginning()
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        delegate: MatrixRow {
            required property var modelData
            group: modelData; width: grid.width - 12; height: matrix.compact ? 33 : 40
        }
        Text {
            anchors.centerIn: parent; visible: !grid.count; font.pixelSize: 13; color: "#607265"
            text: matrix.desk.library.total ? "没有匹配的意见，可放宽筛选条件。" : "保存第一条复核意见后即可查看分布。"
        }
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: "#dce5d9" }
    MatrixRow {
        total: true; group: matrix.stats.totals
        Layout.fillWidth: true; Layout.rightMargin: 12; Layout.fillHeight: false
        Layout.preferredHeight: matrix.compact ? 32 : 38; Layout.maximumHeight: 38
    }
    Text {
        Layout.fillWidth: true; color: "#526a5c"; font.pixelSize: 12; wrapMode: Text.Wrap; lineHeight: 1.2
        text: "点数字筛选，再点选中格取消。颜色越深，数量越多。"
            + (matrix.axis === "sceneTag" && matrix.stats.multiTagNotes
               ? "其中 " + matrix.stats.multiTagNotes + " 条意见有多个场景，合计已去重。"
               : "同一文件或来源组可涉及多种问题，合计已去重。")
    }
}
