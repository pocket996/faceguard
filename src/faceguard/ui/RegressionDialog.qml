pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppDialog {
    id: dialog
    objectName: "regressionDialog"
    readonly property var session: controller.regression
    readonly property var stats: session.summary
    readonly property bool done: session.hasResult
    readonly property bool editable: !session.running && !done
    readonly property color ink: "#264d40"
    readonly property color muted: "#607468"
    readonly property color red: "#a5442b"
    readonly property color ochre: "#895b25"
    readonly property bool dense: height < 755
    width: Math.min(1200, parent ? parent.width - 40 : 1040)
    height: Math.min(835, parent ? parent.height - 32 : 688)
    title: "回归评测"
    eyebrow: "批量检测  /  高级选项  /  照片 · 整脸生成"
    standardButtons: Dialog.NoButton
    closePolicy: session.running ? Popup.NoAutoClose : Popup.CloseOnEscape
    closeEnabled: !session.running
    onAboutToShow: if (!session.count && controller.taskQueue.count) session.fromQueue()
    onOpened: if (!session.running) search.forceActiveFocus()
    function filter(key) {
        if (key !== undefined) categories.choose(key)
        session.filterRows(categories.key, search.text)
        list.positionViewAtBeginning()
    }
    Connections {
        target: dialog.session
        function onResetFilters() {
            categories.currentIndex = 0
            search.clear()
        }
        function onRunningChanged() {
            if (dialog.session.evaluating) list.follow = true
        }
        function onChanged() {
            if (dialog.session.evaluating && list.follow && dialog.session.processed > 0)
                list.positionViewAtIndex(dialog.session.processed - 1, ListView.Contain)
        }
    }
    function act(action) {
        if (action === "edit") session.edit()
        else if (action === "queue") session.fromQueue()
        else if (action === "clear") session.clear()
        else session.fileAction(action)
    }
    function request(action) {
        if (session.count && (action !== "save" && action !== "export")) {
            confirm.action = action
            confirm.open()
        } else act(action)
    }
    AppDialog {
        id: confirm
        property string action
        width: 480
        title: action === "edit" ? "保留清单，重新设置评测" : action === "clear" ? "清空本次评测" : "替换当前清单"
        standardButtons: Dialog.Ok | Dialog.Cancel
        confirmText: "继续"
        contentItem: Text {
            color: dialog.ink; wrapMode: Text.Wrap; font.pixelSize: 14; lineHeight: 1.4
            text: (confirm.action === "edit" ? "将清除上轮结果，保留原片指纹和标注。"
                   : "当前清单、标注和结果将从窗口移除。") +
                  "如需留存，请先保存清单或导出结果。原片、已保存文件和普通队列不受影响。"
        }
        onAccepted: dialog.act(action)
    }
    component Note: Text {
        textFormat: Text.PlainText
        color: dialog.muted; font.pixelSize: 12
        elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
    }
    component MiniButton: AppButton {
        implicitHeight: 34; implicitWidth: contentItem.implicitWidth + 24
    }
    component ColumnTitle: Note {
        horizontalAlignment: Text.AlignHCenter
        Layout.preferredWidth: 67
    }
    component Score: ColumnTitle {
        required property var side
        text: side ? (side.alert ? "! " : "") + (side.score > 0 && side.score < 0.001 ? "<0.001"
                   : side.score < 1 && side.score > 0.999 ? ">0.999" : Number(side.score).toFixed(3)) : "—"
        font.pixelSize: 14; font.bold: !!side?.alert
        color: side?.alert ? dialog.red : dialog.muted
        Accessible.name: side ? (side.alert ? "有提示 " : "未提示 ") + side.score : "无读数"
        ToolTip.visible: point.containsMouse && !!side
        ToolTip.text: side ? (side.alert ? "有提示  " : "未提示  ") + side.score : ""
        MouseArea { id: point; anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.NoButton }
    }
    component Reading: ColumnLayout {
        required property string value
        required property bool heading
        Layout.preferredWidth: 91; Layout.fillWidth: false
        spacing: 3
        Note {
            Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; text: parent.value
            color: dialog.ink; font.bold: true; font.pixelSize: parent.heading ? 12 : 14
        }
        Rectangle {
            readonly property string value: parent.value
            Layout.alignment: Qt.AlignRight; implicitWidth: 75; implicitHeight: 4; radius: 2
            visible: value.endsWith("%")
            color: "#dbe2d6"
            Rectangle {
                width: parent.visible ? parent.width * parseFloat(parent.value) / 100 : 0
                height: parent.height; radius: 2; color: "#a66942"
            }
        }
    }
    component Metric: RowLayout {
        required property string name
        required property string a
        required property string b
        property bool heading: false
        Layout.fillWidth: true
        spacing: 1
        Note { Layout.fillWidth: true; text: parent.name; font.pixelSize: 13 }
        Reading { value: parent.a; heading: parent.heading }
        Reading { value: parent.b; heading: parent.heading }
    }
    component ModelChoice: RowLayout {
        required property bool first
        spacing: 10; Layout.fillWidth: true
        Note { color: dialog.ink; font.bold: true; font.pixelSize: 14; text: parent.first ? "甲" : "乙" }
        CaseChoice {
            objectName: parent.first ? "regressionLeft" : "regressionRight"
            entries: controller.generationModels
            currentIndex: parent.first ? dialog.session.left : dialog.session.right
            visible: dialog.editable
            onActivated: index => {
                const r = dialog.session
                r.select(parent.first ? index : r.left, parent.first ? r.right : index)
            }
        }
        Note {
            visible: !dialog.editable
            Layout.fillWidth: true; Layout.preferredHeight: 30
            color: dialog.ink; font.pixelSize: 13
            text: controller.generationModels[parent.first ? dialog.session.left : dialog.session.right]?.label || ""
        }
    }
    function fraction(n, d) {
        return d ? n + " / " + d : "—"
    }
    function rate(n, d) {
        return d ? (100*n/d).toFixed(1) + "%" : "—"
    }

    contentItem: RowLayout {
        spacing: 18
        ColumnLayout {
            Layout.fillWidth: true; Layout.fillHeight: true
            spacing: dialog.dense ? 8 : 13
            RowLayout {
                spacing: 7
                Note {
                    text: "照片清单  " + dialog.session.count
                    font.pixelSize: 17; font.bold: true; color: dialog.ink; Layout.fillWidth: true
                }
                MiniButton {
                    objectName: "regressionQueue"; text: "读取队列"; enabled: !dialog.session.running && controller.taskQueue.count > 0
                    onClicked: dialog.request("queue")
                }
                MiniButton {
                    objectName: "regressionLoad"; text: "打开清单"; enabled: !dialog.session.running
                    onClicked: dialog.request("load")
                }
                MiniButton {
                    objectName: "regressionSave"; text: "保存清单"; enabled: !dialog.session.running && dialog.session.count > 0
                    ToolTip.visible: hovered; ToolTip.text: "保存原片路径、文件指纹和标注，仅供本机使用"
                    onClicked: dialog.act("save")
                }
                MiniButton {
                    objectName: "regressionClear"; text: "清空"; quiet: true
                    enabled: !dialog.session.running && dialog.session.count > 0
                    onClicked: dialog.request("clear")
                }
            }
            RowLayout {
                spacing: 10
                TextField {
                    id: search
                    objectName: "regressionSearch"
                    Layout.fillWidth: true; Layout.preferredHeight: 36
                    enabled: !dialog.session.running
                    placeholderText: "按文件名或序号查找"
                    color: dialog.ink; placeholderTextColor: dialog.muted
                    selectByMouse: true; leftPadding: 12; font.pixelSize: 13
                    background: Rectangle { radius: 9; color: "#fffefa"; border.color: search.activeFocus ? "#859e87" : "#d4dccf" }
                    onTextEdited: dialog.filter()
                }
                CaseChoice {
                    id: categories
                    objectName: "regressionFilter"
                    Layout.fillWidth: false; Layout.preferredWidth: 161
                    allLabel: "全部照片"
                    enabled: dialog.done && !dialog.session.running
                    entries: [{key:"different", label:"判定变化"}, {key:"worse", label:"新增误报或漏报"},
                              {key:"new_fp", label:"新增误报"}, {key:"new_fn", label:"新增漏报"},
                              {key:"fixed", label:"消除误报或漏报"}, {key:"right_errors", label:"乙的全部错误"},
                              {key:"added", label:"新增提示"}, {key:"removed", label:"减少提示"},
                              {key:"excluded", label:"未配对"}, {key:"pending", label:"未运行"}]
                    onActivated: dialog.filter()
                }
                MiniButton {
                    objectName: "regressionReset"; quiet: true
                    enabled: !dialog.session.running && (!!search.text || categories.currentIndex !== 0)
                    text: "重置"; onClicked: { search.clear(); dialog.filter("") }
                }
            }
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true
                color: "#fffefa"; radius: 12; border.color: "#dce2d7"
                Rectangle {
                    x: 1; y: 1; width: parent.width - 2; height: 36; radius: 11; color: "#edf1e9"
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 12; color: parent.color }
                    RowLayout {
                        anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 16; spacing: 5
                        Note { Layout.preferredWidth: 36; text: "序号"; horizontalAlignment: Text.AlignHCenter }
                        Note { Layout.fillWidth: true; text: "原片  ·  " + list.count + " 张" }
                        ColumnTitle { Layout.preferredWidth: 95; text: "来源标注" }
                        ColumnTitle { text: "甲" }
                        ColumnTitle { text: "乙" }
                        ColumnTitle { Layout.preferredWidth: 86; text: "对照结果" }
                    }
                }
                ListView {
                    id: list
                    property bool follow: true
                    onMovementStarted: follow = false
                    objectName: "regressionRows"
                    anchors.fill: parent; anchors.topMargin: 37; anchors.bottomMargin: 5
                    anchors.leftMargin: 1; anchors.rightMargin: 1
                    clip: true; boundsBehavior: Flickable.StopAtBounds
                    model: dialog.session.rows
                    ScrollBar.vertical: ScrollBar {}
                    delegate: Rectangle {
                        id: line
                        required property var sample
                        width: ListView.view.width; height: dialog.dense ? 52 : 60
                        color: hover.hovered ? "#f2f5ec" : "transparent"
                        HoverHandler { id: hover }
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width - 28; x: 14; height: 1; color: "#eeeee6" }
                        RowLayout {
                            anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 16; spacing: 5
                            Note { Layout.preferredWidth: 36; text: line.sample.number; horizontalAlignment: Text.AlignHCenter }
                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 3
                                Note {
                                    Layout.fillWidth: true; text: line.sample.name; color: dialog.ink
                                    font.pixelSize: 13; elide: Text.ElideMiddle
                                }
                                Note { Layout.fillWidth: true; visible: !!text; text: line.sample.info }
                                HoverHandler { id: nameHover }
                                ToolTip.visible: nameHover.hovered
                                ToolTip.delay: 400
                                ToolTip.text: (controller.localData.temporary ? "临时模式 · 路径已隐藏" : line.sample.path)
                                              + (line.sample.info ? "\n" + line.sample.info : "")
                            }
                            Item {
                                Layout.preferredWidth: 95; Layout.preferredHeight: 33
                                CaseChoice {
                                    id: mark
                                    objectName: "regressionLabel" + line.sample.number
                                    anchors.fill: parent; visible: dialog.editable
                                    entries: [{key:"unknown", label:"未标注"},{key:"real", label:"真实"},{key:"fake", label:"生成"}]
                                    currentIndex: ["unknown","real","fake"].indexOf(line.sample.label)
                                    onActivated: index => dialog.session.setLabel(line.sample.number - 1, entries[index].key)
                                }
                                Note {
                                    anchors.centerIn: parent; visible: !mark.visible
                                    text: line.sample.conflict ? "冲突" : line.sample.labelText
                                    color: line.sample.conflict ? dialog.ochre : dialog.muted
                                }
                            }
                            Score { side: line.sample.left }
                            Score { side: line.sample.right }
                            ColumnTitle {
                                Layout.preferredWidth: 86; text: line.sample.verdict
                                font.pixelSize: 13; font.bold: line.sample.kind.startsWith("new")
                                color: line.sample.kind.startsWith("new") ? dialog.red
                                     : line.sample.kind === "excluded" || line.sample.kind.startsWith("both") ? dialog.ochre
                                     : line.sample.kind.startsWith("fixed") ? "#247052" : dialog.muted
                            }
                        }
                    }
                    Note {
                        anchors.centerIn: parent; visible: list.count === 0; font.pixelSize: 14
                        text: dialog.session.count ? "当前筛选下没有照片" : "从检测队列读取照片，或打开已保存的本机清单"
                    }
                }
            }
            Note {
                Layout.fillWidth: true
                    text: dialog.done ? "显示每张照片的最高模型分。叹号表示达到阈值，悬停可看完整读数和文件信息。"
                      : "已标注 " + dialog.session.labelled + " 张。未标注照片只比较提示变化，搜索不会改变评测范围。"
            }
        }
        Rectangle {
            Layout.preferredWidth: dialog.width < 1120 ? 340 : 382
            Layout.fillHeight: true
            color: "#f1f4ec"; radius: 14; border.color: "#dce3d5"
            ColumnLayout {
                anchors.fill: parent; anchors.margins: dialog.dense ? 14 : 18
                spacing: dialog.dense ? 8 : 12
                RowLayout {
                    Note { text: "模型对照"; color: dialog.ink; font.pixelSize: 17; font.bold: true; Layout.fillWidth: true }
                    MiniButton {
                        objectName: "regressionSwap"; text: "交换甲乙"; quiet: true
                        visible: dialog.editable
                        onClicked: dialog.session.select(dialog.session.right, dialog.session.left)
                    }
                    Note {
                        visible: !dialog.editable
                        text: dialog.session.evaluating ? "正在评测" : dialog.session.stopped ? "部分结果" : "整脸生成"
                    }
                }
                ModelChoice { first: true }
                ModelChoice { first: false }
                Rectangle { Layout.fillWidth: true; height: 1; color: "#d7e0d2" }
                ColumnLayout {
                    visible: !dialog.done
                    Layout.fillWidth: true; spacing: 13
                    Note {
                        Layout.fillWidth: true; font.bold: true; font.pixelSize: 15; color: dialog.ink
                        text: dialog.session.evaluating ? "正在逐张评测" : "同一批照片，分别使用原阈值"
                    }
                    Note {
                        Layout.fillWidth: true; wrapMode: Text.Wrap; lineHeight: 1.35; font.pixelSize: 13
                        text: "以甲为基准。两侧须定位到相同人脸，任一张脸达到阈值就记一次提示。无脸、重复和异常项单独列出。"
                    }
                    Note {
                        Layout.fillWidth: true; wrapMode: Text.Wrap; lineHeight: 1.35; font.pixelSize: 13
                        text: "真实照片有提示计误报，生成照片没有提示计漏报。请按已知来源标注，不能用检测结果反推标签。"
                    }
                }
                ColumnLayout {
                    visible: dialog.done; Layout.fillWidth: true
                    spacing: dialog.dense ? 6 : 11
                    Note {
                        Layout.fillWidth: true; font.bold: true; color: dialog.ink; font.pixelSize: 14
                        text: "共同有效 " + (dialog.stats.paired || 0)
                              + " 张   ·   有效标注 " + (dialog.stats.labelled || 0) + " 张"
                    }
                    Metric { name: "统计项"; heading: true; a: "甲 · 基准"; b: "乙 · 对照" }
                    Metric {
                        name: "阈值"
                        a: Number(dialog.session.thresholds[0] || 0).toFixed(4)
                        b: Number(dialog.session.thresholds[1] || 0).toFixed(4)
                    }
                    Metric {
                        name: "提示 / 有效"
                        a: dialog.fraction(dialog.stats.left?.alerts, dialog.stats.paired)
                        b: dialog.fraction(dialog.stats.right?.alerts, dialog.stats.paired)
                    }
                    Metric {
                        name: "误报 / 真实"
                        a: dialog.fraction(dialog.stats.left?.fp, dialog.stats.real)
                        b: dialog.fraction(dialog.stats.right?.fp, dialog.stats.real)
                    }
                    Metric {
                        name: "误报率"
                        a: dialog.rate(dialog.stats.left?.fp, dialog.stats.real)
                        b: dialog.rate(dialog.stats.right?.fp, dialog.stats.real)
                    }
                    Metric {
                        name: "漏报 / 生成"
                        a: dialog.fraction(dialog.stats.left?.fn, dialog.stats.fake)
                        b: dialog.fraction(dialog.stats.right?.fn, dialog.stats.fake)
                    }
                    Metric {
                        name: "漏报率"
                        a: dialog.rate(dialog.stats.left?.fn, dialog.stats.fake)
                        b: dialog.rate(dialog.stats.right?.fn, dialog.stats.fake)
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        MiniButton {
                            objectName: "regressionChanged"
                            Layout.fillWidth: true
                            text: "判定变化  " + ((dialog.stats.added || 0) + (dialog.stats.removed || 0))
                            onClicked: { search.clear(); dialog.filter("different") }
                        }
                        MiniButton {
                            objectName: "regressionWorse"
                            Layout.fillWidth: true
                            enabled: !!dialog.stats.labelled
                            text: "新增错误  " + ((dialog.stats.new_fp || 0) + (dialog.stats.new_fn || 0))
                            onClicked: { search.clear(); dialog.filter("worse") }
                        }
                    }
                }
                Item { Layout.fillHeight: true }
                Note {
                    Layout.fillWidth: true; wrapMode: Text.Wrap; lineHeight: 1.2
                    color: dialog.session.left === dialog.session.right || dialog.stats.conflict ? dialog.ochre : dialog.muted
                    text: dialog.session.left === dialog.session.right ? "请选择两个不同的已安装模型。"
                        : dialog.stats.conflict ? dialog.stats.conflict + " 组标注冲突，已排除其标注。横线表示没有可用分母。"
                        : dialog.done ? "乙新增提示 " + (dialog.stats.added || 0) + " 张，减少提示 " + (dialog.stats.removed || 0) + " 张。"
                              + (dialog.stats.real && dialog.stats.fake ? "新增误报 " + dialog.stats.new_fp + " 张，新增漏报 " + dialog.stats.new_fn + " 张。" : "没有对应标注时显示横线。")
                        : "不写入检测历史，不切换日常模型。保存清单会写入本机路径，请勿公开。"
                }
            }
        }
    }
    footer: Item {
        implicitHeight: dialog.dense ? 68 : 82
        Rectangle {
            x: 24; width: parent.width - 48; height: 2; color: "#e5e8df"
            Rectangle {
                visible: dialog.session.evaluating; color: dialog.ink; height: parent.height
                width: parent.width * dialog.session.processed / Math.max(dialog.session.count, 1)
            }
        }
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 24; anchors.rightMargin: 24; spacing: 10
            Note {
                Layout.fillWidth: true; font.pixelSize: 13; wrapMode: Text.Wrap; maximumLineCount: 2
                color: dialog.session.error ? dialog.red : dialog.muted
                text: dialog.session.notice || "支持本机静态照片。视频可在普通队列中检测。"
            }
            AppButton {
                objectName: "regressionBack"; text: "返回队列"; quiet: true; enabled: !dialog.session.running
                onClicked: dialog.accept()
            }
            AppButton {
                objectName: "regressionEdit"; text: "调整并重跑"; visible: dialog.done && !dialog.session.preparing; enabled: !dialog.session.running
                onClicked: dialog.request("edit")
            }
            AppButton {
                objectName: "regressionExport"; text: "导出结果"; primary: true
                visible: dialog.done && !dialog.session.preparing; enabled: !dialog.session.running && dialog.session.processed > 0
                onClicked: dialog.act("export")
            }
            AppButton {
                objectName: "regressionRun"
                text: "开始评测  ·  " + dialog.session.count + " 张"; primary: true
                visible: !dialog.done && !dialog.session.running
                enabled: dialog.editable && dialog.session.count > 0 && dialog.session.left !== dialog.session.right
                onClicked: dialog.session.start()
            }
            AppButton {
                objectName: "regressionStop"; text: dialog.session.stopping ? "正在停止" : dialog.session.preparing ? "停止核对" : "停止评测"
                visible: dialog.session.evaluating || dialog.session.preparing; enabled: !dialog.session.stopping
                onClicked: dialog.session.cancel()
            }
        }
    }
}
