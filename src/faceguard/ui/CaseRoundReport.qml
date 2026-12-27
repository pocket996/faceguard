pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppDialog {
    id: dialog
    objectName: "caseRoundReport"
    readonly property var report: controller.cases.roundReport
    readonly property var summary: report.summary
    property string issue: ""
    signal locateRequested(int index, string code)
    width: Math.min(660, parent ? parent.width - 60 : 660)
    eyebrow: "案例库    /    连续复核"
    title: "本轮复核报告"
    subtitle: "开始于 " + (summary.started || "").slice(0, 16).replace("T", " ") +
              "（北京时间）    ·    共 " + (summary.total || 0) + " 条意见"
    closeEnabled: !report.busy
    closePolicy: report.busy ? Popup.NoAutoClose : Popup.CloseOnEscape | Popup.CloseOnPressOutside
    standardButtons: Dialog.NoButton
    onClosed: {
        issue = ""
        report.clear()
    }

    contentItem: ColumnLayout {
        spacing: 13
        Rectangle {
            Layout.fillWidth: true; implicitHeight: 96
            color: "#eef3ea"; radius: 12
            GridLayout {
                anchors.fill: parent; anchors.margins: 16
                columns: 3; columnSpacing: 24; rowSpacing: 12; uniformCellWidths: true
                Repeater {
                    model: dialog.summary.statuses || []
                    RowLayout {
                        id: metric
                        required property var modelData
                        Layout.fillWidth: true; spacing: 8
                        Text {
                            text: metric.modelData.label; color: "#4d685a"; font.pixelSize: 13
                            Layout.fillWidth: true
                        }
                        Text {
                            objectName: "roundCount_" + metric.modelData.key
                            text: metric.modelData.count; font.pixelSize: 18; font.bold: true
                            color: metric.modelData.key === "remaining" ? "#93642d" : "#234f40"
                        }
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Text { text: dialog.issue || "问题分布"; font.pixelSize: 16; font.bold: true; color: "#294d3f" }
            Item { Layout.fillWidth: true }
            Text {
                visible: !dialog.issue
                text: "点击问题查看明细，同一文件可有多条意见"; color: "#637466"; font.pixelSize: 12
            }
            AppButton {
                objectName: "roundShowIssues"; visible: !!dialog.issue
                text: "返回分布"; quiet: true; implicitHeight: 30
                onClicked: dialog.issue = ""
            }
        }
        ListView {
            id: chart
            objectName: "roundIssueChart"
            visible: !dialog.issue; Layout.fillWidth: true
            Layout.preferredHeight: Math.min(156, contentHeight)
            clip: true; boundsBehavior: Flickable.StopAtBounds
            model: dialog.summary.issues || []
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            delegate: ItemDelegate {
                id: bar
                required property var modelData
                objectName: "roundIssueBar"
                width: chart.width - 14; height: 31; padding: 3; hoverEnabled: true
                Accessible.name: modelData.label + " " + modelData.count + " 条，查看明细"
                onClicked: dialog.issue = modelData.label
                background: Rectangle { radius: 5; color: bar.hovered || bar.visualFocus ? "#eef3ea" : "transparent" }
                contentItem: RowLayout {
                    spacing: 12
                    Text {
                        text: bar.modelData.label; Layout.preferredWidth: 94
                        font.pixelSize: 13; color: "#355349"
                    }
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: 8; radius: 4; color: "#e8ece2"
                        Rectangle {
                            width: Math.max(2, parent.width * bar.modelData.count / (dialog.summary.total || 1))
                            height: parent.height; radius: 4; color: "#49785f"
                        }
                    }
                    Text {
                        text: bar.modelData.count + " 条"; Layout.preferredWidth: 72
                        horizontalAlignment: Text.AlignRight; font.pixelSize: 13; color: "#335e4c"
                    }
                    Text { text: "›"; font.pixelSize: 18; color: "#49785f" }
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
            }
        }
        ListView {
            id: details
            objectName: "roundIssueDetails"
            visible: !!dialog.issue; clip: true; boundsBehavior: Flickable.StopAtBounds
            Layout.fillWidth: true; Layout.preferredHeight: 156
            model: dialog.issue ? dialog.report.details(dialog.issue) : []
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
            delegate: RowLayout {
                id: entry
                required property var modelData
                width: details.width - 15; height: 39; spacing: 9
                Text { text: entry.modelData.number; Layout.preferredWidth: 43; color: "#657768"; font.pixelSize: 12 }
                Text { text: entry.modelData.code; Layout.fillWidth: true; font.pixelSize: 13; color: "#28523e"; font.bold: true }
                Text { text: entry.modelData.kind + "  ·  " + entry.modelData.task; Layout.preferredWidth: 136; color: "#355349"; font.pixelSize: 13 }
                Text { text: entry.modelData.status; Layout.preferredWidth: 90; color: "#526653"; font.pixelSize: 13 }
                Item {
                    implicitWidth: 65; implicitHeight: 31
                    AppButton {
                        objectName: "roundLocate"; anchors.fill: parent
                        text: "定位"; visible: entry.modelData.remainingIndex >= 0; enabled: !dialog.report.busy
                        onClicked: {
                            dialog.locateRequested(entry.modelData.remainingIndex, entry.modelData.code)
                            dialog.close()
                        }
                    }
                }
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: "#dfe4d9" }
        Text {
            Layout.fillWidth: true; font.pixelSize: 13; color: "#50695d"; wrapMode: Text.Wrap; lineHeight: 1.35
            text: "导出全部意见的编号、媒体类型、任务、问题和处理结果。可用 FG 编号回查。报告不含画面、文件名、路径和手写内容。"
        }
    }
    footer: Item {
        implicitHeight: 78
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 24; anchors.rightMargin: 24; spacing: 10
            Text {
                objectName: "roundReportNotice"
                Layout.fillWidth: true; font.pixelSize: 13; color: dialog.report.error ? "#953f26" : "#456552"
                text: dialog.report.message || "已保存但未核实的意见单独计数。"
                textFormat: Text.PlainText; wrapMode: Text.Wrap
            }
            AppButton {
                objectName: "roundExportTxt"; text: "导出 TXT"; implicitHeight: 38
                enabled: !dialog.report.busy; onClicked: dialog.report.save("txt")
            }
            AppButton {
                objectName: "roundExportPdf"; text: "导出 PDF"; implicitHeight: 38; primary: true
                enabled: !dialog.report.busy; onClicked: dialog.report.save("pdf")
            }
        }
    }
}
