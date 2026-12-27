import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

Item {
    id: desk; objectName: "reviewDesk"
    signal backRequested(int index)
    property bool returnToSequence: false
    signal workspaceRequested()
    signal reportRequested()
    signal caseRequested(string noteId)
    readonly property var session: controller.review
    readonly property bool compact: height < 640
    function suggestInterval(first, last) {
        if (visible && session.video && first >= 0 && last > first)
            interval.chooseRange(first, last)
    }
    onVisibleChanged: if (!visible) {
        if (comparison.visible) comparison.close()
        if (clip.visible) clip.close()
        if (editor.visible) editor.close()
        if (interval.visible) interval.close()
        picture.fit()
    }
    Connections {
        target: desk.session
        function onContextChanged() {
            if (comparison.visible) comparison.close()
            if (clip.visible) clip.close()
            if (editor.visible) editor.close()
            if (interval.visible) interval.close()
        }
    }
    ReviewEditor { id: editor }
    SourceComparison { id: comparison }
    ClipReview { id: clip; objectName: "deskClipReview" }
    ReviewInterval {
        id: interval
        onMark: function(begin, end) { editor.showForm(false,{},begin,end) }
        onPlay: function(begin, end) { clip.review(controller.previewUrl, (begin+end)/2,begin,end) }
    }
    Shortcut { sequence: "Escape"; enabled: desk.visible && picture.drawing && !editor.visible; onActivated: picture.resetDraw() }
    ColumnLayout {
        anchors.fill: parent; spacing: desk.compact ? 10 : 15
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            ColumnLayout {
                Layout.fillWidth: true; spacing: 5
                RowLayout {
                    spacing: 16
                    Text { text: "人工复核"; font.family: "SimSun"; color: "#294f42"; font.bold: true; font.pixelSize: 25 }
                    Text { text: desk.session.counts; color: "#436656"; font.pixelSize: 14 }
                }
                Text {
                    text: controller.fileName + "   ·   " + desk.session.batchLabel
                    Layout.fillWidth: true; textFormat: Text.PlainText; elide: Text.ElideMiddle
                    color: "#586e62"; font.pixelSize: 12
                }
            }
            AppButton {
                objectName: "reviewCompare"; text: "对照原片"; implicitWidth: 92; implicitHeight: 40
                enabled: picture.ready && !desk.session.busy && !picture.drawing
                onClicked: if (desk.session.checkSource()) comparison.choose()
            }
            AppButton {
                objectName: "reviewReport"; text: "检测报告"; implicitWidth: 92; implicitHeight: 40
                enabled: !desk.session.busy && !picture.drawing
                onClicked: desk.reportRequested()
            }
            AppButton {
                objectName: "reviewToResults"
                text: desk.returnToSequence ? "返回时序复核" : desk.session.selectedDetailIndex >= 0 ? "查看此脸热力图" : "检测结果"
                enabled: !desk.session.busy; implicitHeight: 40
                onClicked: desk.backRequested(desk.session.selectedDetailIndex)
            }
            AppButton { objectName: "reviewToWorkspace"; text: "返回工作台"; enabled: !desk.session.busy; primary: true; implicitHeight: 40; onClicked: desk.workspaceRequested() }
        }
        RowLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 16
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true
                radius: 16; color: "#fcfbf7"; border.color: "#dfe2d6"
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: desk.compact ? 13 : 17; spacing: desk.compact ? 9 : 12
                    RowLayout {
                        Layout.fillWidth: true; spacing: 7
                        Text { text: desk.session.positionLabel; elide: Text.ElideRight; Layout.fillWidth: true; color: "#2b5343"; font.pixelSize: 14; font.bold: true }
                        AppButton {
                            objectName: "reviewReplay"; visible: desk.session.video; implicitHeight: 34; implicitWidth: 60
                            enabled: desk.session.seconds >= 0 && !picture.drawing; text: "回放"
                            onClicked: {
                                if (!desk.session.checkSource()) return
                                const segment=desk.session.clip
                                clip.review(controller.previewUrl,segment.center,segment.start,segment.end)
                            }
                        }
                        AppButton {
                            objectName: "pickReviewInterval"; text: "定位与补采"; visible: desk.session.video
                            implicitHeight: 34; implicitWidth: 94; enabled: desk.session.duration > 0 && !picture.drawing && !desk.session.busy
                            onClicked: interval.choose()
                        }
                        AppButton {
                            objectName: "drawFace"; text: picture.drawing ? "退出框选" : "框选人脸"
                            implicitHeight: 34; implicitWidth: 84; primary: picture.drawing
                            enabled: picture.ready && !desk.session.busy
                            onClicked: picture.toggleDraw()
                        }
                        AppButton { objectName: "zoomReviewOut"; implicitHeight: 34; implicitWidth: 34; text: "－"; enabled: picture.zoom>1 && !picture.drawing; onClicked: picture.zoom-=.5 }
                        AppButton {
                            implicitHeight: 34; implicitWidth: 56; quiet: true; text: Math.round(picture.zoom*100)+"%"
                            Accessible.name: "恢复适应画面"; enabled: !picture.drawing; onClicked: picture.fit()
                        }
                        AppButton { objectName: "zoomReviewIn"; implicitHeight: 34; implicitWidth: 34; text: "＋"; enabled: picture.zoom<4 && !picture.drawing; onClicked: picture.zoom+=.5 }
                    }
                    ReviewCanvas { id: picture; Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 110 }
                    VideoTimeline { reviewMode: true; Layout.fillWidth: true; enabled: !picture.drawing && !desk.session.busy }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 8
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.Wrap; lineHeight: 1.3
                            font.pixelSize: 13; maximumLineCount: 3; elide: Text.ElideRight
                            color: picture.drawing ? "#805522" : "#224c3d"
                            text: picture.drawing ? picture.hint || (picture.hasDraft ? "拖动可重新框选。补查时请保留脸部四周的留白。" : "在画面内拖出矩形，框住一张脸并保留少许留白。") : desk.session.selectionText
                            ToolTip.visible: inspect.containsMouse && truncated
                            ToolTip.text: text
                            MouseArea { id: inspect; anchors.fill: parent; acceptedButtons: Qt.NoButton; hoverEnabled: true }
                        }
                        AppButton {
                            objectName: "checkRegion"; visible: picture.drawing; enabled: picture.hasDraft && !desk.session.busy
                            text: "区域补查"; implicitHeight: 38
                            onClicked: if (desk.session.recheck(picture.draft,-1,-1)) picture.resetDraw()
                        }
                        AppButton {
                            objectName: "saveManualBox"; visible: picture.drawing; enabled: picture.hasDraft && !desk.session.busy
                            text: "保存补标"; primary: true; implicitHeight: 38
                            onClicked: editor.showForm(false,picture.draft,-1,-1)
                        }
                        AppButton {
                            objectName: "writeReview"; visible: !picture.drawing && !desk.session.busy && !desk.session.focusId
                            enabled: picture.ready; implicitHeight: 39; primary: true
                            text: "记录意见"
                            onClicked: editor.showForm(false,{},-1,-1)
                        }
                        AppButton { visible: desk.session.busy; objectName: "cancelReviewCheck"; implicitHeight: 38; text: "取消补查"; onClicked: desk.session.cancelRecheck() }
                    }
                    Text {
                        Layout.fillWidth: true; font.pixelSize: 12; wrapMode: Text.Wrap; textFormat: Text.PlainText
                        color: desk.session.error ? "#953d26" : "#596f64"
                        text: desk.session.busy ? desk.session.progress : desk.session.message ||
                              (desk.session.video ? "短刻度表示没有可分析的人脸。时间按标称帧率估算，回放不会自动补做检测。" :
                               "实线为模型框，虚线为人工选区。请区分位置错误和分类错误。")
                    }
                }
            }
            ReviewRail {
                id: rail
                Layout.preferredWidth: desk.width < 1130 ? 356 : 388
                Layout.minimumWidth: 356; Layout.fillHeight: true
                enabled: !picture.drawing && !desk.session.busy
                onEdit: editor.showForm(true,{},-1,-1)
                onManage: desk.caseRequested(desk.session.focusId)
                onCheckInterval: interval.choose()
                onCheckRegion: function(area) { desk.session.recheck(area,-1,-1) }
            }
        }
    }
}
