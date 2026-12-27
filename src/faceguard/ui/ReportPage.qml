pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: page
    objectName: "reportPage"
    signal backRequested()
    signal caseRequested(string noteId)
    readonly property var report: controller.report
    readonly property var doc: report.document
    readonly property bool compact: height < 650
    property bool viewingNotes: false
    property bool viewingEvidence: false
    property int originDetail: -1
    property bool flagged: false
    property string expanded: ""
    property string feedback: ""
    property var pictures: []
    readonly property var rows: viewingNotes ? (doc.notes || []) :
        (doc.entries || []).filter(e => !flagged || e.tone === "alert")
    readonly property int alerts: (doc.entries || []).filter(e => e.tone === "alert").length

    function pigment(tone) {
        return ({alert:"#a0442e",normal:"#386957",muted:"#7f6947",skipped:"#a37732",empty:"#aab7aa"})[tone] || "#54685e"
    }
    function restart(detail = -1) {
        originDetail = detail
        viewingEvidence = false
        viewingNotes = false
        flagged = false
        expanded = ""
        pictures = []
        options.reset()
        refresh()
        groups.positionViewAtBeginning()
    }
    function refresh() {
        const visible = (doc.entries || []).concat(doc.notes || [])
        pictures = pictures.filter(id => visible.some(e => e.id === id && e.canAttach))
        if (viewingNotes && !doc.notes.length) viewingNotes = false
        feedback = ""
    }
    function toggle(id) {
        feedback = ""
        if (pictures.includes(id)) pictures = pictures.filter(c => c !== id)
        else if (pictures.length < 6) {
            pictures = pictures.concat([id])
            if (id.startsWith("R")) options.includeNotes = true
        } else feedback = "最多附 6 张图。请先取消一张已选配图。"
    }
    function locate(item) {
        let ok = item.noteId ? controller.review.focusNote(item.noteId) :
            item.frame >= 0 ? controller.review.selectReviewFrame(item.frame, item.detail) :
            controller.review.enter(item.detail)
        if (!ok) feedback = controller.review.message || "无法返回这个位置。"
    }
    function showEvidence(record) {
        const points = report.evidencePoints
        const fromResults = !record && originDetail >= 0
        const detail = record ? record.detail : fromResults ? originDetail : controller.review.selectedDetailIndex
        const frame = record ? record.frame : controller.review.reviewFrame
        let index = points.findIndex(p => (fromResults || p.frame === frame) &&
            (detail >= 0 ? p.members.includes(detail) : !p.members.length))
        const selected = index >= 0 ? detail : -1
        if (index < 0) index = points.findIndex(p => p.tone === "alert")
        if (index < 0) index = 0
        feedback = ""
        if (report.selectEvidence(index, selected))
            viewingEvidence = true
    }
    onViewingEvidenceChanged: if (!viewingEvidence) report.closeEvidence()
    Connections {
        target: page.report
        function onPreviewReady() { preview.open() }
    }
    ReportPreview { id: preview }
    onVisibleChanged: if (!visible) {
        if (preview.visible) preview.close()
        viewingEvidence = false
    }
    ColumnLayout {
        anchors.fill: parent; spacing: page.compact ? 10 : 15
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            ColumnLayout {
                Layout.fillWidth: true; spacing: 5
                RowLayout {
                    spacing: 16
                    Text { text: page.viewingEvidence ? "证据图谱" : "检测报告"; color: "#244e40"; font.family: "SimSun"; font.bold: true; font.pixelSize: 26 }
                    Text { text: page.doc.coverage || ""; color: "#426656"; font.pixelSize: 14; Layout.fillWidth: true; elide: Text.ElideRight }
                }
                Text {
                    text: controller.fileName + "    ·    " + (page.doc.detected || "") + "    ·    批次 " + (page.doc.batch || "")
                    textFormat: Text.PlainText; color: "#5b7064"; font.pixelSize: 12; Layout.fillWidth: true; elide: Text.ElideMiddle
                }
            }
            AppButton {
                objectName: "reportEvidence"; implicitHeight: 39; enabled: !page.report.busy
                text: page.viewingEvidence ? "汇总与导出" : "证据图谱"
                primary: !page.viewingEvidence
                onClicked: {
                    if (page.viewingEvidence) page.viewingEvidence = false
                    else page.showEvidence(null)
                }
            }
            AppButton { objectName: "reportBack"; text: "返回"; enabled: !page.report.busy; implicitHeight: 39; onClicked: page.backRequested() }
        }
        ReportEvidence {
            visible: page.viewingEvidence
            desk: page; Layout.fillWidth: true; Layout.fillHeight: true
        }
        RowLayout {
            visible: !page.viewingEvidence
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 16
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true
                radius: 16; color: "#fcfbf7"; border.color: "#dce1d7"; enabled: !page.report.busy
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: page.compact ? 16 : 21; spacing: page.compact ? 10 : 14
                    RowLayout {
                        Layout.fillWidth: true; spacing: 12
                        Repeater {
                            model: page.doc.conclusions || []
                            delegate: Rectangle {
                                id: verdict
                                required property var modelData
                                Layout.fillWidth: true; Layout.preferredWidth: 1
                                Layout.preferredHeight: page.compact ? 88 : 98
                                radius: 10
                                color: modelData.tone === "alert" ? "#f9eee6" : modelData.tone === "normal" ? "#eaf1e9" : "#f0efe6"
                                Column {
                                    anchors.left: parent.left; anchors.right: parent.right; anchors.margins: 15
                                    anchors.verticalCenter: parent.verticalCenter; spacing: 5
                                    Text { text: verdict.modelData.title; color: "#496457"; font.pixelSize: 13 }
                                    Text {
                                        width: parent.width; wrapMode: Text.Wrap; font.pixelSize: 17; font.bold: true
                                        text: verdict.modelData.text.split(" · ")[0]
                                        color: page.pigment(verdict.modelData.tone)
                                    }
                                    Text {
                                        visible: !!text; font.pixelSize: 12; color: "#536c60"
                                        text: verdict.modelData.text.split(" · ").slice(1).join(" · ")
                                    }
                                }
                            }
                        }
                    }
                    RowLayout {
                        spacing: 12; Layout.fillWidth: true
                        Text { text: page.doc.media === "视频" ? "采样点分布" : "人脸分布"; font.bold: true; color: "#294f42"; font.pixelSize: 14 }
                        Item { Layout.fillWidth: true }
                        Repeater {
                            model: [{key:"alert",label:"需复核"},{key:"normal",label:"未提示"},{key:"skipped",label:"未分类"},{key:"empty",label:"无脸"}]
                            delegate: Row {
                                id: legend
                                required property var modelData
                                readonly property int count: (page.doc.distribution || []).filter(t => t === modelData.key).length
                                visible: count > 0; spacing: 5
                                Rectangle { width: 8; height: 8; radius: 2; anchors.verticalCenter: parent.verticalCenter; color: page.pigment(legend.modelData.key) }
                                Text { text: legend.modelData.label + " " + legend.count; font.pixelSize: 12; color: "#435e51" }
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: (page.doc.distribution || []).length > 80 ? 1 : 3
                        visible: (page.doc.distribution || []).length > 0
                        Repeater {
                            model: page.doc.distribution || []
                            delegate: Rectangle {
                                id: point
                                objectName: "reportPoint"
                                required property string modelData
                                required property int index
                                readonly property var target: page.doc.anchors[index]
                                Layout.fillWidth: true; Layout.preferredWidth: 1; Layout.preferredHeight: 22; radius: 3
                                color: page.pigment(modelData); border.width: hit.containsMouse ? 2 : 0; border.color: "#b99142"
                                Text {
                                    visible: point.width >= 60
                                    anchors.centerIn: parent; text: point.target?.label || ""
                                    font.pixelSize: 11; color: point.modelData === "empty" ? "#27483b" : "#ffffff"
                                }
                                ToolTip.visible: hit.containsMouse
                                ToolTip.text: (target?.label || "") + "   点击定位"
                                MouseArea { id: hit; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: page.locate(point.target) }
                            }
                        }
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12; color: "#5f7266"
                        text: page.doc.media === "视频" ? "色条按采样顺序排列。点色条查看原帧，未采样位置仍可能有遗漏。" :
                              "点编号返回原位置。两项分数独立，未检出不代表文件真实。"
                    }
                    Rectangle { Layout.fillWidth: true; height: 1; color: "#dfe4d9" }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        AppButton {
                            objectName: "reportItems"; text: "检测明细  " + (page.doc.entries || []).length
                            implicitHeight: 34; primary: !page.viewingNotes; quiet: !primary
                            onClicked: page.viewingNotes = false
                        }
                        AppButton {
                            objectName: "reportNotes"; text: "复核记录  " + (page.doc.notes || []).length
                            implicitHeight: 34; primary: page.viewingNotes; quiet: !primary
                            onClicked: page.viewingNotes = true
                        }
                        Item { Layout.fillWidth: true }
                        AppSwitch {
                            objectName: "reportAlerts"; text: "只看需复核"; visible: !page.viewingNotes
                            implicitHeight: 32; checked: page.flagged; enabled: page.alerts > 0
                            onClicked: page.flagged = checked
                            ToolTip.visible: hovered; ToolTip.text: "只筛选当前清单，导出保留全部检测结果"
                        }
                    }
                    ListView {
                        id: groups; objectName: "reportRows"
                        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 7
                        boundsBehavior: Flickable.StopAtBounds; model: page.rows
                        ScrollBar.vertical: ScrollBar { }
                        Text {
                            visible: !groups.count; width: parent.width - 24; wrapMode: Text.Wrap; anchors.centerIn: parent
                            text: page.viewingNotes ? "暂无复核记录。可在人工复核中记录意见、补标或补采。" :
                                  "没有可分析的目标。可回到人工复核，框选疑似漏掉的人脸。"
                            horizontalAlignment: Text.AlignHCenter; font.pixelSize: 14; color: "#536d60"
                        }
                        delegate: Rectangle {
                            id: record
                            required property var modelData
                            readonly property bool expanded: page.expanded === modelData.id
                            readonly property bool chosen: page.pictures.includes(modelData.id)
                            width: groups.width - 10; height: contents.implicitHeight + 20; radius: 9
                            color: expanded ? "#edf3ea" : "#f5f5ee"; border.color: expanded ? "#b3c4ae" : "#e7e9df"
                            ColumnLayout {
                                id: contents
                                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                                anchors.margins: 10; spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 7
                                    Button {
                                        id: openRow; objectName: "reportRow"
                                        Layout.fillWidth: true; implicitHeight: 48; hoverEnabled: true
                                        onClicked: page.expanded = record.expanded ? "" : record.modelData.id
                                        background: Rectangle { color: openRow.hovered ? "#e7ede2" : "transparent"; radius: 6; border.width: openRow.visualFocus ? 1 : 0; border.color: "#a8894c" }
                                        contentItem: RowLayout {
                                            spacing: 10
                                            Text { text: record.modelData.id; color: page.pigment(record.modelData.tone); font.pixelSize: 14; font.bold: true }
                                            ColumnLayout {
                                                Layout.fillWidth: true; spacing: 3
                                                Text { text: record.modelData.title; Layout.fillWidth: true; font.pixelSize: 14; color: "#294f42"; font.bold: true; elide: Text.ElideRight }
                                                Text { text: record.modelData.summary; Layout.fillWidth: true; font.pixelSize: 12; color: page.pigment(record.modelData.tone); elide: Text.ElideRight }
                                            }
                                            Text { text: record.expanded ? "收起" : "展开"; color: "#536d60"; font.pixelSize: 12 }
                                        }
                                    }
                                    AppButton {
                                        objectName: "reportRowEvidence"
                                        visible: !record.modelData.noteId
                                        text: "看依据"; implicitWidth: 72; implicitHeight: 33
                                        onClicked: page.showEvidence(record.modelData)
                                    }
                                    AppButton {
                                        objectName: "reportIllustrate"
                                        visible: options.pdf && record.modelData.canAttach
                                        implicitWidth: 74; implicitHeight: 33; primary: record.chosen
                                        text: record.chosen ? "已附图" : "附图"
                                        onClicked: page.toggle(record.modelData.id)
                                        ToolTip.visible: hovered && !record.chosen; ToolTip.delay: 700
                                        ToolTip.text: "附上此位置的画面，片段采用组内首帧"
                                    }
                                    AppButton {
                                        objectName: "reportLocate"; text: "定位"; implicitWidth: 60; implicitHeight: 33
                                        onClicked: page.locate(record.modelData)
                                    }
                                }
                                ColumnLayout {
                                    visible: record.expanded; Layout.fillWidth: true; spacing: 7
                                    Text {
                                        Layout.fillWidth: true; text: record.modelData.lines.join("\n")
                                        textFormat: Text.PlainText; wrapMode: Text.Wrap; color: "#435e51"; font.pixelSize: 13; lineHeight: 1.45
                                    }
                                    AppButton {
                                        objectName: "reportCase"; text: "在案例库中整理"; visible: !!record.modelData.noteId; implicitHeight: 34
                                        onClicked: page.caseRequested(record.modelData.noteId)
                                    }
                                }
                            }
                        }
                    }
                }
            }
            ReportOptions {
                id: options
                Layout.preferredWidth: page.width < 1150 ? 348 : 365; Layout.fillHeight: true
                desk: page
            }
        }
    }
}
