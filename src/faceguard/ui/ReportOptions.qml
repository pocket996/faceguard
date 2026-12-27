import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: options
    required property var desk
    property bool pdf: true
    property alias includeNotes: include.checked
    readonly property var report: controller.report
    readonly property bool compact: height < 540
    radius: 16; color: "#fcfbf7"; border.color: "#dce1d7"
    function reset() {
        pdf = true
        include.checked = false
        protect.checked = true
        nameField.text = ""
    }
    function generate(preview) {
        desk.feedback = ""
        report.generate({alias:nameField.text, format:pdf ? "pdf" : "txt", includeNotes:include.checked,
                         pictures:pdf ? desk.pictures : [], protect:protect.checked}, preview)
    }
    ColumnLayout {
        anchors.fill: parent; anchors.margins: options.compact ? 15 : 20
        spacing: options.compact ? 10 : 14
        enabled: !options.report.busy
        Text { text: "导出设置"; font.family: "SimSun"; font.bold: true; font.pixelSize: 21; color: "#254e41" }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            AppButton {
                objectName: "reportPdf"; Layout.fillWidth: true; implicitHeight: 36
                text: "PDF 图文"; primary: options.pdf; onClicked: options.pdf = true
            }
            AppButton {
                objectName: "reportTxt"; Layout.fillWidth: true; implicitHeight: 36
                text: "TXT 文字"; primary: !options.pdf; onClicked: options.pdf = false
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 7
            Text { text: "文件别名"; font.pixelSize: 13; font.bold: true; color: "#35584b" }
            TextField {
                id: nameField; objectName: "reportAlias"; maximumLength: 60
                Layout.fillWidth: true; implicitHeight: 40; placeholderText: options.desk.doc.alias || ""
                selectByMouse: true; color: "#294f42"; font.pixelSize: 14; leftPadding: 10
                background: Rectangle { radius: 8; color: "#f6f6f0"; border.color: parent.activeFocus ? "#537d66" : "#d2d8ca" }
            }
            Text { text: "正文不列原文件名和本机路径。"; font.pixelSize: 12; color: "#546c60" }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#e1e4da" }
        ColumnLayout {
            Layout.fillWidth: true; spacing: options.compact ? 4 : 8
            AppSwitch {
                id: include; objectName: "includeReportNotes"; implicitHeight: 36
                text: "附复核记录和依据"; enabled: (options.desk.doc.notes || []).length > 0
                onCheckedChanged: if (!checked) options.desk.pictures = options.desk.pictures.filter(c => !c.startsWith("R"))
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; lineHeight: 1.25
                color: include.checked ? "#8c5825" : "#5d7064"; font.pixelSize: 12
                text: include.checked ? "将包含本批次全部意见和补查。分享前请核对备注中的个人信息。" : "默认只导出原检测。左侧筛选不改变导出范围。"
            }
            RowLayout {
                visible: options.pdf; Layout.fillWidth: true
                Text { text: "配图  " + options.desk.pictures.length + " / 6"; color: "#33584a"; font.pixelSize: 13; font.bold: true }
                Item { Layout.fillWidth: true }
                AppButton { objectName: "clearPlates"; text: "清空配图"; implicitHeight: 29; implicitWidth: 76; quiet: true; enabled: options.desk.pictures.length > 0; onClicked: options.desk.pictures = [] }
            }
            Text {
                visible: options.pdf; Layout.fillWidth: true; wrapMode: Text.Wrap; lineHeight: 1.22
                color: "#526c60"; font.pixelSize: 12
                text: options.desk.pictures.length ? options.desk.pictures.join("   ") : "点左侧条目的“附图”选择画面，片段采用组内首帧。"
            }
            AppSwitch {
                id: protect; objectName: "protectReportFaces"; checked: true; implicitHeight: 34
                visible: options.pdf && options.desk.pictures.length > 0
                text: "仅保留选区，遮盖其他已检出脸"
            }
            Text {
                visible: protect.visible; color: "#88562c"; font.pixelSize: 12; wrapMode: Text.Wrap
                Layout.fillWidth: true
                text: protect.checked ? "选区内可能有漏检人脸，请预览核对。" : "将附完整画面，可能包含旁人和背景。"
            }
        }
        Item { Layout.fillHeight: true }
        Text {
            Layout.fillWidth: true; visible: !!text
            text: options.desk.feedback || options.report.message
            textFormat: Text.PlainText; color: options.desk.feedback || options.report.error ? "#963e29" : "#285e45"
            wrapMode: Text.WrapAnywhere; maximumLineCount: 2; elide: Text.ElideMiddle; font.pixelSize: 12
            ToolTip.visible: tip.hovered && truncated; ToolTip.text: text
            HoverHandler { id: tip }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            AppButton { objectName: "reportPreview"; visible: options.pdf; text: "预览 PDF"; implicitWidth: 110; implicitHeight: 40; onClicked: options.generate(true) }
            AppButton { objectName: "reportSave"; Layout.fillWidth: true; text: options.report.busy ? "生成中…" : "保存报告"; primary: true; implicitHeight: 40; onClicked: options.generate(false) }
        }
    }
}
