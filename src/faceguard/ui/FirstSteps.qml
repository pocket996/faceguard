pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: steps
    objectName: "firstSteps"
    spacing: 0
    Repeater {
        model: [
            {title: "选择照片或视频", body: "从左侧导入，先看画质提示。\n照片还会标出检测到的人脸。"},
            {title: "点中间的“开始检测”", body: "照片逐脸检查生成与篡改，\n视频抽帧检查面部篡改。"},
            {title: "在这里查看结果", body: "点下方按钮核对原画面和判分，\n按需复核或导出报告。"}
        ]
        delegate: Item {
            id: step
            objectName: "firstStep"
            required property var modelData
            required property int index
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredHeight: 1
            Layout.minimumHeight: words.implicitHeight + 8
            Rectangle {
                id: marker
                y: words.y - 2; width: 26; height: 26; radius: 13
                color: step.index === 0 ? "#31634f" : "#e5ede2"
                Text {
                    anchors.centerIn: parent; font.bold: true; font.pixelSize: 14
                    text: step.index + 1; color: step.index === 0 ? "#fffdf6" : "#35634f"
                }
            }
            Rectangle {
                visible: step.index < 2; x: 12; y: marker.y + marker.height + 5
                width: 1; height: Math.max(0, step.height - marker.height - 10)
                color: "#c9d9c8"
            }
            Column {
                id: words
                x: 37; width: parent.width - x; anchors.verticalCenter: parent.verticalCenter
                spacing: steps.height < 320 ? 5 : 8
                Text {
                    text: step.modelData.title; width: parent.width; wrapMode: Text.Wrap
                    color: "#294f42"; font.pixelSize: 16; font.bold: true
                }
                Text {
                    objectName: "firstStepExplanation"
                    text: step.modelData.body; width: parent.width; wrapMode: Text.Wrap
                    color: "#526a5d"; font.pixelSize: 13; lineHeight: 1.35
                }
            }
        }
    }
}
