import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtMultimedia

Item {
    id: bench
    objectName: "workbench"
    readonly property bool compact: height < 790
    readonly property bool loaded: !!controller.fileName
    readonly property bool video: loaded && controller.mediaKind === "video"
    readonly property bool complete: controller.hasResult && !controller.busy
    readonly property bool empty: !loaded && !controller.busy && !jobs.count
    readonly property bool showingSteps: empty && offerSteps && !controller.onboardingDismissed
    property bool offerSteps: false
    readonly property var jobs: controller.taskQueue
    readonly property var probe: controller.preflight
    readonly property bool mediaImageReady: photo.status === Image.Ready
    readonly property bool videoIsPlaying: player.playbackState === MediaPlayer.PlayingState
    readonly property int videoPosition: player.position
    readonly property color ink: "#244b3e"
    readonly property color muted: "#586e62"
    readonly property int gutter: Math.round(Math.min(60, width * .028))
    readonly property int sideWidth: Math.round(Math.max(286, Math.min(width * .245, 365)))
    readonly property int sideHeight: Math.min(height - (compact ? 206 : 266), 612)
    readonly property int panelTop: Math.round((height - sideHeight) / 2 + 9)
    readonly property int centerX: mediaCard.x + mediaCard.width + 10
    readonly property int centerWidth: width - 2 * centerX
    readonly property int stageBottom: actionDock.y - 8
    signal previewRequested()
    signal liveRequested()
    signal queueRequested()
    signal qualityRequested()
    signal privacyRequested()
    signal resultsRequested(int detail)
    // Only a fresh workspace starts with instructions. Clearing a file or
    // changing the history store must not interrupt the user's next import.
    Component.onCompleted: offerSteps = empty && !controller.historyCount
    onLoadedChanged: if (loaded) offerSteps = false
    function showSteps() {
        if (!empty) return
        offerSteps = true
        controller.setOnboardingDismissed(false)
    }
    function pause() { player.pause() }
    function acceptMedia(drop) {
        if (!drop.hasUrls) return
        drop.acceptProposedAction()
        controller.dropFiles(drop.urls, false)
    }

    DropArea { anchors.fill: parent; onDropped: function(drop) { bench.acceptMedia(drop) } }

    component PaperPanel: Rectangle {
        width: bench.sideWidth; height: bench.sideHeight; y: bench.panelTop
        radius: 18; color: "#fafdfcf7"; border.color: "#e8e5d8"
        Rectangle { z: -1; x: -2; y: 5; width: parent.width + 4; height: parent.height + 2; radius: 20; color: "#100f342b" }
    }
    component Heading: Text {
        font.family: "SimSun"; font.bold: true; font.pixelSize: 22; color: bench.ink
        font.letterSpacing: 1
    }

    PaperPanel {
        id: mediaCard
        objectName: "workbenchMedia"
        x: bench.gutter
        border.color: dropArea.containsDrag ? "#477765" : "#e8e5d8"
        border.width: dropArea.containsDrag ? 2 : 1
        ColumnLayout {
            anchors.fill: parent; anchors.margins: bench.compact ? 18 : 22
            spacing: bench.compact ? 10 : 14
            RowLayout {
                Layout.fillWidth: true; Layout.preferredHeight: 32
                Heading { text: bench.video ? "视频预览" : bench.loaded ? "照片预览" : "导入文件" }
                Item { Layout.fillWidth: true }
                AppButton {
                    objectName: "liveEntry"; text: "实时取景"
                    implicitWidth: 78; implicitHeight: 32; enabled: !controller.busy
                    onClicked: { player.pause(); bench.liveRequested() }
                }
                AppButton {
                    objectName: "clearMedia"; text: "清除"; visible: bench.loaded; quiet: true; implicitWidth: 46; implicitHeight: 32
                    enabled: !controller.busy; onClicked: controller.clearFile()
                }
            }
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 140
                radius: 12; clip: true
                color: bench.loaded ? "#e6eae1" : (dropArea.containsDrag || openArea.containsMouse ? "#ebf2e9" : "#f1f3ec")
                border.color: bench.loaded ? "#dce3d8" : "#d6e0d4"
                Behavior on color { enabled: !controller.reducedMotion; ColorAnimation { duration: 140 } }
                MouseArea {
                    id: openArea
                    objectName: "workbenchDropTarget"
                    anchors.fill: parent; enabled: !bench.video
                    hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: bench.loaded ? bench.previewRequested() : controller.chooseFile("media")
                }
                Column {
                    objectName: "workbenchEmpty"
                    anchors.centerIn: parent; spacing: bench.compact ? 10 : 14; visible: !bench.loaded
                    Image {
                        anchors.horizontalCenter: parent.horizontalCenter
                        source: "face-scan.svg"; width: bench.compact ? 76 : 94; height: width
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: dropArea.containsDrag ? "松开以导入" : "拖入照片或视频"
                        font.pixelSize: 17; font.bold: true; color: bench.ink
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: "点击选择文件，多选可批量检测"; font.pixelSize: 13; color: bench.muted
                    }
                }
                Image {
                    id: photo; objectName: "mediaImage"; anchors.fill: parent; anchors.margins: 5
                    source: !bench.video ? controller.previewUrl : ""; visible: !bench.video && bench.loaded
                    fillMode: Image.PreserveAspectFit; autoTransform: true; sourceSize.width: 1200; asynchronous: true
                    cache: false
                    onStatusChanged: if (status === Image.Error) controller.showError("照片预览失败，请尝试其他文件。")
                }
                FaceOverlay {
                    image: photo; markers: controller.photoMarkers; compact: true
                    selectable: bench.complete; onPicked: function(detail) { bench.resultsRequested(detail) }
                }
                MediaPlayer {
                    id: player; objectName: "mediaPlayer"
                    source: bench.video ? controller.previewUrl : ""
                    videoOutput: videoOutput; audioOutput: AudioOutput { muted: true }
                    onErrorOccurred: function(error, errorString) {
                        if (bench.video && player.source == controller.previewUrl)
                            controller.showError("视频预览失败：" + errorString)
                    }
                }
                VideoOutput {
                    id: videoOutput; anchors.fill: parent; anchors.margins: 4; visible: bench.video
                    fillMode: VideoOutput.PreserveAspectFit
                }
                AppButton {
                    anchors.centerIn: parent; visible: bench.video
                    text: bench.videoIsPlaying ? "暂停预览" : "播放预览"
                    onClicked: bench.videoIsPlaying ? player.pause() : player.play()
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 6
                ColumnLayout {
                    spacing: 4; Layout.fillWidth: true
                    Text {
                        text: bench.loaded ? controller.fileName : "JPG · PNG · WEBP · MP4 等"
                        textFormat: Text.PlainText; color: bench.loaded ? bench.ink : bench.muted
                        font.pixelSize: 13; font.bold: bench.loaded; elide: Text.ElideMiddle; Layout.fillWidth: true
                    }
                    Text { visible: bench.loaded; text: controller.metadata; color: bench.muted; font.pixelSize: 11; Layout.fillWidth: true; wrapMode: Text.Wrap }
                }
                AppButton { text: "放大"; visible: bench.loaded && !bench.video; implicitWidth: 48; implicitHeight: 34; onClicked: bench.previewRequested() }
            }
            Rectangle {
                objectName: "qualityEntry"
                visible: bench.loaded
                readonly property bool warn: ["warn","error"].includes(bench.probe.level)
                Layout.fillWidth: true; implicitHeight: bench.compact ? 46 : 52
                radius: 9; color: warn ? "#f5eddb" : "#edf2e9"
                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 12; anchors.rightMargin: 5; spacing: 4
                    Text {
                        Layout.fillWidth: true; maximumLineCount: 2; elide: Text.ElideRight; wrapMode: Text.Wrap
                        text: bench.probe.summary || "正在检查画面…"; color: parent.parent.warn ? "#7b4d17" : bench.ink
                        font.pixelSize: 12
                    }
                    AppButton {
                        objectName: "qualityDetails"; text: "预检  ›"; implicitWidth: 59; implicitHeight: 36
                        quiet: true; enabled: bench.probe.details.length>0
                        onClicked: bench.qualityRequested()
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 10
                AppButton {
                    objectName: "choosePhoto"; text: "选择照片"; enabled: !controller.busy
                    Layout.fillWidth: true; primary: !bench.loaded; onClicked: controller.chooseFile("image")
                }
                AppButton {
                    objectName: "chooseVideo"; text: "选择视频"; enabled: !controller.busy
                    Layout.fillWidth: true; onClicked: controller.chooseFile("video")
                }
            }
            AppButton {
                objectName: "queueEntry"
                text: !bench.jobs.count ? "批量导入与任务队列" :
                      bench.jobs.running ? "队列进度   " + (bench.jobs.count - bench.jobs.pending) + " / " + bench.jobs.count :
                      "任务队列   " + bench.jobs.count + " 项" +
                      (bench.jobs.pending ? "   ·   待检 " + bench.jobs.pending : bench.jobs.retryable ? "   ·   待处理 " + bench.jobs.retryable : "")
                Layout.fillWidth: true; implicitHeight: bench.compact ? 36 : 39
                quiet: !bench.jobs.count; enabled: !controller.busy || bench.jobs.running
                onClicked: { player.pause(); bench.queueRequested() }
            }
        }
        DropArea { id: dropArea; anchors.fill: parent; onDropped: function(drop) { bench.acceptMedia(drop) } }
    }

    PaperPanel {
        id: resultsCard
        objectName: "workbenchSummary"
        x: bench.width - width - bench.gutter
        ColumnLayout {
            anchors.fill: parent; anchors.margins: bench.compact ? 18 : 22; spacing: bench.compact ? 11 : 16
            RowLayout {
                Layout.fillWidth: true; Layout.preferredHeight: 32
                Heading { text: bench.showingSteps ? "三步上手" : "结果概览" }
                Item { Layout.fillWidth: true }
                AppButton {
                    objectName: "onboardingToggle"
                    visible: bench.empty; quiet: true; implicitHeight: 32; implicitWidth: 84
                    text: bench.showingSteps ? "收起引导" : "三步上手"
                    onClicked: {
                        if (bench.showingSteps) controller.setOnboardingDismissed(true)
                        else bench.showSteps()
                    }
                }
                Text {
                    visible: !bench.empty
                    text: controller.paused ? "已暂停" : controller.busy ? "检测中" : controller.partialResult ? "部分完成" : bench.complete ? "已完成" : "待检测"
                    color: bench.muted; font.pixelSize: 12
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: "#dddccf" }
            FirstSteps {
                visible: bench.showingSteps
                Layout.fillWidth: true; Layout.fillHeight: true
            }
            ResultSummaryCard {
                visible: !bench.showingSteps
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: implicitHeight
                title: bench.video ? "视频采样" : "人脸定位"
                tone: bench.complete ? (controller.hasFaces ? "located" : "unavailable")
                      : controller.photoMarkers.length ? "located" : "idle"
                summary: bench.complete ? controller.coverageText : bench.video ? "按时间抽帧，在需要复核的局部加密采样。" :
                         controller.locationText || "自动标出人脸，放大可看五个关键点。"
            }
            Repeater {
                model: controller.overviewRows
                ResultSummaryCard {
                    required property var modelData
                    visible: !bench.showingSteps
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: implicitHeight
                    title: modelData.title; summary: modelData.summary; tone: modelData.state
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: "#dddccf" }
            RowLayout {
                Layout.fillWidth: true; visible: bench.showingSteps; spacing: 6
                Text {
                    objectName: "onboardingStorage"
                    Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12; lineHeight: 1.22
                    color: bench.muted
                    text: controller.localData.temporary ? "临时模式已开启。\n退出后清空临时记录。" :
                          "默认保留本机历史。\n导入前可选临时模式。"
                }
                AppButton {
                    objectName: "onboardingPrivacy"; text: "隐私设置"; implicitHeight: 34; implicitWidth: 78
                    onClicked: bench.privacyRequested()
                }
            }
            Text {
                objectName: "photoQualityHint"
                visible: !bench.showingSteps
                Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 13; lineHeight: 1.32
                color: controller.photoQualityHint ? "#855921" : bench.muted
                text: controller.photoQualityHint || (bench.complete
                    ? (!controller.hasFaces ? "画面中有人脸？点“查看检测记录”，进入“人工复核”补标。"
                       : bench.video ? "可按采样时间回看人脸。未采样的画面仍可能有遗漏。"
                       : controller.photoMarkers.length ? "点击照片中的编号框，查看对应人脸的检测结果与热力图。" : "在详情页选择人脸，查看检测结果与热力图。")
                    : bench.video ? "视频仅检查面部篡改，采样结果不会覆盖所有画面。"
                    : controller.locationText === "未找到人脸" ? "请检查人脸是否太小或被遮挡。也可以继续检测。"
                    : bench.loaded ? "照片按人脸分别分析，两项结果独立显示。"
                    : bench.jobs.count ? "打开左侧任务队列，查看进度或继续处理。" : "照片检查生成与篡改，视频只检查面部篡改。")
            }
            AppButton {
                objectName: "resultsEntry"; text: bench.complete && !controller.hasFaces ? "查看检测记录  ↗" : "查看结果与热力图  ↗"
                primary: true; Layout.fillWidth: true; enabled: bench.complete
                onClicked: bench.resultsRequested(-1)
            }
        }
    }

    Rectangle {
        id: actionDock
        objectName: "workbenchActions"
        anchors.horizontalCenter: parent.horizontalCenter
        y: bench.panelTop + bench.sideHeight - height
        width: Math.min(bench.centerWidth - 24, 402); height: bench.compact ? 112 : 126
        radius: 18; color: "#eefbfaf4"; border.color: "#d9dfd3"
        Column {
            anchors.centerIn: parent; width: parent.width - 22; spacing: bench.compact ? 10 : 15
            Text {
                objectName: "detectionStatus"
                width: parent.width; horizontalAlignment: Text.AlignHCenter
                text: controller.paused ? "已暂停，进度保留" : controller.pauseRequested ? "正在暂停…" :
                      !controller.engineReady ? controller.engineStatus : controller.progressText ||
                      (bench.loaded ? (bench.video ? "视频已就绪" : "照片已就绪") :
                       bench.jobs.count ? "请打开任务队列" : "人脸检测与辨伪")
                font.family: "SimSun"; font.bold: true; font.pixelSize: text.length > 14 ? 15 : 21
                wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight; color: bench.ink
            }
            Row {
                anchors.horizontalCenter: parent.horizontalCenter; spacing: 10
                AppButton {
                    objectName: "pauseDetection"; visible: controller.busy
                    text: controller.pauseRequested ? "继续检测" : "暂停"
                    enabled: controller.canPause; implicitWidth: 108; implicitHeight: 44; primary: true
                    onClicked: controller.togglePause()
                }
                AppButton {
                    objectName: "startDetection"
                    text: controller.busy ? (controller.cancelling ? "正在取消" : bench.jobs.running ? "停止队列" : "取消检测") :
                          !controller.engineReady ? "重试检测" : bench.complete ? "重新检测" : "开始检测"
                    primary: !controller.busy && !bench.complete
                    enabled: controller.busy ? !controller.cancelling : bench.loaded
                    implicitWidth: controller.busy ? 112 : 180; implicitHeight: 44; font.pixelSize: 15; font.bold: true
                    onClicked: {
                        player.pause()
                        if (bench.jobs.running) bench.jobs.stop()
                        else if (controller.busy) controller.cancelDetection()
                        else controller.startDetection()
                    }
                }
            }
        }
    }
    Text {
        objectName: "workbenchFootnote"
        x: bench.gutter; y: bench.panelTop + bench.sideHeight + (bench.compact ? 16 : 25); width: parent.width - x * 2
        text: controller.errorText || "检测结果仅供复核，未检出不能证明文件真实。"
        textFormat: Text.PlainText; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
        maximumLineCount: 2; elide: Text.ElideRight
        color: controller.errorText ? "#893918" : "#3d594d"; font.pixelSize: 13
    }
}
