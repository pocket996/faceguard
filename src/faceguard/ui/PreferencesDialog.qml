pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppDialog {
    id: panel
    objectName: "settingsDialog"
    signal volumeRequested()
    signal detailsRequested()
    readonly property var vault: controller.localData
    readonly property bool available: !controller.busy && !controller.review.busy && !controller.report.busy && !vault.busy
    readonly property var tabs: ["显示与检测", "隐私与文件", "备份与恢复", "快捷操作"]
    readonly property var tally: vault.counts
    property int section: 0
    function present(tab) { section = tab; open() }
    width: Math.min(840, parent ? parent.width - 70 : 840)
    height: Math.min(650, parent ? parent.height - 60 : 650)
    title: "工作空间设置"; eyebrow: "谛听  /  本机偏好"
    closePolicy: vault.busy ? Popup.NoAutoClose : Popup.CloseOnEscape | Popup.CloseOnPressOutside
    closeEnabled: !vault.busy
    onAboutToShow: advancedToggle.expanded = false
    onClosed: section = 0
    standardButtons: Dialog.NoButton
    component Heading: Text {
        color: "#294e41"; font.pixelSize: 19; font.bold: true
        Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
    }
    component Hint: Text {
        color: "#566e61"; font.pixelSize: 13; lineHeight: 1.38
        Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
    }
    component Rule: Rectangle {
        Layout.fillWidth: true; implicitHeight: 1; color: "#dde4d9"
    }
    component CountStrip: Rectangle {
        implicitHeight: 81; radius: 12; color: "#eef2e9"; Layout.fillWidth: true
        RowLayout {
            anchors.fill: parent; anchors.margins: 12; spacing: 2
            Repeater {
                model: ["records", "batches", "reviews", "favorites"]
                ColumnLayout {
                    required property int index
                    required property string modelData
                    Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: 4
                    Text {
                        text: panel.tally[modelData] ?? "—"; font.pixelSize: 21
                        font.bold: true; color: "#285342"; Layout.alignment: Qt.AlignHCenter
                    }
                    Text {
                        text: ["导入记录", "检测批次", "复核意见", "收藏"][index]
                        font.pixelSize: 12; color: "#526e60"; Layout.alignment: Qt.AlignHCenter
                    }
                }
            }
        }
    }
    contentItem: RowLayout {
        spacing: 23
        ColumnLayout {
            Layout.fillHeight: true; Layout.preferredWidth: 149; spacing: 6
            Repeater {
                model: panel.tabs
                AppButton {
                    required property var modelData
                    required property int index
                    objectName: ["settingsGeneral", "settingsPrivacy", "settingsBackup", "settingsKeys"][index]
                    primary: panel.section === index; quiet: !primary
                    Layout.fillWidth: true; implicitHeight: 44
                    enabled: !panel.vault.busy
                    text: modelData; font.pixelSize: 14
                    onClicked: panel.section = index
                }
            }
            Item { Layout.fillHeight: true }
            Text {
                Layout.alignment: Qt.AlignHCenter; Layout.bottomMargin: 14
                text: panel.vault.temporary ? "●  临时模式" : "●  本机历史"
                font.bold: true; color: panel.vault.temporary ? "#885b26" : "#42725e"; font.pixelSize: 13
            }
        }
        Rectangle { Layout.fillHeight: true; implicitWidth: 1; color: "#dae1d9" }
        StackLayout {
            Layout.fillHeight: true; Layout.fillWidth: true; currentIndex: panel.section
            Layout.minimumWidth: 0; Layout.minimumHeight: 0
            ColumnLayout {
                spacing: 11
                Heading { text: "显示与检测" }
                RowLayout {
                    Layout.fillWidth: true
                    AppSwitch { objectName: "reducedMotionSwitch"; text: "减少动态效果"; checked: controller.reducedMotion; onClicked: controller.toggleReducedMotion() }
                    Item { Layout.fillWidth: true }
                    AppSwitch { objectName: "topmostSwitch"; text: "窗口始终置顶"; checked: controller.topmost; onClicked: controller.toggleTopmost() }
                    Item { Layout.fillWidth: true }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 12
                    AppButton { objectName: "volumePreviewEntry"; text: "角色立体预览  ↗"; Layout.fillWidth: true; onClicked: { panel.close(); panel.volumeRequested() } }
                    AppButton { objectName: "technicalDetails"; text: "技术详情  ↗"; Layout.fillWidth: true; onClicked: { panel.close(); panel.detailsRequested() } }
                }
                Rule { Layout.topMargin: 5; Layout.bottomMargin: 3 }
                Text {
                    text: "当前生成模型  ·  " + controller.generationModelLabel
                    color: "#315748"; font.bold: true; font.pixelSize: 15; Layout.fillWidth: true; wrapMode: Text.Wrap
                }
                Hint { text: controller.generationModelNotice }
                AppButton {
                    id: advancedToggle; objectName: "advancedModelOptions"
                    property bool expanded: false
                    text: expanded ? "收起高级选项  ▴" : "高级选项 · 实验模型  ▾"
                    quiet: true; implicitHeight: 38; onClicked: expanded = !expanded
                }
                AppComboBox {
                    objectName: "generationModelSelector"; visible: advancedToggle.expanded
                    Layout.fillWidth: true; enabled: panel.available
                    model: controller.generationModels; textRole: "label"
                    currentIndex: controller.generationModelIndex
                    onActivated: function(index) { controller.setGenerationModel(index) }
                }
                Hint { visible: advancedToggle.expanded; text: "候选模型供对照评测用。切换后需要重新检测，历史结果保留原版本。" }
                Item { Layout.fillHeight: true }
            }
            ColumnLayout {
                spacing: 10
                RowLayout {
                    Layout.fillWidth: true
                    Heading { text: panel.vault.temporary ? "本次历史仅存于内存" : "本机历史与原件" }
                    AppButton {
                        objectName: "switchPrivacy"; implicitHeight: 37
                        text: panel.vault.temporary ? "结束临时模式" : "进入临时模式"
                        primary: true; enabled: panel.available; onClicked: modePrompt.open()
                    }
                }
                Hint {
                    text: panel.vault.temporary
                        ? "当前记录与日常库隔离，结束临时模式或退出应用后丢弃。手动导出的报告和 CSV 仍会保留。"
                        : "本机保存原件路径、检测结果和复核意见。临时模式使用独立的内存库，适合不想保留记录的检测。"
                }
                CountStrip {}
                RowLayout {
                    Layout.fillWidth: true
                    AppButton { objectName: "clearView"; text: "清理当前预览与队列"; implicitHeight: 38; enabled: panel.available; onClicked: clearPrompt.open() }
                    Item { Layout.fillWidth: true }
                    AppButton {
                        objectName: "scanSources"; visible: !panel.vault.temporary
                        text: panel.vault.checked < 0 ? "检查原件" : "重新检查"
                        implicitHeight: 38; enabled: panel.available && panel.tally.records > 0
                        onClicked: panel.vault.checkFiles()
                    }
                }
                Rule {}
                Hint {
                    text: panel.vault.temporary ? "照片和视频仍从原位置读取。人脸预览与热力图可能使用临时文件。临时模式不会清除系统最近访问记录。"
                        : panel.vault.checked < 0 ? "“检查原件”逐条检查最新批次对应的路径、大小和修改时间。原件移走后可重新关联。清理预览只释放当前工作区，不删除历史和原件。"
                        : "已检查 " + panel.vault.checked + " 条导入，需核对 " + panel.vault.issues.length + " 条。重新关联会更新该次导入所有批次的路径，仅校验大小与修改时间。"
                }
                ListView {
                    id: files; objectName: "sourceIssues"
                    model: panel.vault.issues; Layout.fillWidth: true; Layout.fillHeight: true
                    clip: true; spacing: 3; boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: ScrollBar {}
                    delegate: Rectangle {
                        id: entry
                        required property var modelData
                        width: files.width - 14; height: 58; radius: 8; color: "#f4f4ec"
                        RowLayout {
                            anchors.fill: parent; anchors.margins: 9
                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 3
                                Text {
                                    text: entry.modelData.name; font.bold: true; textFormat: Text.PlainText
                                    Layout.fillWidth: true; color: "#2b5142"; elide: Text.ElideMiddle; font.pixelSize: 13
                                }
                                Text { text: entry.modelData.day + "  ·  " + entry.modelData.reason; font.pixelSize: 12; color: "#825025" }
                            }
                            AppButton {
                                objectName: "relinkSource"; visible: entry.modelData.canRelink
                                enabled: panel.available; text: "重新关联"; implicitHeight: 34
                                onClicked: panel.vault.reconnect(entry.modelData.record, entry.modelData.batch)
                            }
                        }
                    }
                }
            }
            ColumnLayout {
                spacing: 13
                Heading { text: "备份与恢复" }
                CountStrip {}
                Hint {
                    text: panel.vault.temporary ? "临时模式期间不提供备份或恢复。结束临时模式后，可管理日常历史库。"
                        : "备份中包含文件路径、分类收藏、各批次检测结果、复核意见和案例。原始照片、视频、模型、界面偏好和待检队列不在其中。"
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 12
                    enabled: !panel.vault.temporary && panel.available
                    AppButton { objectName: "makeBackup"; primary: true; text: "保存备份…"; onClicked: panel.vault.chooseBackup() }
                    AppButton { objectName: "readBackup"; text: "检查并恢复…"; onClicked: panel.vault.chooseRestore() }
                    Item { Layout.fillWidth: true }
                    AppButton { objectName: "openDataFolder"; text: panel.vault.lastFile ? "打开副本所在目录" : "打开历史库目录"; quiet: true; onClicked: panel.vault.openFolder() }
                }
                Hint { visible: !!text; text: panel.vault.lastFile; font.bold: true; color: "#365946" }
                Rule {}
                Hint {
                    text: "备份文件未加密，请妥善存放。只恢复自己信任的 .fgbackup 文件。恢复前可预览条数，确认后会先保存当前库的副本，再替换记录。"
                }
                Item { Layout.fillHeight: true }
            }
            ShortcutGuide {}
        }
    }
    footer: Item {
        implicitHeight: 80
        Rectangle { x: 24; width: parent.width - 48; height: 1; color: "#e0e5db" }
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 24; anchors.rightMargin: 24; spacing: 14
            BusyIndicator { running: panel.vault.busy; visible: running; Layout.preferredWidth: 26; Layout.preferredHeight: 26 }
            Hint {
                text: panel.vault.message || (panel.available ? "偏好自动保存在本机" : "当前任务结束后可管理历史数据。")
                color: panel.vault.error ? "#973f28" : "#456956"; objectName: "dataFeedback"
            }
            AppButton { objectName: "dialogConfirm"; text: "完成设置"; primary: true; enabled: !panel.vault.busy; onClicked: panel.accept() }
        }
    }
    AppDialog {
        id: modePrompt; objectName: "modePrompt"; width: 480
        title: panel.vault.temporary ? "结束临时模式？" : "进入临时模式？"
        eyebrow: "隐私与文件"; standardButtons: Dialog.Ok | Dialog.Cancel
        confirmText: panel.vault.temporary ? "丢弃临时记录并退出" : "进入临时模式"
        contentItem: Hint {
            text: panel.vault.temporary ? "本次临时历史、收藏、复核意见、队列和回归评测将被清空，无法恢复。手动保存的文件不受影响。"
                : "将关闭当前文件，清空队列和回归评测。本机历史保留，已导入的记录不会转入临时库。临时检测请在切换后重新导入。"
        }
        onAccepted: panel.vault.switchMode()
    }
    AppDialog {
        id: clearPrompt; objectName: "clearWorkspacePrompt"; width: 460
        title: "清理当前工作区？"; eyebrow: "隐私与文件"; standardButtons: Dialog.Ok | Dialog.Cancel
        confirmText: "清理工作区"
        contentItem: Hint { text: "将关闭当前文件，清空队列、回归评测与本次预览缓存。已保存的记录、原始文件和导出文件均保留。" }
        onAccepted: panel.vault.clearView()
    }
    AppDialog {
        id: restore; objectName: "restorePrompt"; width: 550
        readonly property var source: panel.vault.preview
        title: "用备份替换本机记录？"; eyebrow: "已检查备份  /  确认恢复"
        standardButtons: Dialog.Ok | Dialog.Cancel
        confirmText: "保存副本并恢复"
        contentItem: ColumnLayout {
            spacing: 14
            Heading { text: restore.source.name || ""; font.pixelSize: 15 }
            Hint { text: "备份时间  " + (restore.source.created || "") }
            Hint {
                font.bold: true
                text: "备份内有 " + (restore.source.records ?? 0) + " 条导入、" + (restore.source.batches ?? 0)
                      + " 个批次、" + (restore.source.reviews ?? 0) + " 条复核意见、" + (restore.source.favorites ?? 0) + " 条收藏。"
            }
            Hint {
                text: "将替换本机现有的 " + (panel.tally.records ?? 0) + " 条导入及其全部批次和意见，同时关闭当前素材，清空队列和回归评测。恢复前的副本保存在历史库目录。不会删除原件。"
                color: "#885327"
            }
        }
        onAccepted: panel.vault.confirmRestore()
        onRejected: panel.vault.discardPreview()
    }
    Connections {
        target: panel.vault
        function onPreviewReady() { if (panel.visible) restore.open(); else panel.vault.discardPreview() }
    }
}
