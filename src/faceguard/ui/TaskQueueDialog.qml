import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppDialog {
    id: dialog
    objectName: "taskQueueDialog"
    signal regressionRequested()
    readonly property var jobs: controller.taskQueue
    readonly property var view: jobs.view
    property string category: ""
    readonly property bool filtered: !!(query.text.trim() || media.key || category)
    readonly property color ink: "#274f42"
    readonly property color muted: "#586f62"
    readonly property color ochre: "#855520"
    readonly property string pauseLabel: controller.paused ? "已暂停" : controller.pauseRequested ? "正在暂停" : ""
    width: Math.min(928, parent ? parent.width - 64 : 928)
    height: Math.min(692, parent ? parent.height - 60 : 692)
    title: "检测队列"
    eyebrow: "谛听  /  批量检测"
    standardButtons: Dialog.NoButton
    onOpened: revealCurrent()
    onClosed: resetFilters()
    function applyFilters() {
        jobs.setFilters(query.text, media.key, category)
        list.positionViewAtBeginning()
    }
    function resetFilters() {
        query.text = ""
        media.currentIndex = 0
        category = ""
        applyFilters()
    }
    function selectCategory(key) {
        category = key
        applyFilters()
    }
    function revealCurrent() {
        if (!jobs.current) return
        const rows = view.rows
        for (let i=0; i<rows.length; ++i)
            if (rows[i].id === jobs.current) {
                list.positionViewAtIndex(i,ListView.Contain)
                break
            }
    }
    function begin() {
        jobs.startFiltered()
        if (jobs.running) dialog.close()
    }
    Connections {
        target: dialog.jobs
        function onChanged() {
            if (!dialog.visible) return
            if (!dialog.jobs.count) dialog.resetFilters()
            else if (dialog.jobs.running && !dialog.filtered) Qt.callLater(dialog.revealCurrent)
        }
    }
    Shortcut {
        sequence: "Ctrl+F"; enabled: dialog.visible && dialog.jobs.count > 0
        onActivated: { query.forceActiveFocus(); query.selectAll() }
    }
    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            Layout.fillWidth: true; spacing: 10
            AppButton {
                objectName: "queueAdd"
                text: "添加文件"; implicitHeight: 36
                enabled: !controller.busy
                onClicked: controller.chooseFile("queue")
            }
            TextField {
                id: query; objectName: "queueSearch"
                visible: dialog.jobs.count > 0
                Layout.fillWidth: true; Layout.minimumWidth: 152; Layout.preferredHeight: 36
                leftPadding: 12; rightPadding: 32; selectByMouse: true
                color: dialog.ink; font.pixelSize: 13; placeholderTextColor: "#64776d"
                placeholderText: "搜索文件名   Ctrl+F"
                background: Rectangle {
                    radius: 9; color: "#f8f9f4"
                    border.color: query.activeFocus ? "#48735d" : "#d5dfd3"
                }
                AppButton {
                    objectName: "queueClearSearch"; visible: !!query.text
                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                    implicitWidth: 32; implicitHeight: 32; padding: 0; quiet: true; font.pixelSize: 17
                    text: "×"; Accessible.name: "清除搜索"
                    onClicked: { query.text = ""; dialog.applyFilters() }
                }
                onTextEdited: dialog.applyFilters()
                onAccepted: dialog.applyFilters()
            }
            CaseChoice {
                id: media; objectName: "queueKind"; visible: dialog.jobs.count > 0
                allLabel: "全部类型"; entries: [{key: "照片", label: "照片"}, {key: "视频", label: "视频"}]
                Layout.fillWidth: false; Layout.preferredWidth: 108; Layout.preferredHeight: 36
                Accessible.name: "媒体类型"; onActivated: dialog.applyFilters()
            }
            Item { Layout.fillWidth: true; visible: !dialog.jobs.count }
            AppButton {
                objectName: "queueRetryAll"; visible: dialog.view.retryable > 0
                enabled: !controller.busy; implicitHeight: 36
                text: "重新排队 " + dialog.view.retryable + " 项"
                ToolTip.visible: hovered; ToolTip.text: "将列表中失败、已取消或部分完成的文件放回待检测列表。"
                onClicked: { dialog.jobs.retryFiltered(); dialog.selectCategory("pending") }
            }
            AppButton {
                objectName: "queueClear"; text: "清空列表"; quiet: true
                visible: dialog.jobs.count > 0 && !dialog.filtered; enabled: !controller.busy; implicitHeight: 36
                onClicked: dialog.jobs.clear()
                ToolTip.visible: hovered; ToolTip.text: "保留原文件及历史记录"
            }
            AppButton {
                objectName: "queueReset"; text: "清除筛选"; quiet: true
                visible: dialog.filtered; implicitHeight: 36; onClicked: dialog.resetFilters()
            }
            Rectangle { Layout.preferredWidth: 1; Layout.preferredHeight: 20; color: "#dbe2d7" }
            AppButton {
                objectName: "queueRegression"; text: "回归评测"; implicitHeight: 36
                enabled: !controller.busy || !!controller.regression?.running
                onClicked: dialog.regressionRequested()
                ToolTip.visible: hovered; ToolTip.text: "首次读取全部队列照片，不受筛选影响。也可以打开本机清单。"
            }
        }
        RowLayout {
            visible: dialog.jobs.count > 0; Layout.fillWidth: true; spacing: 2
            Repeater {
                model: [
                    {key: "", label: "全部"}, {key: "pending", label: "待检测"},
                    {key: "running", label: "检测中", optional: true},
                    {key: "attention", label: "需复核"}, {key: "no_face", label: "未检出脸"},
                    {key: "clear", label: "未提示"}, {key: "failed", label: "失败"},
                    {key: "partial", label: "部分完成", optional: true},
                    {key: "cancelled", label: "已取消", optional: true},
                    {key: "unknown", label: "无法判断", optional: true}
                ]
                delegate: Button {
                    id: tab
                    required property var modelData
                    readonly property bool selected: dialog.category === modelData.key
                    readonly property int number: dialog.view.counts[modelData.key || "all"] || 0
                    objectName: "queueFilter_" + (modelData.key || "all")
                    visible: !modelData.optional || selected || number > 0
                    Layout.preferredHeight: 36; Layout.preferredWidth: caption.implicitWidth + 26
                    Layout.minimumWidth: 66
                    text: modelData.label + "  " + number
                    leftPadding: 2; rightPadding: 2; hoverEnabled: true
                    onClicked: dialog.selectCategory(modelData.key)
                    background: Rectangle {
                        radius: 7; color: tab.hovered ? "#ebf0e7" : "transparent"
                        border.color: tab.visualFocus ? "#aa925a" : "transparent"
                        Rectangle {
                            visible: tab.selected; anchors.bottom: parent.bottom
                            anchors.horizontalCenter: parent.horizontalCenter
                            width: parent.width - 16; height: 3; radius: 2; color: "#35634d"
                        }
                    }
                    contentItem: Text {
                        id: caption
                        text: tab.text; font.pixelSize: 13; font.bold: tab.selected
                        color: tab.selected ? dialog.ink : dialog.muted; elide: Text.ElideRight
                        horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    }
                    ToolTip.visible: hovered && (caption.truncated || modelData.key === "attention")
                    ToolTip.text: modelData.key === "attention" ? "含部分完成但已有提示的文件" : text
                }
            }
            Item { Layout.fillWidth: true; Layout.minimumWidth: 0 }
        }
        Rectangle {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 200
            radius: 12; color: files.containsDrag ? "#e5efe5" : "#f4f5ee"
            border.color: files.containsDrag ? "#67917b" : "#dce3d8"
            Column {
                visible: !dialog.jobs.count; anchors.centerIn: parent; spacing: 11
                Image { source: "face-scan.svg"; width: 58; height: 58; anchors.horizontalCenter: parent.horizontalCenter }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: files.containsDrag ? "松开加入队列" : "把照片和视频拖到这里"
                    font.family: "SimSun"; font.bold: true; font.pixelSize: 21; color: dialog.ink
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: "按加入顺序逐个检测，同一路径只加入一次。预览不会启动检测。"
                    color: dialog.muted; font.pixelSize: 13
                }
            }
            Column {
                visible: dialog.jobs.count > 0 && !list.count
                anchors.centerIn: parent; spacing: 14
                Text {
                    text: "没有符合筛选条件的文件"; color: dialog.muted
                    anchors.horizontalCenter: parent.horizontalCenter; font.pixelSize: 15
                }
                AppButton {
                    objectName: "queueShowAll"; text: "显示全部"; implicitHeight: 36
                    anchors.horizontalCenter: parent.horizontalCenter
                    onClicked: dialog.resetFilters()
                }
            }
            ListView {
                id: list; objectName: "queueList"; clip: true
                visible: count > 0
                anchors.fill: parent; anchors.margins: 6
                model: dialog.view.rows
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {}
                delegate: Rectangle {
                    id: entry
                    required property var modelData
                    required property int index
                    readonly property string status: modelData.state
                    readonly property bool active: status === "running"
                    readonly property bool retry: ["failed","cancelled","partial"].includes(status)
                    readonly property color tone: status === "failed" ? "#95462b" :
                        (retry || modelData.attention) ? dialog.ochre :
                        ["no_face", "unknown"].includes(modelData.category) ? dialog.muted : dialog.ink
                    objectName: "queueRow"
                    width: list.width - 10; height: 76; radius: 8
                    color: active ? "#e0ebe0" : hover.hovered ? "#e9ede3" : "transparent"
                    HoverHandler { id: hover }
                    Rectangle {
                        x: 0; y: 14; width: 3; height: parent.height - 28; radius: 2
                        color: entry.active ? "#39715a" : "#a27838"; visible: entry.active || entry.modelData.attention
                    }
                    Rectangle {
                        x: 15; width: parent.width - 30; height: 1; anchors.bottom: parent.bottom
                        visible: !entry.active && entry.index+1 < list.count; color: "#dde3d8"
                    }
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 8; spacing: 12
                        Column {
                            Layout.preferredWidth: 42; spacing: 4
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter; color: dialog.muted
                                text: String(entry.modelData.position).padStart(2,"0")
                                font.pixelSize: 15; font.bold: true
                            }
                            Text { anchors.horizontalCenter: parent.horizontalCenter; text: entry.modelData.kind; color: dialog.muted; font.pixelSize: 11 }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 5
                            Text {
                                Layout.fillWidth: true; text: entry.modelData.name
                                color: dialog.ink; font.bold: true; font.pixelSize: 14
                                elide: Text.ElideMiddle; textFormat: Text.PlainText
                            }
                            Text {
                                Layout.fillWidth: true
                                text: entry.active ? (dialog.pauseLabel || controller.progressText) :
                                      entry.modelData.info || (controller.localData.temporary ? "临时模式 · 仅本次可见" :
                                      entry.modelData.folder ? "所在文件夹  ·  " + entry.modelData.folder : "等待检测")
                                textFormat: Text.PlainText; font.pixelSize: 12; elide: Text.ElideMiddle
                                color: entry.retry || entry.modelData.attention ? entry.tone : dialog.muted
                            }
                            ToolTip.visible: hint.hovered && !controller.localData.temporary; ToolTip.delay: 650
                            ToolTip.text: entry.modelData.path + (entry.modelData.info ? "\n" + entry.modelData.info : "")
                            HoverHandler { id: hint }
                        }
                        Text {
                            Layout.preferredWidth: 70; horizontalAlignment: Text.AlignHCenter
                            objectName: "queueState"
                            text: entry.active && dialog.pauseLabel ? dialog.pauseLabel : entry.modelData.displayLabel
                            color: entry.tone; font.pixelSize: 13; font.bold: entry.active || entry.modelData.attention
                        }
                        Item {
                            visible: dialog.view.retryable > 0
                            Layout.preferredWidth: 58; Layout.preferredHeight: 34
                            AppButton {
                                objectName: "queueRetry"; text: "重试"; enabled: !controller.busy
                                visible: entry.retry; anchors.fill: parent
                                onClicked: dialog.jobs.runOne(entry.modelData.id)
                            }
                        }
                        AppButton {
                            objectName: "queueOpen"; implicitWidth: 78; implicitHeight: 34
                            enabled: !controller.busy
                            text: entry.modelData.batch ? "看结果" : "预览"
                            onClicked: if (dialog.jobs.openItem(entry.modelData.id)) dialog.close()
                        }
                        AppButton {
                            objectName: "queueRemove"; text: "移出"; quiet: true; enabled: !entry.active
                            implicitWidth: 58; implicitHeight: 34
                            onClicked: dialog.jobs.remove(entry.modelData.id)
                        }
                    }
                }
            }
            DropArea {
                id: files; anchors.fill: parent; enabled: !controller.busy
                onDropped: function(drop) {
                    if (!drop.hasUrls) return
                    drop.acceptProposedAction()
                    controller.dropFiles(drop.urls, true)
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Text {
                Layout.fillWidth: true; textFormat: Text.PlainText; color: dialog.muted
                text: dialog.jobs.notice || "队列仅保留在本次会话。移出或清空列表不会删除原文件和历史记录。"
                wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight; font.pixelSize: 12
            }
            Text {
                visible: dialog.filtered; color: dialog.muted; font.pixelSize: 12
                text: "筛出 " + list.count + " / " + dialog.jobs.count + " 项"
            }
        }
    }
    footer: Item {
        implicitHeight: 82
        Rectangle { x: 24; width: parent.width - 48; height: 1; color: "#e0e5db" }
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 24; anchors.rightMargin: 24; spacing: 10
            ColumnLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 300; Layout.preferredWidth: 400; Layout.maximumWidth: 460; spacing: 8
                Text {
                    objectName: "queueProgress"
                    Layout.fillWidth: true; elide: Text.ElideRight; color: dialog.ink; font.pixelSize: 13
                    text: !dialog.jobs.count ? "添加文件后即可开始检测" :
                          "队列已处理 " + dialog.jobs.processed + " / " + dialog.jobs.count + " 项    ·    " +
                          (dialog.jobs.running ? dialog.pauseLabel || controller.progressText || "准备检测" :
                           "已完成 " + dialog.jobs.completed + " 项" + (dialog.jobs.retryable ? "，可重试 " + dialog.jobs.retryable + " 项" : ""))
                }
                Rectangle {
                    visible: dialog.jobs.count > 0; Layout.fillWidth: true; implicitHeight: 5
                    radius: 3; color: "#e3e8de"
                    Rectangle {
                        height: parent.height; radius: 3; color: "#44745b"
                        width: dialog.jobs.count ? parent.width * dialog.jobs.processed / dialog.jobs.count : 0
                        Behavior on width { enabled: !controller.reducedMotion; NumberAnimation { duration: 150 } }
                    }
                }
            }
            Item { Layout.fillWidth: true }
            AppButton { objectName: "queueBack"; text: "回工作台"; onClicked: dialog.close() }
            AppButton {
                objectName: "queuePause"; visible: dialog.jobs.running
                text: controller.pauseRequested ? "继续" : "暂停"
                enabled: controller.canPause; onClicked: controller.togglePause()
            }
            AppButton {
                objectName: "queueRun"; primary: true; implicitWidth: 140
                text: dialog.jobs.running ? "停止队列" : "开始检测" + (dialog.view.pending ? "  " + dialog.view.pending + " 项" : "")
                enabled: dialog.jobs.running || (!controller.busy && dialog.view.pending > 0)
                ToolTip.visible: hovered
                ToolTip.text: dialog.jobs.running ? "停止会取消当前项，其余待检文件保留在队列。" :
                              dialog.filtered ? "只检测筛出的待检文件。" : "按加入顺序检测全部待检文件。"
                onClicked: dialog.jobs.running ? dialog.jobs.stop() : dialog.begin()
            }
        }
    }
}
