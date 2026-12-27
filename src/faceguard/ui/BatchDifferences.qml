pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: board
    required property var dataMap
    readonly property var diff: dataMap.diff || ({})
    property string selection: ""
    property string feedback: ""
    signal exportRequested()
    readonly property var rows: selection ? (diff.rows || []).filter(row => row.kind === selection) : diff.rows || []
    readonly property int col: Math.floor((width - 100) * .19)
    signal inspect(int left, int right)
    spacing: height < 500 ? 8 : 12

    function reset() {
        selection = ""
        feedback = ""
        ledger.positionViewAtBeginning()
    }
    function ink(kind) {
        if (kind === "added") return "#9c3c26"
        if (kind === "removed") return "#366884"
        if (kind === "location" || kind === "sampling") return "#865a20"
        return kind === "unknown" ? "#647169" : "#315b4b"
    }

    RowLayout {
        Layout.fillWidth: true; spacing: 10
        Repeater {
            model: board.dataMap.sides || []
            Rectangle {
                id: side
                required property var modelData
                required property int index
                Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: 69
                color: "#eef2e9"; radius: 10
                RowLayout {
                    anchors.fill: parent; anchors.margins: 12; spacing: 12
                    Text {
                        text: side.index ? "乙" : "甲"; color: "#285344"
                        font.family: "SimSun"; font.pixelSize: 22; font.bold: true
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 4
                        RowLayout {
                            Layout.fillWidth: true; spacing: 10
                            Text {
                                Layout.fillWidth: true; text: side.modelData.fileName + "  ·  第 " + side.modelData.number + " 批"
                                textFormat: Text.PlainText; elide: Text.ElideMiddle
                                font.pixelSize: 14; font.bold: true; color: "#274e40"
                            }
                            Text { text: side.modelData.time; color: "#596e60"; font.pixelSize: 12 }
                        }
                        Text {
                            id: models
                            Layout.fillWidth: true; text: side.modelData.models
                            textFormat: Text.PlainText; elide: Text.ElideRight; color: "#526b5c"; font.pixelSize: 12
                            ToolTip.visible: modelHover.hovered && truncated
                            ToolTip.text: text.replace(/&/g, "&amp;").replace(/</g, "&lt;")
                            HoverHandler { id: modelHover }
                        }
                    }
                }
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true; spacing: 5
        Repeater {
            model: [{key:"", label:"全部", value:(board.diff.rows || []).length}].concat(board.diff.metrics || [])
            Button {
                id: facet
                required property var modelData
                objectName: "diffFilter_" + modelData.key
                readonly property bool chosen: board.selection === modelData.key
                Layout.fillWidth: true; Layout.preferredWidth: 1
                padding: 6; implicitHeight: 38; enabled: modelData.value > 0
                Accessible.name: modelData.label + " " + modelData.value + " 项"
                onClicked: {
                    board.selection = chosen ? "" : modelData.key
                    board.feedback = ""
                    ledger.positionViewAtBeginning()
                }
                background: Rectangle {
                    color: facet.chosen ? "#295644" : facet.hovered && facet.enabled ? "#e8eee3" : "transparent"
                    radius: 8; border.width: facet.visualFocus ? 2 : 0; border.color: "#aa925a"
                }
                contentItem: Row {
                    spacing: 7
                    leftPadding: Math.max(0, (width - caption.width - quantity.width - spacing) / 2)
                    Text {
                        id: caption; text: facet.modelData.label; font.pixelSize: 13
                        color: facet.chosen ? "#ffffff" : facet.enabled ? "#385748" : "#819186"
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        id: quantity; text: facet.modelData.value; font.pixelSize: 16; font.bold: true
                        color: facet.chosen ? "#ffffff" : facet.enabled ? board.ink(facet.modelData.key) : "#819186"
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
                HoverHandler { cursorShape: facet.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
            }
        }
    }
    component Reading: Text {
        Layout.preferredWidth: board.col; font.pixelSize: 13; elide: Text.ElideRight
        textFormat: Text.PlainText; color: "#375446"
    }
    Rectangle {
        Layout.fillWidth: true; implicitHeight: 33
        color: "#f1f1e9"; radius: 6
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 14; anchors.rightMargin: 26; spacing: 12
            Reading { text: "位置"; Layout.fillWidth: true }
            Reading { text: "任务"; Layout.preferredWidth: 95 }
            Reading { text: "甲  ·  基准" }
            Reading { text: "乙  ·  对照" }
            Reading { text: "变化"; Layout.preferredWidth: 120 }
            Reading { text: "对照"; Layout.preferredWidth: 40 }
        }
    }
    ListView {
        id: ledger
        objectName: "diffRows"; model: board.rows
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        delegate: ItemDelegate {
            id: line
            required property var modelData
            objectName: "diffRow_" + modelData.kind
            readonly property int leftPoint: modelData.left
            readonly property int rightPoint: modelData.right
            width: ledger.width - 12; height: 64; padding: 14; topPadding: 7; bottomPadding: 7
            enabled: leftPoint >= 0 || rightPoint >= 0
            Accessible.name: modelData.label + " " + modelData.task + " " + modelData.change + "，打开双栏对照"
            onClicked: board.inspect(leftPoint, rightPoint)
            background: Rectangle {
                radius: 6; color: line.hovered || line.visualFocus ? "#ecf2e8" : "transparent"
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: "#e3e9df" }
            }
            contentItem: ColumnLayout {
                spacing: 5
                RowLayout {
                    Layout.fillWidth: true; spacing: 12
                    Reading { text: line.modelData.label; Layout.fillWidth: true; font.bold: true }
                    Reading { text: line.modelData.task; Layout.preferredWidth: 95 }
                    Reading { text: line.modelData.before }
                    Reading { text: line.modelData.after }
                    Reading {
                        text: line.modelData.change; Layout.preferredWidth: 120
                        color: board.ink(line.modelData.kind); font.bold: true
                    }
                    Reading { text: line.enabled ? "查看" : "—"; Layout.preferredWidth: 40; color: "#336452" }
                }
                Text {
                    id: extra; Layout.fillWidth: true; textFormat: Text.PlainText
                    text: line.modelData.detail; color: "#657268"; font.pixelSize: 12; elide: Text.ElideRight
                    ToolTip.visible: line.hovered && truncated
                    ToolTip.text: text.replace(/&/g, "&amp;").replace(/</g, "&lt;")
                }
            }
            HoverHandler { cursorShape: line.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Text {
            Layout.fillWidth: true
            text: board.feedback || board.diff.summary || ""; color: "#4c6656"; font.pixelSize: 12; wrapMode: Text.Wrap
        }
        Text { text: "显示 " + ledger.count + " 项  ·  点行定位双栏"; font.pixelSize: 12; color: "#526c60" }
        AppButton {
            objectName: "exportBatchDiff"; text: "导出全部 TXT"; implicitHeight: 34
            ToolTip.visible: hovered; ToolTip.text: "包含两批的全部对照项，不附文件名、路径和手写内容。"
            onClicked: board.exportRequested()
        }
    }
}
