pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: chart
    objectName: "caseStatistics"
    required property var desk
    readonly property var stats: desk.library.statistics
    readonly property bool compact: height < 590
    readonly property var dimensions: [
        {key: "issue", label: "问题类别"}, {key: "task", label: "任务"},
        {key: "sceneTag", label: "场景标签"}, {key: "family", label: "来源组"},
        {key: "kind", label: "媒体"}
    ]
    property string dimension: "issue"
    readonly property var buckets: stats[dimension] || []
    readonly property int labelWidth: Math.floor(width * .25)
    readonly property int numberWidth: width < 650 ? 48 : 60
    readonly property string hint: {
        if (dimension === "sceneTag") return "同一意见可含多个场景，同名标签只计一次。"
        if (dimension === "family") return "组号仅用于本地筛选。同一路径或同源组名一致的文件合并。"
        return "同一路径或同源组名一致的文件合并。不同类别可涉及同一来源组。"
    }
    function colorFor(status) {
        return ({pending: "#b07c39", verified: "#36715b", insufficient: "#74858c"})[status]
    }
    function narrow(dim, row) {
        desk.drill(dim, row.key, row.label)
        bars.positionViewAtBeginning()
    }
    color: "#fcfbf7"; radius: 16; border.color: "#dfe2d6"
    ColumnLayout {
        anchors.fill: parent; anchors.margins: chart.compact ? 16 : 22; spacing: chart.compact ? 9 : 13
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Text {
                text: chart.desk.matrix ? "问题交叉分析" : chart.desk.filtered ? "筛选概览" : "案例概览"
                font.family: "SimSun"; font.pixelSize: 21; font.bold: true; color: "#294f42"
            }
            Item { Layout.fillWidth: true }
            Text { text: "仅统计复核意见，不代表模型准确率"; color: "#617567"; font.pixelSize: 12 }
            AppButton {
                objectName: "caseMatrixToggle"; text: chart.desk.matrix ? "查看分布" : "交叉分析"
                implicitHeight: 34; implicitWidth: 92
                onClicked: chart.desk.matrix = !chart.desk.matrix
            }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 0
            Repeater {
                model: [{key:"notes", label:"意见"}, {key:"batches", label:"检测批次"},
                        {key:"files", label:"文件"}, {key:"families", label:"来源组"}]
                delegate: RowLayout {
                    id: metric
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: 8
                    Text {
                        objectName: "caseCount_" + metric.modelData.key
                        text: chart.stats[metric.modelData.key]
                        color: "#295942"; font.pixelSize: chart.compact ? 24 : 28; font.bold: true
                        minimumPixelSize: 14; fontSizeMode: Text.HorizontalFit
                        Layout.maximumWidth: Math.max(38, metric.width - unit.implicitWidth - 37)
                    }
                    Text {
                        id: unit; text: metric.modelData.label; color: "#506b5f"; font.pixelSize: 13
                    }
                    Item { Layout.fillWidth: true }
                    Rectangle { visible: metric.index < 3; width: 1; height: 20; color: "#d8dfd2"; Layout.rightMargin: 12 }
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 4
            Row {
                id: segments
                Layout.fillWidth: true; Layout.preferredHeight: 14
                visible: chart.stats.notes > 0
                Repeater {
                    model: chart.stats.status
                    delegate: Button {
                        id: segment; objectName: "caseStatusSegment_" + modelData.key
                        required property var modelData
                        width: segments.width * modelData.notes / Math.max(1, chart.stats.notes)
                        height: segments.height; padding: 0; visible: width > 0
                        Accessible.name: modelData.label + " " + modelData.notes + " 条"
                        onClicked: chart.narrow("status", modelData)
                        background: Rectangle {
                            color: chart.colorFor(segment.modelData.key)
                            border.color: "#233d33"; border.width: segment.hovered || segment.visualFocus ? 1 : 0
                        }
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 6
                Repeater {
                    model: chart.stats.status
                    delegate: Button {
                        id: state; objectName: "caseStatusCount_" + modelData.key
                        required property var modelData
                        readonly property bool chosen: chart.desk.selectedKey("status") === modelData.key
                        Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: 31
                        enabled: modelData.notes > 0 || chosen
                        onClicked: chart.narrow("status", modelData)
                        Accessible.name: modelData.label + " " + modelData.notes + " 条"
                        background: Rectangle {
                            radius: 7; color: state.hovered || state.chosen ? "#e9efe4" : "transparent"
                            border.width: state.visualFocus ? 1 : 0; border.color: "#9e8045"
                        }
                        contentItem: RowLayout {
                            spacing: 6
                            Rectangle { width: 9; height: 9; radius: 3; color: chart.colorFor(state.modelData.key) }
                            Text {
                                text: state.modelData.label + "  " + state.modelData.notes + (state.chosen ? "  ×" : "")
                                color: state.enabled ? "#37584a" : "#78837b"; font.pixelSize: 13
                                font.bold: state.chosen; Layout.fillWidth: true
                            }
                        }
                        HoverHandler { cursorShape: state.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
                    }
                }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#dfe4d9" }
        Loader {
            active: chart.desk.matrix; visible: active
            Layout.fillHeight: true; Layout.fillWidth: true
            sourceComponent: CaseMatrix { desk: chart.desk }
        }
        RowLayout {
            visible: !chart.desk.matrix
            Layout.fillWidth: true; spacing: 6
            Repeater {
                model: chart.dimensions
                delegate: AppButton {
                    required property var modelData
                    objectName: "caseDimension_" + modelData.key
                    text: modelData.label; primary: chart.dimension === modelData.key; quiet: !primary
                    implicitHeight: 34; Layout.fillWidth: true; Layout.preferredWidth: 1
                    onClicked: {
                        chart.dimension = modelData.key
                        bars.positionViewAtBeginning()
                    }
                }
            }
        }
        RowLayout {
            visible: !chart.desk.matrix
            Layout.fillWidth: true; Layout.leftMargin: 9; Layout.rightMargin: 19; spacing: 8
            Text {
                text: "按意见条数排列"; color: "#637469"; font.pixelSize: 12
                Layout.fillWidth: true
            }
            Repeater {
                model: ["意见", "文件", "来源组"]
                delegate: Text {
                    required property string modelData
                    text: modelData; font.pixelSize: 12; color: "#637469"
                    Layout.preferredWidth: chart.numberWidth; horizontalAlignment: Text.AlignRight
                }
            }
        }
        ListView {
            id: bars; objectName: "caseChart"
            visible: !chart.desk.matrix
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 3; clip: true
            model: chart.buckets; boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            Text {
                visible: bars.count === 0; anchors.centerIn: parent; color: "#5e7265"; font.pixelSize: 14
                text: chart.desk.library.total ? "没有匹配的意见，请放宽左侧的筛选条件。" : "保存第一条复核意见后即可查看分布。"
            }
            delegate: Button {
                id: bar; objectName: "caseChartBar"
                required property var modelData
                readonly property bool chosen: chart.desk.selectedKey(chart.dimension) === modelData.key
                readonly property string bucketKey: modelData.key
                width: bars.width - 10; height: chart.compact ? 38 : 43; padding: 9
                Accessible.name: modelData.label + " " + modelData.notes + " 条意见，" + modelData.families + " 个来源组"
                onClicked: chart.narrow(chart.dimension, modelData)
                background: Rectangle {
                    color: bar.chosen ? "#e4eee2" : bar.hovered ? "#eff3e9" : "transparent"
                    radius: 8; border.width: bar.visualFocus ? 1 : 0; border.color: "#a48143"
                }
                contentItem: RowLayout {
                    spacing: 8
                    Text {
                        id: caption; text: bar.modelData.label; textFormat: Text.PlainText
                        Layout.preferredWidth: chart.labelWidth; elide: Text.ElideRight
                        color: "#345448"; font.pixelSize: 13; font.bold: bar.chosen
                    }
                    Rectangle {
                        Layout.fillWidth: true; height: 9; radius: 4; color: "#e5e9df"
                        Rectangle {
                            height: parent.height; radius: 4; color: bar.chosen ? "#265742" : "#53836b"
                            width: parent.width * bar.modelData.notes / Math.max(1, chart.stats.notes)
                        }
                    }
                    Repeater {
                        model: ["notes", "files", "families"]
                        delegate: Text {
                            required property string modelData
                            text: bar.modelData[modelData]; color: modelData === "notes" ? "#224d3c" : "#50695a"
                            font.bold: modelData === "notes"; font.pixelSize: 13
                            Layout.preferredWidth: chart.numberWidth; horizontalAlignment: Text.AlignRight
                        }
                    }
                }
                ToolTip.visible: hovered && caption.truncated
                ToolTip.text: caption.text.replace(/&/g, "&amp;").replace(/</g, "&lt;")
                HoverHandler { cursorShape: Qt.PointingHandCursor }
            }
        }
        Text {
            visible: !chart.desk.matrix
            Layout.fillWidth: true; wrapMode: Text.Wrap; color: "#5e7465"; font.pixelSize: 12
            text: chart.hint + " 再点已选项可取消筛选。"
        }
    }
}
