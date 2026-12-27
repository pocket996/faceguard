import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: page
    objectName: "resultPage"
    signal backRequested()
    signal reportRequested()
    signal intervalRequested(int frame, int detail, real first, real last)
    property int viewMode: 0
    property var pendingSequence: null
    readonly property bool inSequence: sequence.active
    function rememberSequence() {
        pendingSequence = sequence.item ? sequence.item.bookmark() : null
    }
    property real overlayOpacity: 0.6
    readonly property url heatmapSource: controller.heatmapUrl
    readonly property bool heatmapReady: heatmapProbe.status === Image.Ready
    property bool hasPhoto: !!controller.fileName && controller.mediaKind === "image"
    property url displayedSource: controller.selectedFrameUrl.toString() ? controller.selectedFrameUrl : (page.hasPhoto ? controller.previewUrl : "")
    readonly property bool hasImage: page.hasPhoto || !!controller.selectedFrameUrl.toString()
    readonly property bool compact: page.height < 620
    property int markerMode: 1
    readonly property bool hasPoints: controller.detailMarkers.some(face => face.points.length > 0)
    readonly property bool inspectingOriginal: compareOriginal.visible && compareOriginal.down
    property real zoom: 1
    property real panX: 0.5
    property real panY: 0.5
    onZoomChanged: { panX = 0.5; panY = 0.5 }
    function fitImage() { zoom = 1; panX = 0.5; panY = 0.5 }
    function playHighlight(index) {
        const target = clipReview.highlights[index]
        if (!target || !controller.canReplay()) return
        clipReview.review(controller.previewUrl, target.center, target.start, target.end)
        clipReview.highlightIndex = index
    }
    ClipReview {
        id: clipReview
        highlights: timeline.dataMap.playback || []
        onBrowseRequested: function(index) { page.playHighlight(index) }
        onLocateRequested: function(detail) {
            close()
            if (detail !== controller.selectedDetailIndex) controller.selectDetail(detail)
        }
    }
    onVisibleChanged: if (!visible) {
        if (clipReview.visible) clipReview.close()
        sequence.active = false
    } else if (pendingSequence) {
        sequence.active = true
        pendingSequence = null
    }
    Connections {
        target: controller.review
        function onContextChanged() { page.pendingSequence = null }
    }
    Connections {
        target: controller
        function onMediaOpened() {
            if (clipReview.visible) clipReview.close()
            sequence.active = false
            page.viewMode = 0
        }
    }
    Image { id: heatmapProbe; source: page.heatmapSource; visible: false; asynchronous: true }

    ColumnLayout {
        anchors.fill: parent; spacing: page.compact ? 10 : 16
        RowLayout {
            Layout.fillWidth: true
            Column { spacing: 6; Layout.fillWidth: true
                Text { text: sequence.active ? "视频时序复核" : "检测结果与热力图"; color: "#355349"; font.family: "SimSun"; font.pixelSize: 28 }
                Text { width: parent.width; elide: Text.ElideMiddle; textFormat: Text.PlainText; text: controller.fileName || "先导入媒体，再查看分析结果"; color: "#586e62"; font.pixelSize: 12 }
            }
            AppButton {
                objectName: "videoSequenceToggle"
                text: sequence.active ? "回到检测结果" : "时序复核"
                visible: controller.mediaKind === "video" && controller.videoTimeline.samples.length > 0
                enabled: !controller.busy && !controller.review.busy
                onClicked: sequence.active = !sequence.active
            }
            AppButton {
                objectName: "enterReview"; text: "人工复核"; primary: true
                enabled: controller.hasResult && !controller.busy
                onClicked: {
                    if (sequence.item) { sequence.item.enterReview(false); return }
                    if (!controller.review.enter(controller.selectedDetailIndex))
                        controller.showError(controller.review.message || "暂时无法打开复核。")
                }
            }
            AppButton { objectName: "saveReport"; text: "检测报告与导出"; enabled: controller.hasResult && !controller.busy; onClicked: page.reportRequested() }
            AppButton { text: "返回工作台 ↗"; onClicked: page.backRequested() }
        }
        Loader {
            id: sequence
            active: false; visible: active
            Layout.fillWidth: true; Layout.fillHeight: true
            sourceComponent: Component {
                VideoSequence {
                    initialSelection: page.pendingSequence
                    onInspect: function(index) {
                        page.viewMode = 1
                        controller.selectDetail(index)
                        sequence.active = false
                    }
                    onIntervalRequested: (frame, detail, first, last) => page.intervalRequested(frame, detail, first, last)
                }
            }
        }
        RowLayout {
            visible: !sequence.active
            Layout.fillWidth: true; spacing: 18
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true
                radius: 18; color: "#fcfbf7"; border.color: "#e1dfd3"
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: page.compact ? 14 : 18; spacing: page.compact ? 9 : 13
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Repeater { model: ["原图", "热力图叠加", "并排对比"]
                            AppButton {
                                required property string modelData
                                required property int index
                                text: modelData; primary: page.viewMode === index
                                enabled: index === 0 || faces.count > 0
                                implicitWidth: [54, 90, 82][index]; implicitHeight: 38
                                onClicked: page.viewMode = index
                            }
                        }
                        AppButton {
                            objectName: "markerMode"
                            visible: controller.detailMarkers.length > 0
                            implicitWidth: 90; implicitHeight: 38
                            text: page.markerMode === 0 ? "显示人脸框" : page.markerMode === 1 && page.hasPoints ? "显示五点" : "隐藏标注"
                            onClicked: page.markerMode = page.markerMode === 0 ? 1 : page.markerMode === 1 && page.hasPoints ? 2 : 0
                        }
                        AppButton {
                            id: compareOriginal
                            objectName: "holdOriginal"
                            visible: page.hasPhoto && (controller.detailMarkers.length > 0 && page.markerMode > 0 || page.viewMode !== 0)
                            implicitWidth: 94; implicitHeight: 38
                            text: down ? "松开还原" : "按住看原图"
                            Accessible.name: "按住暂时隐藏标注和热力图，松开还原"
                            ToolTip.visible: hovered && !down
                            ToolTip.delay: 650
                            ToolTip.text: "按住鼠标或聚焦后按住空格键对照原图，缩放和位置保持不变。"
                        }
                        Item { Layout.fillWidth: true }
                        AppButton { text: "适应"; implicitWidth: 52; enabled: page.hasImage; onClicked: page.fitImage() }
                        AppButton { text: "－"; implicitWidth: 34; enabled: page.hasImage && page.zoom > 1; onClicked: page.zoom = Math.max(1, page.zoom - 0.25) }
                        Text { text: Math.round(page.zoom * 100) + "%"; color: "#586e62"; font.pixelSize: 11 }
                        AppButton { text: "＋"; implicitWidth: 34; enabled: page.hasImage && page.zoom < 3; onClicked: page.zoom = Math.min(3, page.zoom + 0.25) }
                    }
                    RowLayout {
                        Layout.fillWidth: true; Layout.fillHeight: true; spacing: 12
                        Repeater {
                            model: page.viewMode === 2 ? 2 : 1
                            Rectangle {
                                required property int index
                                readonly property bool showOverlay: page.viewMode === 1 || (page.viewMode === 2 && index === 1)
                                Layout.fillWidth: true; Layout.fillHeight: true; radius: 12; color: "#efefe5"; clip: true
                                Text { x: 12; y: 10; z: 3; text: page.inspectingOriginal ? "原图 · 已暂时隐藏标注" : showOverlay ? "模型关注区域" : controller.mediaKind === "video" ? "视频采样帧" : "原始图像"; color: "#355349"; font.pixelSize: 11 }
                                Flickable {
                                    id: viewport
                                    objectName: "resultViewport"
                                    property bool synchronizing: false
                                    anchors.fill: parent; anchors.margins: 30
                                    contentWidth: width * page.zoom; contentHeight: height * page.zoom; clip: true
                                    boundsBehavior: Flickable.StopAtBounds
                                    function alignViews() {
                                        synchronizing = true
                                        contentX = Math.max(0, contentWidth - width) * page.panX
                                        contentY = Math.max(0, contentHeight - height) * page.panY
                                        synchronizing = false
                                    }
                                    onContentWidthChanged: alignViews()
                                    onContentHeightChanged: alignViews()
                                    onContentXChanged: if (!synchronizing && contentWidth > width && Math.abs(contentX / (contentWidth - width) - page.panX) > 0.0001) page.panX = Math.max(0, Math.min(1, contentX / (contentWidth - width)))
                                    onContentYChanged: if (!synchronizing && contentHeight > height && Math.abs(contentY / (contentHeight - height) - page.panY) > 0.0001) page.panY = Math.max(0, Math.min(1, contentY / (contentHeight - height)))
                                    Connections {
                                        target: page
                                        function onPanXChanged() { viewport.alignViews() }
                                        function onPanYChanged() { viewport.alignViews() }
                                    }
                                    Image { id: original; objectName: "resultOriginal"; width: viewport.contentWidth; height: viewport.contentHeight; source: page.displayedSource; autoTransform: true; fillMode: Image.PreserveAspectFit; sourceSize.width: 2400; cache: false }
                                    Image { objectName: "heatmapOverlay"; width: viewport.contentWidth; height: viewport.contentHeight; source: page.heatmapSource; visible: !page.inspectingOriginal && showOverlay && page.heatmapReady; opacity: page.overlayOpacity; fillMode: Image.PreserveAspectFit }
                                    FaceOverlay {
                                        image: original
                                        markers: !page.inspectingOriginal && page.markerMode && !(page.viewMode === 2 && showOverlay) ? controller.detailMarkers : []
                                        showPoints: page.markerMode === 2; selectable: true
                                        onPicked: function(detail) { controller.selectDetail(detail) }
                                    }
                                }
                                Rectangle {
                                    visible: !page.inspectingOriginal && showOverlay && !page.heatmapReady
                                    anchors.centerIn: parent; width: Math.min(parent.width - 24, 295); height: 110
                                    radius: 14; color: "#f6f5ed"; border.color: "#daddce"; opacity: 0.97
                                    Column { anchors.centerIn: parent; width: parent.width - 24; spacing: 10
                                        Text { anchors.horizontalCenter: parent.horizontalCenter; text: heatmapProbe.status === Image.Error ? "热力图无法读取" : controller.detailBusy ? "正在准备热力图" : "模型关注区域"; font.family: "SimSun"; font.pixelSize: 20; color: "#355349" }
                                        Text { width: parent.width; text: heatmapProbe.status === Image.Error ? "结果文件可能已移动或损坏，请重新选择人脸" : controller.heatmapStatus; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap; color: "#586e62"; font.pixelSize: 11; lineHeight: 1.5 }
                                    }
                                }
                                Text {
                                    anchors.centerIn: parent; visible: !page.hasImage && !showOverlay
                                    width: parent.width - 30; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                                    text: controller.mediaKind !== "video" ? "导入照片后，在此查看原图"
                                        : !controller.hasResult ? "完成视频检测后，可选择采样帧查看"
                                        : faces.count ? "选择右侧人脸，查看对应视频采样帧" : "采样帧中没有可供复核的人脸"
                                    color: "#586e62"; font.pixelSize: 13
                                }
                            }
                        }
                    }
                    VideoTimeline { id: timeline; Layout.fillWidth: true }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: page.viewMode !== 0 || controller.detailBusy
                        Text { text: "叠加强度"; visible: page.viewMode !== 0; color: "#586e62"; font.pixelSize: 11 }
                        Slider {
                            id: strength; Layout.fillWidth: true; from: 0; to: 1; value: page.overlayOpacity
                            enabled: page.heatmapReady; visible: page.viewMode !== 0; onMoved: page.overlayOpacity = value
                            background: Rectangle {
                                x: strength.leftPadding; y: strength.topPadding + strength.availableHeight / 2 - height / 2
                                implicitHeight: 4; width: strength.availableWidth; height: 4; radius: 2; color: "#e2e6da"
                                Rectangle { width: strength.visualPosition * parent.width; height: parent.height; radius: 2; color: strength.enabled ? "#668977" : "#becbbd" }
                            }
                            handle: Rectangle {
                                x: strength.leftPadding + strength.visualPosition * (strength.availableWidth - width)
                                y: strength.topPadding + strength.availableHeight / 2 - height / 2
                                implicitWidth: 18; implicitHeight: 18; radius: 9; color: "#fcfbf7"
                                border.color: strength.enabled ? "#668977" : "#becbbd"
                            }
                        }
                        Text { visible: page.viewMode !== 0; text: Math.round(page.overlayOpacity * 100) + "%"; color: "#586e62"; font.pixelSize: 11 }
                        Item { visible: page.viewMode === 0; Layout.fillWidth: true }
                        AppButton { text: "取消热力图"; implicitHeight: 32; visible: controller.detailBusy; implicitWidth: 100; onClicked: controller.cancelDetail() }
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.Wrap; color: "#456354"; font.pixelSize: 13
                        text: controller.errorText || (controller.hasResult && !faces.count ? "本次没有可分析的人脸。可进入“人工复核”框选漏脸，单独补查。"
                              : page.viewMode === 0 && page.heatmapReady && page.markerMode && controller.detailMarkers.length
                              ? "点编号框切换人脸。金色内框表示当前选择，红色外框表示该项需复核。" : controller.heatmapStatus)
                    }
                    Text { visible: page.viewMode !== 0; Layout.fillWidth: true; wrapMode: Text.Wrap; text: "热力图表示模型的关注区域，无法精确定位篡改边界。"; color: "#586e62"; font.pixelSize: 12 }
                }
            }
            Rectangle {
                Layout.preferredWidth: page.width < 1150 ? 310 : 340; Layout.fillHeight: true
                radius: 18; color: "#fcfbf7"; border.color: "#e1dfd3"
                ScrollView {
                    objectName: "resultSummaryScroll"
                    anchors.fill: parent; anchors.margins: 18; clip: true
                    rightPadding: 12
                    contentWidth: availableWidth
                    ScrollBar.vertical.policy: ScrollBar.AsNeeded
                    ScrollBar.vertical.active: true
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    ColumnLayout {
                        width: parent.width; spacing: page.compact ? 10 : 12
                        Text { text: "分析摘要"; font.family: "SimSun"; font.pixelSize: 21; font.bold: true; color: "#294f42" }
                        Text { text: controller.coverageText; Layout.fillWidth: true; wrapMode: Text.Wrap; color: "#586e62"; font.pixelSize: 13 }
                        Repeater {
                            model: controller.overviewRows
                            ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true; spacing: 5
                                Text { text: modelData.title; font.pixelSize: 13; color: "#586e62" }
                                Text {
                                    text: modelData.summary; Layout.fillWidth: true; wrapMode: Text.Wrap
                                    font.pixelSize: 17; font.bold: true
                                    color: modelData.state === "attention" ? "#9c4129" : "#244b3e"
                                }
                            }
                        }
                        RowLayout {
                            visible: controller.selectedClip.center !== undefined
                            Layout.fillWidth: true; spacing: 8
                            AppButton {
                                objectName: "playSelectedClip"
                                Layout.fillWidth: true; implicitHeight: 38
                                text: controller.selectedClip.start >= 0 ? "回放复核片段" : "回放采样点前后"
                                onClicked: {
                                    if (!controller.canReplay()) return
                                    const range = controller.selectedClip
                                    clipReview.review(controller.previewUrl, range.center, range.start, range.end)
                                }
                            }
                            AppButton {
                                objectName: "playHighlights"
                                visible: clipReview.highlights.length > 0
                                text: "速览 " + clipReview.highlights.length + " 处"
                                implicitHeight: 38; implicitWidth: 100; primary: true
                                ToolTip.visible: hovered; ToolTip.delay: 450
                                ToolTip.text: "每两秒选取分数最高的一处单帧提示，片段提示逐一保留。下方列出全部提示。"
                                onClicked: page.playHighlight(0)
                            }
                        }
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.Wrap
                            visible: clipReview.highlights.some(h => h.frameCount > 1)
                            text: "速览每两秒选一张高分提示帧，另保留全部提示片段。"
                            font.pixelSize: 12; color: "#546e60"
                        }
                        HighlightList {
                            Layout.fillWidth: true
                            highlights: timeline.highlights
                            visible: highlights.length > 0
                        }
                        Rectangle { Layout.fillWidth: true; height: 1; color: "#e2e2d6" }
                        Text {
                            visible: faces.count > 0
                            text: controller.mediaKind === "video" ? "采样帧与人脸" : "选择检测项目与人脸"
                            color: "#355349"; font.pixelSize: 15; font.bold: true
                        }
                        ListView {
                            id: faces; objectName: "faceResultList"
                            Layout.fillWidth: true; Layout.preferredHeight: Math.min(count, page.compact ? 2 : 3) * 40
                            visible: count > 0; clip: true; spacing: 4
                            model: controller.reviewItems
                            currentIndex: controller.selectedDetailIndex
                            onCurrentIndexChanged: if (currentIndex >= 0) positionViewAtIndex(currentIndex, ListView.Contain)
                            ScrollBar.vertical: ScrollBar { }
                            delegate: AppButton {
                                required property var modelData
                                required property int index
                                width: ListView.view.width - 10; implicitHeight: 36
                                text: modelData.title + (modelData.attention ? "  ·  需复核" : "")
                                primary: controller.selectedDetailIndex === index
                                onClicked: controller.selectDetail(index)
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 10; visible: !!controller.selectedDetailText
                            Image {
                                objectName: "selectedFacePreview"
                                Layout.preferredWidth: 72; Layout.preferredHeight: 72
                                source: controller.detailPreviewUrl; fillMode: Image.PreserveAspectFit
                            }
                            Text { Layout.fillWidth: true; text: controller.selectedDetailText; wrapMode: Text.Wrap; color: "#294f42"; font.pixelSize: 13; lineHeight: 1.35 }
                        }
                        Text {
                            objectName: "selectedQualityAdvice"
                            visible: controller.selectedIssues.length > 0
                            Layout.fillWidth: true; wrapMode: Text.Wrap
                            text: "画质提示  ·  " + controller.selectedIssues.join("\n")
                            color: "#855921"; font.pixelSize: 13; lineHeight: 1.35
                        }
                        AppButton {
                            id: fullReport
                            property bool expanded: false
                            Layout.fillWidth: true; implicitHeight: 36
                            visible: controller.hasResult && faces.count > 0
                            text: expanded ? "收起报告正文" : "查看报告正文"
                            onClicked: expanded = !expanded
                            Connections {
                                target: controller
                                function onMediaOpened() { fullReport.expanded = false }
                            }
                        }
                        TextArea {
                            visible: fullReport.expanded || !faces.count
                            objectName: "detectionResultText"; Layout.fillWidth: true
                            text: controller.resultText; readOnly: true; selectByMouse: true
                            wrapMode: TextEdit.Wrap; font.pixelSize: 15; color: "#355349"
                            padding: 12
                            background: Rectangle { color: "#e9ecdf"; radius: 10 }
                        }
                    }
                }
            }
        }
    }
}
