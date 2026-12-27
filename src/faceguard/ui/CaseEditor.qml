pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: editor
    objectName: "caseEditor"
    radius: 16; color: "#fcfbf7"; border.color: "#dfe2d6"
    property var record: null
    property string feedback: ""
    property bool error: false
    property bool reviewing: false
    property bool lastInRound: false
    property bool stale: false
    readonly property bool covered: !!Overlay.overlay?.visible
    readonly property var options: controller.cases.options
    readonly property bool compact: height < 600
    readonly property bool dirty: !!record && (issue.key !== record.issue || status.key !== record.status
        || stage.key !== record.stage || pool.key !== record.pool || source.text !== record.source
        || origin.text !== record.group || scene.text !== record.scene || reason.text !== record.reason
        || evaluation.checked !== record.allowEval || training.checked !== record.allowTrain)
    readonly property string validation: stale ? "意见已变更或移除，请重新载入" : reason.length > 500 ? "依据最多填写 500 字"
        : status.key === "verified" && !reason.text.trim() ? "请先填写核实依据" : ""
    signal saveRequested(var fields)
    signal skipRequested()
    signal reloadRequested()
    signal originRequested()

    function load(row) {
        record = row
        feedback = ""
        if (!row) return
        issue.choose(row.issue)
        status.choose(row.status)
        stage.choose(row.stage)
        pool.choose(row.pool)
        source.text = row.source
        origin.text = row.group
        scene.text = row.scene
        reason.text = row.reason
        evaluation.checked = row.allowEval
        training.checked = row.allowTrain
        for (const field of [source, origin, scene, reason]) field.cursorPosition = 0
        scroll.contentItem.contentY = 0
    }
    function submit() {
        if (!record || !dirty || validation) return
        saveRequested({issue: issue.key, status: status.key, stage: stage.key, pool: pool.key,
            source: source.text, group: origin.text, scene: scene.text, reason: reason.text,
            allowEval: evaluation.checked, allowTrain: training.checked})
    }
    function showField(field) {
        if (!visible || !field.activeFocus) return
        const y = field.mapToItem(form, 0, 0).y
        const view = scroll.contentItem
        if (y < view.contentY) view.contentY = Math.max(0, y - 24)
        else if (y + field.height > view.contentY + view.height)
            view.contentY = Math.min(view.contentHeight - view.height, y + field.height - view.height + 8)
    }
    onDirtyChanged: if (dirty) feedback = ""
    onReviewingChanged: if (evidence) evidence.expanded = false
    Shortcut {
        enabled: editor.visible && editor.dirty && !editor.covered
        sequences: editor.reviewing ? ["Ctrl+S", "Ctrl+Return", "Ctrl+Enter"] : ["Ctrl+S"]
        autoRepeat: false
        onActivated: editor.submit()
    }

    component Caption: Text {
        color: "#496555"; font.pixelSize: 13; font.bold: true
        Layout.fillWidth: true; elide: Text.ElideRight
    }
    component Entry: TextField {
        Layout.fillWidth: true; Layout.preferredWidth: 140; Layout.preferredHeight: 35
        leftPadding: 11; rightPadding: 10; selectByMouse: true
        color: "#23483b"; placeholderTextColor: "#738174"; font.pixelSize: 13
        background: Rectangle {
            radius: 9; color: "#f9faf4"
            border.color: parent.activeFocus ? "#49765e" : "#d4dcd0"
        }
        onActiveFocusChanged: editor.showField(this)
    }
    ColumnLayout {
        visible: !!editor.record
        anchors.fill: parent; anchors.margins: editor.compact ? 14 : 19
        spacing: editor.compact ? 9 : 13
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            ColumnLayout {
                Layout.fillWidth: true; spacing: 5
                RowLayout {
                    Layout.fillWidth: true; spacing: 9
                    Text { text: editor.record?.code || ""; color: "#8a6835"; font.pixelSize: editor.compact ? 12 : 13; font.bold: true }
                    Text {
                        Layout.fillWidth: true; elide: Text.ElideMiddle; textFormat: Text.PlainText
                        text: editor.record ? "原意见  " + editor.record.title : ""
                        color: "#234d40"; font.pixelSize: editor.compact ? 15 : 17; font.bold: true
                        ToolTip.visible: truncated && headingHover.hovered; ToolTip.text: text
                        HoverHandler { id: headingHover }
                    }
                }
                Text {
                    Layout.fillWidth: true; textFormat: Text.PlainText; elide: Text.ElideMiddle
                    text: !editor.record ? "" : editor.record.fileName + "   ·   第 " + editor.record.batchNo
                        + " 批   ·   " + editor.record.taskLabel + "   ·   " + editor.record.time
                    font.pixelSize: 12; color: "#596e61"
                }
            }
            AppButton {
                objectName: "caseOpen"; implicitWidth: 108; implicitHeight: 36
                text: "查看原位置 ↗"; enabled: !controller.busy
                onClicked: editor.originRequested()
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: "#dfe4d9" }
        ScrollView {
            id: scroll
            objectName: "caseEditorScroll"
            Layout.fillHeight: true; Layout.fillWidth: true
            contentWidth: availableWidth; clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical.policy: ScrollBar.AsNeeded
            ColumnLayout {
                id: form
                width: scroll.availableWidth - 13
                spacing: editor.compact ? 7 : 13
                CaseEvidence {
                    id: evidence
                    caseId: editor.record?.id || ""
                    // Keep the evidence field accessible alongside the picture on a small display.
                    maximumHeight: Math.max(128, scroll.availableHeight - reasonBox.height - (editor.compact ? 138 : 155))
                }
                GridLayout {
                    Layout.fillWidth: true; columns: 3; rowSpacing: 5; columnSpacing: 12
                    uniformCellWidths: true
                    Caption { text: "问题标签" }
                    Caption { text: "核实状态" }
                    Caption { text: "处理进度" }
                    CaseChoice { id: issue; objectName: "caseIssue"; entries: editor.options.issue; Accessible.name: "问题标签"; onActiveFocusChanged: editor.showField(this) }
                    CaseChoice { id: status; objectName: "caseStatus"; entries: editor.options.status; Accessible.name: "核实状态"; onActiveFocusChanged: editor.showField(this) }
                    CaseChoice { id: stage; objectName: "caseStage"; entries: editor.options.stage; Accessible.name: "处理进度"; onActiveFocusChanged: editor.showField(this) }
                }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 5
                    RowLayout {
                        Layout.fillWidth: true
                        Caption { text: status.key === "verified" ? "核实依据（必填）" : "核实依据或备注" }
                        Text { text: reason.length + " / 500"; font.pixelSize: 12; color: reason.length > 500 ? "#943f25" : "#607264" }
                    }
                    ScrollView {
                        id: reasonBox
                        Layout.fillWidth: true; Layout.preferredHeight: editor.compact ? 78 : Math.min(132, editor.height * .16)
                        clip: true; ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                        ScrollBar.vertical.active: true
                        background: Rectangle {
                            radius: 9; color: "#f9faf4"; border.color: reason.activeFocus ? "#49765e" : "#d4dcd0"
                        }
                        TextArea {
                            id: reason; objectName: "caseReason"
                            padding: 10; rightPadding: 18; font.pixelSize: 14; selectByMouse: true
                            wrapMode: TextEdit.Wrap; textFormat: TextEdit.PlainText
                            placeholderText: "记录原片对照、制作过程或可核查的编辑记录。"
                            color: "#23483b"; placeholderTextColor: "#738174"
                            onActiveFocusChanged: if (activeFocus) editor.showField(reasonBox)
                        }
                    }
                }
                GridLayout {
                    columns: 2; Layout.fillWidth: true; rowSpacing: 5; columnSpacing: 12
                    uniformCellWidths: true
                    Caption { text: "来源与抽样方式" }
                    Caption { text: "同源组" }
                    Entry { id: source; objectName: "caseSource"; maximumLength: 120; placeholderText: "如原相机、转发截图"; Accessible.name: "来源与抽样方式" }
                    Entry { id: origin; objectName: "caseGroup"; maximumLength: 80; placeholderText: "同一原片的不同版本共用一个编号"; Accessible.name: "同源组" }
                }
                ColumnLayout {
                    spacing: 5; Layout.fillWidth: true
                    Caption { text: "场景标签" }
                    Entry { id: scene; objectName: "caseScene"; maximumLength: 120; placeholderText: "如小脸、侧脸、遮挡、聊天压缩，用顿号分隔"; Accessible.name: "场景标签" }
                }
                GridLayout {
                    columns: 3; Layout.fillWidth: true; rowSpacing: 4; columnSpacing: 15
                    Caption { text: "案例用途" }
                    Caption { text: "已取得素材使用许可"; Layout.columnSpan: 2 }
                    CaseChoice {
                        id: pool; objectName: "casePool"; entries: editor.options.pool
                        Layout.maximumWidth: 235; Accessible.name: "案例用途"
                        onActiveFocusChanged: editor.showField(this)
                    }
                    AppSwitch { id: evaluation; objectName: "caseAllowEval"; text: "用于评测"; Layout.preferredHeight: 35; onActiveFocusChanged: editor.showField(this) }
                    AppSwitch { id: training; objectName: "caseAllowTrain"; text: "用于训练"; Layout.preferredHeight: 35; onActiveFocusChanged: editor.showField(this) }
                }
                Text {
                    visible: !editor.record?.warning
                    Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12; color: "#596d60"
                    text: pool.key === "candidate" ? "评测候选需另行盲标。两项许可分别记录，保存后不会自动使用素材。"
                        : "仅在获得相应用途许可后开启。保存只更新本机记录，不复制或上传原片。"
                }
                Text {
                    objectName: "caseWarning"
                    Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12; color: "#8a5324"
                    visible: !!text; text: editor.record?.warning || ""
                }
                Text {
                    objectName: "caseSecondOpinion"
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 13; color: "#335747"; lineHeight: 1.3
                    visible: !!editor.record?.secondOpinion
                    text: visible ? "盲看意见    " + editor.record.secondOpinion +
                                    (editor.record.secondReason ? "\n" + editor.record.secondReason : "") : ""
                }
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: "#dfe4d9" }
        RowLayout {
            Layout.fillWidth: true; spacing: 9
            Text {
                objectName: "caseFeedback"
                Layout.fillWidth: true; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
                font.pixelSize: 12; textFormat: Text.PlainText
                color: (editor.feedback && editor.error) || editor.validation ? "#983d24" : "#4d675a"
                text: (editor.stale ? editor.validation : editor.feedback || editor.validation) || (editor.reviewing
                    ? editor.dirty ? "Ctrl + Enter 保存" : "跳过不会更改记录"
                    : editor.dirty ? "修改尚未保存" : "核实状态与依据同步到原复核记录。")
            }
            AppButton {
                objectName: "caseReset"; enabled: editor.dirty
                text: editor.stale ? "重新载入" : "还原"
                implicitWidth: editor.stale ? 84 : 65; implicitHeight: 36; quiet: true
                onClicked: editor.stale ? editor.reloadRequested() : editor.load(editor.record)
            }
            AppButton {
                objectName: "caseSkip"; visible: editor.reviewing; enabled: !editor.dirty && !editor.stale
                text: "跳过"; implicitWidth: 72; implicitHeight: 38
                onClicked: editor.skipRequested()
            }
            AppButton {
                objectName: "caseSave"; primary: true; implicitHeight: 38; implicitWidth: editor.reviewing ? 128 : 104
                text: !editor.reviewing ? "保存修改" : editor.lastInRound ? "保存并完成" : "保存并下一条"
                enabled: editor.dirty && !editor.validation
                onClicked: editor.submit()
            }
        }
    }
}
