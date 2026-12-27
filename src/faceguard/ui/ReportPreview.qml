import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: popup
    objectName: "pdfViewer"
    property bool wide: false
    readonly property var report: controller.report
    parent: Overlay.overlay; anchors.centerIn: parent
    width: Math.min(parent ? parent.width - 60 : 850, 960)
    height: parent ? parent.height - 42 : 660
    modal: true; focus: true; padding: 16
    onClosed: { report.closePreview(); wide = false }
    background: Rectangle { radius: 16; color: "#f9f9f4" }
    Overlay.modal: Rectangle { color: "#8e1d352b" }
    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Text { text: "报告预览"; font.pixelSize: 21; font.bold: true; color: "#294f42"; font.family: "SimSun" }
            Item { Layout.fillWidth: true }
            AppButton { objectName: "previousPdf"; text: "上一页"; enabled: popup.report.page > 1; implicitHeight: 34; onClicked: popup.report.gotoPage(popup.report.page-1) }
            Text { text: popup.report.page + " / " + popup.report.pageCount; font.pixelSize: 14; color: "#355b4a" }
            AppButton { objectName: "nextPdf"; text: "下一页"; enabled: popup.report.page < popup.report.pageCount; implicitHeight: 34; onClicked: popup.report.gotoPage(popup.report.page+1) }
            AppButton { objectName: "pdfZoom"; text: popup.wide ? "适应整页" : "适应宽度"; implicitHeight: 34; onClicked: popup.wide = !popup.wide }
            AppButton { objectName: "closePdf"; text: "完成"; primary: true; implicitHeight: 34; onClicked: popup.close() }
        }
        Rectangle {
            Layout.fillWidth: true; Layout.fillHeight: true; color: "#dce3da"; radius: 9
            Flickable {
                id: view
                anchors.fill: parent; anchors.margins: 12; clip: true
                contentWidth: width; contentHeight: paper.height
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {}
                Image {
                    id: paper; objectName: "reportPaper"
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: popup.wide ? view.width-12 : Math.min(view.width-12,view.height/1.415)
                    height: width*1.415; source: popup.report.pageUrl
                    cache: false; fillMode: Image.PreserveAspectFit
                    onSourceChanged: view.contentY = 0
                }
            }
        }
    }
}
