import QtQuick
import QtQuick.Layouts

ColumnLayout {
    spacing: 8
    Text { text: "快捷操作"; color: "#294e41"; font.pixelSize: 19; font.bold: true }
    Repeater {
        model: [
            ["Ctrl + O", "选择照片，可多选"],
            ["Ctrl + Shift + O", "选择视频，可多选"],
            ["Ctrl + B", "在工作台打开检测队列与回归评测入口"],
            ["Ctrl + R", "查看当前检测结果"],
            ["Ctrl + H", "查看历史与对比批次"],
            ["Ctrl + K", "查看案例与统计"],
            ["Ctrl + F", "搜索历史、案例或队列中的文件"],
            ["Ctrl + ,", "打开设置"],
            ["F1   /   Esc", "查看使用说明  /  关闭弹窗"]
        ]
        RowLayout {
            required property var modelData
            Layout.fillWidth: true; spacing: 17
            Rectangle {
                radius: 6; color: "#edf1e8"; border.color: "#dce4d7"
                implicitWidth: 153; implicitHeight: 29
                Text { anchors.centerIn: parent; font.pixelSize: 13; font.bold: true; text: modelData[0]; color: "#305748" }
            }
            Text { Layout.fillWidth: true; text: modelData[1]; font.pixelSize: 14; color: "#345448" }
        }
    }
    Text {
        text: "视频时间轴用左右键切换，上下键定位提示片段或人脸。在「时序复核」中，点曲线后可用左右键沿轨迹或全片逐点查看。"
        Layout.fillWidth: true; color: "#556c5e"; font.pixelSize: 12; wrapMode: Text.Wrap
    }
    Item { Layout.fillHeight: true }
}
