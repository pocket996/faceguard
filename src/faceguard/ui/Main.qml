import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Window {
    id: window
    objectName: "mainWindow"
    visible: true
    width: 1380; height: 860
    minimumWidth: 1080; minimumHeight: 720
    title: "谛听 · 青玉守真 — FaceGuard"
    color: "transparent"
    flags: Qt.Window | Qt.FramelessWindowHint
    property color ink: "#355349"
    property color muted: "#566e61"
    property color gold: "#b59b65"
    property bool pet: controller.petMode
    property bool reduced: controller.reducedMotion
    property string activePage: "workspace"
    property string caseOrigin: "workspace"
    property string reportOrigin: "results"
    readonly property bool working: controller.review.busy || controller.report.busy || controller.localData.busy
                                    || controller.cases.roundReport.busy
    function visitCases(noteId) {
        if (working || controller.busy || activePage === "cases") return
        caseOrigin = activePage
        showPage("cases")
        casePage.reveal(noteId)
    }
    function visitReport() {
        if (!working && controller.report.prepare()) {
            reportOrigin = activePage
            reportPage.restart(activePage === "results" ? controller.selectedDetailIndex : -1)
            showPage("report")
        }
    }
    function leaveEditor(action) {
        if (activePage === "cases") casePage.proceed(action)
        else action()
    }
    onClosing: function(event) {
        if (activePage === "cases" && casePage.dirty) {
            event.accepted = false
            casePage.proceed(() => window.close())
        }
    }
    onVisibilityChanged: {
        if (window.visibility === Window.Minimized || window.visibility === Window.Hidden) {
            if (livePreview.visible) livePreview.close()
            if (workbench.visible) workbench.pause()
        }
    }
    readonly property bool mediaImageReady: workbench.mediaImageReady
    readonly property bool videoIsPlaying: workbench.videoIsPlaying
    readonly property int videoPosition: workbench.videoPosition

    function showPage(page) {
        if ((page === "results" || page === "review" || page === "report") && (controller.busy || !controller.hasResult)) return
        if (controller.report.busy && page !== "report") return
        if (controller.review.busy && page !== "review") return
        workbench.pause()
        activePage = page
        if (page === "results" && !resultsPage.inSequence) controller.ensureDetail()
    }
    readonly property bool popupVisible: !!Overlay.overlay?.visible
    readonly property bool navigationEnabled: !pet && !working && !casePage.blindActive && !popupVisible
    function openSettings(tab) {
        leaveEditor(() => { workbench.pause(); settingsDialog.present(tab) })
    }
    function openGuide() {
        workbench.pause()
        guideDialog.open()
    }
    function searchRecords() {
        if (activePage === "cases") casePage.focusSearch()
        else {
            if (activePage !== "history") showPage("history")
            historyPage.focusSearch()
        }
    }
    Shortcut { sequence: "Ctrl+O"; enabled: !controller.busy && (window.navigationEnabled || window.pet); onActivated: window.leaveEditor(() => controller.chooseFile("image")) }
    Shortcut { sequence: "Ctrl+Shift+O"; enabled: !controller.busy && (window.navigationEnabled || window.pet); onActivated: window.leaveEditor(() => controller.chooseFile("video")) }
    Shortcut { sequence: "Ctrl+H"; enabled: window.navigationEnabled; onActivated: window.leaveEditor(() => window.showPage("history")) }
    Shortcut { sequence: "Ctrl+R"; enabled: window.navigationEnabled && controller.hasResult && !controller.busy; onActivated: window.leaveEditor(() => window.showPage("results")) }
    Shortcut { sequence: "Ctrl+K"; enabled: window.navigationEnabled && !controller.busy; onActivated: window.visitCases("") }
    Shortcut { sequence: "Ctrl+F"; enabled: window.navigationEnabled; onActivated: window.searchRecords() }
    Shortcut { sequence: "Ctrl+,"; enabled: window.navigationEnabled; onActivated: window.openSettings(0) }
    Shortcut { sequence: "F1"; enabled: window.navigationEnabled; onActivated: window.openGuide() }
    Shortcut {
        sequence: "Ctrl+B"
        enabled: window.navigationEnabled && window.activePage === "workspace" && (!controller.busy || controller.taskQueue.running)
        onActivated: { workbench.pause(); queueDialog.open() }
    }
    Connections {
        target: controller.localData
        function onWorkspaceReset() {
            window.showPage("workspace")
            window.caseOrigin = "workspace"
            window.reportOrigin = "results"
            historyPage.resetFilters()
            casePage.resetFilters()
            reportPage.restart()
            resultsPage.fitImage()
            resultsPage.viewMode = 0
            resultsPage.markerMode = 1
        }
    }
    Connections {
        target: controller
        function onTrayRequested(action) {
            if (regressionDialog.visible && action !== "quit") {
                window.showNormal()
                window.raise()
                window.requestActivate()
                return
            }
            if (window.activePage === "cases") {
                window.showNormal()
                window.raise()
                window.requestActivate()
                if (casePage.blindActive || window.popupVisible) return
            }
            window.leaveEditor(function() {
                if (action === "workspace") controller.showWorkbench()
                else if (action === "pet") controller.togglePet()
                else if (action === "quit") Qt.quit()
                else controller.chooseFile(action)
            })
        }
        function onReviewChanged() {
            if (!controller.hasResult && ["review","report","results"].indexOf(window.activePage) >= 0)
                window.showPage("workspace")
        }
        function onMediaOpened() {
            if (livePreview.visible) livePreview.close()
            resultsPage.zoom = 1
            resultsPage.markerMode = 1
            window.showPage("workspace")
        }
    }

    Rectangle {
        id: surface
        anchors.fill: parent
        visible: !window.pet
        color: "#f3f1e8"; radius: 23
        border.color: "#e1dfd3"; border.width: 1
    }

    Loader {
        id: courtyardLoader
        objectName: "courtyardLoader"
        x: 1; y: 1; width: parent.width - 2; height: parent.height - 2
        active: !window.pet && window.activePage === "workspace"
        source: "InkCourtyard.qml"
        onLoaded: {
            item.reducedMotion = Qt.binding(function() { return controller.reducedMotion })
            item.gaze = Qt.binding(function() { return creature.gaze })
        }
    }

    Rectangle {
        id: header
        visible: !window.pet
        x: 1; y: 1; width: parent.width - 2; height: 78
        radius: 23; color: window.activePage === "workspace" ? "#d9fcfbf7" : "#fcfbf7"
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 24; color: parent.color }
        MouseArea { anchors.fill: parent; onPressed: window.startSystemMove(); onDoubleClicked: window.visibility === Window.Maximized ? window.showNormal() : window.showMaximized() }
        Row {
            x: 30; anchors.verticalCenter: parent.verticalCenter; spacing: 12
            Image { objectName: "brandMark"; source: "brand.svg"; width: 42; height: 42; anchors.verticalCenter: parent.verticalCenter }
            Text { text: "谛听"; font.family: "SimSun"; font.pixelSize: 27; font.bold: true; color: window.ink; anchors.verticalCenter: parent.verticalCenter }
            Rectangle { width: 1; height: 24; color: "#d8c9a8"; anchors.verticalCenter: parent.verticalCenter }
            Column { spacing: 3; anchors.verticalCenter: parent.verticalCenter
                Text { text: "青玉守真"; font.family: "SimSun"; font.pixelSize: 17; font.letterSpacing: 3; color: window.ink }
                Text { text: "FACEGUARD · 慧眼辨伪"; font.pixelSize: 9; font.letterSpacing: 1; color: window.muted }
            }
        }
        Row { anchors.right: parent.right; anchors.rightMargin: 20; anchors.verticalCenter: parent.verticalCenter; spacing: 6
            Rectangle { width: 7; height: 7; radius: 4; color: controller.localData.temporary ? "#ad6826" : "#53816c"; anchors.verticalCenter: parent.verticalCenter }
            Text {
                objectName: "storageIndicator"; text: controller.localData.temporary ? "临时模式" : "仅在本机处理"
                font.pixelSize: 12; color: controller.localData.temporary ? "#86521c" : window.muted
                font.bold: controller.localData.temporary; anchors.verticalCenter: parent.verticalCenter; rightPadding: 16
            }
            AppButton { objectName: "guideEntry"; text: "使用说明"; quiet: true; implicitWidth: 80; onClicked: window.openGuide() }
            AppButton { objectName: "casesEntry"; text: "案例库"; enabled: !controller.busy && !window.working; primary: window.activePage === "cases"; quiet: !primary; implicitWidth: 68; onClicked: window.visitCases("") }
            AppButton { objectName: "historyEntry"; text: "历史"; enabled: !window.working; primary: window.activePage === "history"; quiet: !primary; implicitWidth: 58; onClicked: window.leaveEditor(() => window.showPage("history")) }
            AppButton { objectName: "settingsEntry"; text: "设置"; enabled: !window.working; quiet: true; implicitWidth: 58; onClicked: window.openSettings(0) }
            AppButton { text: "收为桌宠 ↘"; quiet: true; implicitWidth: 110; enabled: !controller.petTransitioning && !window.working; onClicked: window.leaveEditor(() => controller.togglePet()) }
            AppButton { text: "—"; quiet: true; implicitWidth: 36; onClicked: window.showMinimized(); Accessible.name: "最小化" }
            AppButton { text: "×"; quiet: true; implicitWidth: 36; onClicked: window.leaveEditor(() => Qt.quit()); Accessible.name: "退出应用" }
        }
    }

    Workbench {
        id: workbench
        visible: !window.pet && window.activePage === "workspace"
        anchors.fill: parent
        onPreviewRequested: previewDialog.open()
        onLiveRequested: livePreview.open()
        onQueueRequested: queueDialog.open()
        onQualityRequested: qualityDialog.open()
        onPrivacyRequested: window.openSettings(1)
        onResultsRequested: function(detail) {
            if (detail >= 0) controller.selectDetail(detail)
            window.showPage("results")
        }
    }

    TaskQueueDialog {
        id: queueDialog
        onRegressionRequested: {
            close()
            regressionDialog.open()
        }
    }
    RegressionDialog {
        id: regressionDialog
        onAccepted: queueDialog.open()
    }
    QualityDialog { id: qualityDialog }
    Connections {
        target: controller.taskQueue
        function onOpenRequested() {
            if (livePreview.visible) livePreview.close()
            window.showPage("workspace")
            if (!queueDialog.visible) queueDialog.open()
        }
    }
    LivePreview { id: livePreview }
    Connections {
        target: controller.review
        function onOpenRequested() {
            if (window.activePage === "results") resultsPage.rememberSequence()
            window.showPage("review")
        }
    }

    HistoryPage {
        id: historyPage
        visible: !window.pet && window.activePage === "history"
        x: 32; y: 108; width: window.width - 64; height: window.height - 145
        onBackRequested: window.showPage("workspace")
        onFileOpened: window.showPage("workspace")
        onReviewOpened: window.showPage("review")
        onCasesRequested: function(batches) {
            if (window.working || controller.busy) return
            window.caseOrigin = "history"
            window.showPage("cases")
            casePage.revealBatches(batches)
        }
    }
    ResultPage {
        id: resultsPage
        onIntervalRequested: (frame, detail, first, last) => {
            if (controller.review.selectReviewFrame(frame, detail))
                reviewDesk.suggestInterval(first, last)
        }
        onReportRequested: window.visitReport()
        visible: !window.pet && window.activePage === "results"
        x: 32; y: 108; width: window.width - 64; height: window.height - 145
        onBackRequested: window.showPage("workspace")
    }
    ReviewDesk {
        id: reviewDesk
        returnToSequence: !!resultsPage.pendingSequence
        onReportRequested: window.visitReport()
        onCaseRequested: function(noteId) { window.visitCases(noteId) }
        visible: !window.pet && window.activePage === "review"
        x: 32; y: 102; width: window.width - 64; height: window.height - 132
        onWorkspaceRequested: window.showPage("workspace")
        onBackRequested: function(index) {
            if (!returnToSequence && index >= 0 && index !== controller.selectedDetailIndex) controller.selectDetail(index)
            window.showPage("results")
        }
    }

    CasePage {
        id: casePage
        visible: !window.pet && window.activePage === "cases"
        x: 32; y: 102; width: window.width - 64; height: window.height - 132
        onBackRequested: {
            if (window.caseOrigin === "report" && controller.hasResult && controller.report.prepare())
                reportPage.refresh()
            window.showPage(controller.hasResult || window.caseOrigin === "history" ? window.caseOrigin : "workspace")
        }
        onOpenRequested: function(recordId,batchId,noteId) {
            if (!controller.reopenBatch(recordId,batchId,noteId)) {
                window.showPage("cases")
                casePage.noticeError = true
                casePage.notice = controller.errorText || "原文件不可用，请确认原件的位置和版本。"
            }
        }
    }
    ReportPage {
        id: reportPage
        visible: !window.pet && window.activePage === "report"
        x: 32; y: 100; width: window.width - 64; height: window.height - 126
        onBackRequested: window.showPage(window.reportOrigin)
        onCaseRequested: function(noteId) { window.visitCases(noteId) }
    }

    // The same skinned character and motion state are retained across workspace/pet modes.
    Item {
        id: characterStage
        objectName: "characterStage"
        visible: window.pet || window.activePage === "workspace"
        x: window.pet ? 0 : workbench.centerX
        y: window.pet ? 38 : workbench.panelTop - 4
        width: window.pet ? window.width : workbench.centerWidth
        height: window.pet ? window.height - 90 : workbench.stageBottom - y
        DitingAvatar {
            id: creature
            objectName: "ditingCharacter"
            anchors.fill: parent
            waterSurface: !window.pet
            reducedMotion: controller.reducedMotion
            listening: controller.busy && !controller.paused && !window.reduced ? 1 : 0
            motion: controller.busy && !controller.paused ? "listening" : controller.fileName ? "ready" : "idle"
        }
        MouseArea {
            id: characterMouse
            anchors.fill: parent; acceptedButtons: Qt.LeftButton | Qt.RightButton
            hoverEnabled: true
            property real pressX: 0
            property real pressY: 0
            property bool dragged: false
            cursorShape: window.pet ? Qt.SizeAllCursor : Qt.PointingHandCursor
            onPressed: function(mouse) {
                pressX = mouse.x; pressY = mouse.y; dragged = false
                if (mouse.button === Qt.RightButton) petMenu.popup()
            }
            onPositionChanged: function(mouse) {
                creature.gaze = controller.busy ? 0 : Math.max(-1, Math.min(1, (mouse.x / width - 0.5) * 2))
                if (window.pet && (pressedButtons & Qt.LeftButton) && !dragged && Math.abs(mouse.x - pressX) + Math.abs(mouse.y - pressY) > 10) {
                    dragged = true; window.startSystemMove()
                }
            }
            onExited: creature.gaze = 0
            onClicked: function(mouse) { if (mouse.button === Qt.LeftButton && !dragged && !controller.busy) creature.respond() }
            onDoubleClicked: if (!controller.petTransitioning) controller.togglePet()
            ToolTip.visible: containsMouse && !pressed && !controller.busy
            ToolTip.delay: 1100
            ToolTip.text: window.pet ? "拖动可停靠，双击展开；右键查看更多" : "点击回应，双击收为桌宠"
        }
        DropArea { anchors.fill: parent; onDropped: function(drop) { workbench.acceptMedia(drop) } }
    }

    Menu {
        id: petMenu
        objectName: "petMenu"
        popupType: Popup.Window
        width: 220
        padding: 8
        background: Rectangle { color: "#fcfbf7"; radius: 16; border.color: "#cbd7ca" }
        MenuItem { text: "选择照片"; enabled: !controller.busy; onTriggered: controller.chooseFile("image") }
        MenuItem { text: "选择视频"; enabled: !controller.busy; onTriggered: controller.chooseFile("video") }
        MenuItem { text: "展开工作台"; enabled: !controller.petTransitioning; onTriggered: controller.showWorkbench() }
        MenuSeparator { }
        MenuItem { text: "减少动态效果"; checkable: true; checked: controller.reducedMotion; onTriggered: controller.toggleReducedMotion() }
        MenuItem { text: "始终置顶"; checkable: true; checked: controller.topmost; onTriggered: controller.toggleTopmost() }
        MenuItem { text: "暂时隐藏（从托盘恢复）"; onTriggered: controller.hideWindow() }
        MenuItem { text: "退出"; onTriggered: Qt.quit() }
    }
    AppDialog {
        id: guideDialog; objectName: "guideDialog"
        width: 660; title: "使用说明"
        height: Math.min(parent ? parent.height - 60 : 660, 704)
        confirmText: "知道了"; footerNote: "F1 查看说明   ·   Esc 关闭"
        onAboutToShow: guideScroll.contentItem.contentY = 0
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Layout.fillWidth: true; spacing: 10
                AppButton {
                    objectName: "guideShowSteps"
                    visible: workbench.visible && workbench.empty
                    text: "查看工作台引导"; implicitHeight: 36; Layout.fillWidth: true
                    onClicked: { workbench.showSteps(); guideDialog.close() }
                }
                AppButton {
                    objectName: "guideShortcuts"; text: "查看全部快捷操作  ↗"
                    implicitHeight: 36; Layout.fillWidth: true
                    onClicked: { guideDialog.close(); window.openSettings(3) }
                }
            }
            ScrollView {
                id: guideScroll; objectName: "guideScroll"
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth; clip: true
                ScrollBar.vertical.policy: ScrollBar.AsNeeded
                ColumnLayout {
                    width: guideScroll.availableWidth - 8; spacing: 12
                    GridLayout {
                        Layout.fillWidth: true; columns: 2; columnSpacing: 10; rowSpacing: 10; uniformCellWidths: true
                        InfoCard { Layout.fillWidth: true; Layout.fillHeight: true; marker: "01"; title: "导入与预检"; body: "照片自动标出人脸，视频抽查画质。按 Ctrl+B 打开队列，可筛选检测或做双模型回归评测。实时取景不录制。" }
                        InfoCard { Layout.fillWidth: true; Layout.fillHeight: true; marker: "02"; title: "检测与查看结果"; body: "照片检查生成与篡改，视频抽帧检查篡改。检测时可暂停或取消。完成后点工作台右下角查看详情。" }
                        InfoCard { Layout.fillWidth: true; Layout.fillHeight: true; marker: "03"; title: "核对证据与报告"; body: "在报告中点“看依据”，核对原画面和判分。人工复核可对照原片、补标或补采。报告支持 PDF 和 TXT。" }
                        InfoCard { Layout.fillWidth: true; Layout.fillHeight: true; marker: "04"; title: "管理本机记录"; body: "Ctrl+H 打开历史，Ctrl+K 查看案例，Ctrl+F 搜索。导入前可在设置的“隐私与文件”中切换至临时模式。" }
                    }
                    Text { Layout.fillWidth: true; text: "未检出不代表真实，模型分不是真假概率。热力图显示模型关注区域，不能精确划定篡改边界。"; wrapMode: Text.Wrap; font.pixelSize: 13; lineHeight: 1.5; color: "#806132" }
                }
            }
        }
    }
    PreferencesDialog {
        id: settingsDialog
        onVolumeRequested: volumeDialog.open()
        onDetailsRequested: detailsDialog.open()
    }
    AppDialog {
        id: volumeDialog
        objectName: "volumePreviewDialog"
        parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(720, window.width - 80); height: Math.min(720, window.height - 50)
        title: "谛听 · 立体预览"; eyebrow: "角色空间 / DITING"; confirmText: "收起预览"
        ColumnLayout {
            anchors.fill: parent; spacing: 8
            Item {
                Layout.fillWidth: true; Layout.fillHeight: true
                Loader {
                    id: volumeLoader; objectName: "volumePreviewLoader"
                    anchors.fill: parent; active: volumeDialog.visible
                    asynchronous: true; source: "DitingVolume.qml"
                    onLoaded: item.reducedMotion = Qt.binding(function() { return controller.reducedMotion })
                }
                BusyIndicator { anchors.centerIn: parent; running: volumeLoader.status === Loader.Loading }
                Text {
                    anchors.centerIn: parent; color: window.muted
                    visible: volumeLoader.status === Loader.Error || (volumeLoader.item && volumeLoader.item.loadFailed)
                    text: "暂时无法加载立体角色。"; font.pixelSize: 14
                }
            }
            RowLayout {
                Layout.alignment: Qt.AlignHCenter; spacing: 10
                enabled: !controller.reducedMotion && volumeLoader.item && volumeLoader.item.assetReady
                AppButton { text: "待机呼吸"; quiet: true; onClicked: volumeLoader.item.playMotion("Idle") }
                AppButton { text: "点头回应"; quiet: true; onClicked: volumeLoader.item.playMotion("Respond") }
                AppButton { text: "侧耳倾听"; quiet: true; onClicked: volumeLoader.item.playMotion("Listen") }
                AppButton { text: volumeLoader.item && volumeLoader.item.userPaused ? "继续" : "暂停"; quiet: true; onClicked: volumeLoader.item.togglePause() }
            }
            RowLayout {
                Layout.alignment: Qt.AlignHCenter; spacing: 12
                AppButton { text: "向左转"; quiet: true; onClicked: if (volumeLoader.item) volumeLoader.item.turn(-25) }
                AppButton { text: "恢复朝向"; quiet: true; onClicked: if (volumeLoader.item) volumeLoader.item.resetOrientation() }
                AppButton { text: "向右转"; quiet: true; onClicked: if (volumeLoader.item) volumeLoader.item.turn(25) }
            }
            Text { Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; text: controller.reducedMotion ? "已开启减少动态效果，角色保持静止 · 可拖动或滚轮旋转" : "拖动或滚轮旋转 · 眨眼、大幅点头、转头倾听"; color: window.muted; font.pixelSize: 12 }
        }
    }
    AppDialog {
        id: detailsDialog; objectName: "technicalDetailsDialog"
        width: 660; title: "技术与能力说明"
        eyebrow: "技术详情 / ABOUT"; confirmText: "了解了"
        contentItem: ScrollView {
            implicitHeight: technicalContent.implicitHeight
            contentWidth: availableWidth; clip: true
            ScrollBar.vertical.active: true
            ColumnLayout {
                id: technicalContent; width: parent.width; spacing: 12
                InfoCard { Layout.fillWidth: true; marker: "◎"; title: "模型与媒体"; body: "OpenCV YuNet 在本机定位人脸和五点。画质建议不参与打分。\n当前生成模型：" + controller.generationModelLabel + "\n篡改模型：FF++ 基线。视频使用整段 16 帧基线和局部复核，短事件仍可能漏检。普通照片篡改结果仅作复核线索。" }
                InfoCard { Layout.fillWidth: true; marker: "◇"; title: "能力与边界"; body: "工作台、桌宠与立体预览均为 23 骨骼坐姿角色，支持眨眼、回应和检测倾听。热力图展示所选人脸的模型关注区域。张嘴表演与四足行走尚待完善。分数是模型倾向，不是真假概率。" }
                Text { Layout.fillWidth: true; text: "PySide6 / Qt Quick · 本机 SQLite 历史 · PDF / TXT 报告\n独立推理模块与本地资源，不依赖参考项目运行。"; wrapMode: Text.Wrap; color: "#6c806e"; font.pixelSize: 12; lineHeight: 1.5 }
            }
        }
    }
    AppDialog {
        id: previewDialog
        objectName: "mediaPreviewDialog"
        parent: Overlay.overlay; anchors.centerIn: parent
        width: window.width - 100; height: window.height - 90; modal: true
        title: controller.fileName; eyebrow: "媒体预览 / PREVIEW"; confirmText: "关闭预览"
        footerNote: "编号仅在当前照片内有效。五点标记双眼、鼻尖和嘴角。"
        Item {
            anchors.fill: parent
            Image { id: previewImage; anchors.fill: parent; source: previewDialog.visible ? controller.previewUrl : ""; autoTransform: true; fillMode: Image.PreserveAspectFit; sourceSize.width: 2400; cache: false }
            FaceOverlay { image: previewImage; markers: controller.photoMarkers; showPoints: true }
        }
    }
    MouseArea { visible: !window.pet; width: 18; height: 18; anchors.right: parent.right; anchors.bottom: parent.bottom; cursorShape: Qt.SizeFDiagCursor; onPressed: window.startSystemResize(Qt.RightEdge | Qt.BottomEdge) }
}
