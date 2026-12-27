import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppDialog {
    id: dialog
    objectName: "taskQueueDialog"
    readonly property var jobs: controller.taskQueue
    readonly property color ink: "#274f42"
    readonly property color muted: "#586f62"
    readonly property color ochre: "#855520"
    readonly property string pauseLabel: controller.paused ? "已暂停" : controller.pauseRequested ? "正在暂停" : ""
    width: Math.min(808, parent ? parent.width - 64 : 808)
    height: Math.min(625, parent ? parent.height - 60 : 625)
    title: "检测队列"
    eyebrow: "谛听  /  批量检测"
    subtitle: jobs.count ? jobs.summary : "照片和视频可一起加入，按列表顺序逐个检测。"
    standardButtons: Dialog.NoButton
    onOpened: revealCurrent()
    function revealCurrent() {
        if (!jobs.current) return
        const rows = jobs.rows
        for (let i=0; i<rows.length; ++i)
            if (rows[i].id === jobs.current) {
                list.positionViewAtIndex(i,ListView.Contain)
                break
            }
    }
    function begin() {
        jobs.start()
        if (jobs.running) dialog.close()
    }
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true; spacing: 10
            AppButton {
                objectName: "queueAdd"
                text: "添加文件"; implicitHeight: 36
                enabled: !controller.busy
                onClicked: controller.chooseFile("queue")
            }
            AppButton {
                objectName: "queueRetryAll"; visible: dialog.jobs.retryable > 0
                enabled: !controller.busy; implicitHeight: 36
                text: "重新排队 " + dialog.jobs.retryable + " 项"
                onClicked: dialog.jobs.retry("")
            }
            Item { Layout.fillWidth: true }
            AppButton {
                objectName: "queueClear"; text: "清空列表"; quiet: true
                visible: dialog.jobs.count > 0; enabled: !controller.busy; implicitHeight: 36
                onClicked: dialog.jobs.clear()
                ToolTip.visible: hovered; ToolTip.text: "保留原文件及历史记录"
            }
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
                    text: "同一个文件只加入一次，预览不会启动检测。"
                    color: dialog.muted; font.pixelSize: 13
                }
            }
            ListView {
                id: list; objectName: "queueList"; clip: true
                anchors.fill: parent; anchors.margins: 6
                model: dialog.jobs.rows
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
                                                 (retry || modelData.attention) ? dialog.ochre : dialog.ink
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
                                text: String(entry.index+1).padStart(2,"0")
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
                                      entry.modelData.info || (controller.localData.temporary ? "临时模式 · 仅本次可见" : entry.modelData.path)
                                textFormat: Text.PlainText; font.pixelSize: 12; elide: Text.ElideMiddle
                                color: entry.retry || entry.modelData.attention ? entry.tone : dialog.muted
                            }
                            ToolTip.visible: hint.hovered && !controller.localData.temporary; ToolTip.delay: 650
                            ToolTip.text: entry.modelData.path + (entry.modelData.info ? "\n" + entry.modelData.info : "")
                            HoverHandler { id: hint }
                        }
                        Text {
                            Layout.preferredWidth: 70; horizontalAlignment: Text.AlignHCenter
                            text: entry.active && dialog.pauseLabel ? dialog.pauseLabel : entry.modelData.stateLabel
                            color: entry.tone; font.pixelSize: 13; font.bold: entry.active
                        }
                        AppButton {
                            objectName: "queueOpen"; implicitWidth: 78; implicitHeight: 34
                            enabled: !controller.busy
                            text: entry.modelData.batch ? "看结果" : "预览"
                            onClicked: if (dialog.jobs.openItem(entry.modelData.id)) dialog.close()
                        }
                        AppButton {
                            objectName: "queueRetry"; text: "重试"; enabled: !controller.busy
                            visible: entry.retry; implicitWidth: 58; implicitHeight: 34
                            onClicked: dialog.jobs.runOne(entry.modelData.id)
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
                id: files; anchors.fill: parent
                onDropped: function(drop) {
                    if (!drop.hasUrls) return
                    drop.acceptProposedAction()
                    controller.dropFiles(drop.urls, true)
                }
            }
        }
        Text {
            Layout.fillWidth: true; textFormat: Text.PlainText; color: dialog.muted
            text: dialog.jobs.notice || "待检测列表仅保留在本次会话。移出列表不会删除原文件和历史记录。"
            wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight; font.pixelSize: 12
        }
    }
    footer: Item {
        implicitHeight: 82
        Rectangle { x: 24; width: parent.width - 48; height: 1; color: "#e0e5db" }
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 24; anchors.rightMargin: 24; spacing: 10
            Text {
                Layout.fillWidth: true; color: dialog.muted; font.pixelSize: 12
                text: dialog.jobs.running ? "停止会取消当前项，其余文件仍在队列。" : "完成的检测可在历史记录中重新查看。"
            }
            AppButton { objectName: "queueBack"; text: "回工作台"; onClicked: dialog.close() }
            AppButton {
                objectName: "queuePause"; visible: dialog.jobs.running
                text: controller.pauseRequested ? "继续" : "暂停"
                enabled: controller.canPause; onClicked: controller.togglePause()
            }
            AppButton {
                objectName: "queueRun"; primary: true; implicitWidth: 140
                text: dialog.jobs.running ? "停止队列" : "开始检测" + (dialog.jobs.pending ? "  " + dialog.jobs.pending + " 项" : "")
                enabled: dialog.jobs.running || (!controller.busy && dialog.jobs.pending > 0)
                onClicked: dialog.jobs.running ? dialog.jobs.stop() : dialog.begin()
            }
        }
    }
}
