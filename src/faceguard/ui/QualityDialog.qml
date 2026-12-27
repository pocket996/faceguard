import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppDialog {
    id: popup
    objectName: "qualityDialog"
    readonly property var probe: controller.preflight
    width: 628
    title: "素材预检"
    eyebrow: "谛听  /  画面质量"
    subtitle: controller.mediaKind === "video" ? "抽查少量画面，其他时段的光线与遮挡可能不同。" :
                                               "按原图人脸区域检查画质，多人照片优先列出需要留意的人脸。"
    footerNote: "预检只提示素材质量，不影响检测分数。"
    confirmText: "知道了"
    contentItem: ColumnLayout {
        spacing: 12
        Text {
            Layout.fillWidth: true; font.pixelSize: 14; color: "#315545"; font.bold: true
            text: controller.fileName; textFormat: Text.PlainText; elide: Text.ElideMiddle
        }
        Text {
            Layout.fillWidth: true; color: "#536c60"; font.pixelSize: 14
            visible: !popup.probe.details.length
            text: popup.probe.summary || "正在读取素材…"
        }
        ListView {
            id: qualityRows; objectName: "qualityRows"
            visible: count > 0; clip: true; spacing: 6
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(contentHeight, 404)
            boundsBehavior: Flickable.StopAtBounds; model: popup.probe.details
            ScrollBar.vertical: ScrollBar {}
            delegate: Rectangle {
                id: quality
                required property var modelData
                readonly property bool warn: ["warn","error"].includes(modelData.level)
                width: qualityRows.width-12; height: body.implicitHeight+24
                radius: 10; color: warn ? "#f6efe0" : "#edf2e9"
                ColumnLayout {
                    id: body; anchors.left: parent.left; anchors.right: parent.right
                    anchors.leftMargin: 16; anchors.rightMargin: 16; anchors.verticalCenter: parent.verticalCenter
                    spacing: 4
                    RowLayout {
                        Layout.fillWidth: true; spacing: 14
                        Text { text: quality.modelData.label; color: "#244b3e"; font.pixelSize: 14; font.bold: true }
                        Text {
                            Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; wrapMode: Text.Wrap
                            text: quality.modelData.value; color: quality.warn ? "#805019" : "#315545"
                            font.pixelSize: 13; font.bold: quality.warn
                        }
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        text: quality.modelData.hint; visible: !!text
                        color: quality.warn ? "#754f23" : "#4f6859"; font.pixelSize: 13
                    }
                }
            }
        }
    }
}
