pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: page
    objectName: "casePage"
    signal backRequested()
    signal openRequested(string recordId, string batchId, string noteId)
    readonly property var library: controller.cases
    readonly property var roundInfo: library.roundInfo
    readonly property var savedRound: library.savedRound
    readonly property bool resumable: !!savedRound.total
    readonly property bool reviewing: roundInfo.active
    readonly property var rows: reviewing ? roundInfo.rows : library.rows
    readonly property int pendingCount: rows.filter(r => r.status === "pending").length
    readonly property string roundSummary: "已核实 " + roundInfo.verified + " 条，依据不足 " + roundInfo.insufficient
        + " 条，保留待核实 " + roundInfo.pending + " 条，跳过 " + roundInfo.skipped + " 条。"
        + (roundInfo.unavailable ? "另有 " + roundInfo.unavailable + " 条已移除或状态有变。" : "")
    readonly property var choices: library.options
    readonly property var editor: editorHost.item
    readonly property bool dirty: !!editor?.dirty
    readonly property bool blindActive: blind.visible
    property var selectedRow: null
    readonly property string currentId: selectedRow?.id || ""
    readonly property bool stale: dirty && rows.find(row => row.id === currentId)?.revision !== selectedRow?.revision
    readonly property bool compact: height < 640
    readonly property int extraCount: [kind, stage, pool, permission].filter(f => !!f.key).length
    readonly property bool filtered: !!(query.text || status.key || task.key || issue.key || extraCount || sceneTag || family || problem || batchScope)
    property bool analyzing: false
    property bool matrix: false
    property string matrixAxis: "sceneTag"
    property string matrixUnit: "notes"
    property var problem: null
    property var batchScope: null
    property var sceneTag: null
    property var family: null
    property bool more: false
    property var pending: null
    property bool updating: false
    property string notice: ""
    property bool noticeError: false
    CaseBlind { id: blind }
    CaseRoundReport {
        id: report
        onLocateRequested: function(index, code) {
            const row = page.rows[index]
            if (row && row.code === code) page.selectRow(row)
            else {
                page.noticeError = true
                page.notice = "本轮清单已有变化，请重新打开报告。"
            }
        }
    }
    onVisibleChanged: if (!visible && blind.visible) blind.close()

    function proceed(callback) {
        if (discard.visible) return
        if (!page.dirty) { callback(); return }
        page.pending = callback
        discard.open()
    }
    function pick(row) {
        selectedRow = row || null
        if (editor) editor.load(selectedRow)
        const index = row ? rows.findIndex(r => r.id === row.id) : -1
        if (index >= 0) caseList.positionViewAtIndex(index, ListView.Contain)
    }
    function selectRow(row) {
        updating = true
        if (!reviewing || !row || library.positionRound(row.id)) pick(row)
        updating = false
    }
    function focusSearch() {
        if (!visible || blindActive || discard.visible) return
        if (reviewing) {
            noticeError = false
            notice = "连续复核保留开始时的范围。暂停返回后可以重新搜索。"
            return
        }
        if (dirty) {
            noticeError = true
            notice = "请先保存或还原修改，再搜索案例。"
            return
        }
        query.forceActiveFocus()
        query.selectAll()
    }
    function clearCriteria() {
        query.text = ""
        for (const picker of [status, issue, task, kind, stage, pool, permission]) picker.currentIndex = 0
        sceneTag = null
        family = null
        problem = null
        batchScope = null
        if (matrixAxis === "batch") matrixAxis = "sceneTag"
        more = false
    }
    // Called after changing the history store. Discard stale delegates and form values.
    function resetFilters() {
        updating = true
        pending = null
        if (discard.visible) discard.close()
        if (finish.visible) finish.close()
        if (report.visible) report.close()
        if (blind.visible) blind.close()
        pick(null)
        analyzing = false
        matrix = false
        matrixAxis = "sceneTag"
        matrixUnit = "notes"
        clearCriteria()
        library.resetView()
        notice = ""
        noticeError = false
        updating = false
    }
    function revealBatches(batches) {
        // The durable round stays available through Continue. Its scope is independent.
        const previous = reviewing
        resetFilters()
        library.refresh()
        batchScope = { ids: batches, label: "对比的两批" }
        filter()
        analyzing = true
        matrix = true
        matrixAxis = "batch"
        notice = previous ? "原复核进度已保留，可点「继续复核」返回原清单。" :
            "仅看甲、乙两批。点数字筛选，点左侧意见查看详情。"
    }
    function reveal(noteId) {
        if (reviewing) {
            updating = true
            library.refresh()
            const match = rows.find(row => noteId ? row.noteId === noteId : row.id === currentId)
            selectRow(match || rows.find(r => r.id === roundInfo.current) || rows[0])
            noticeError = false
            notice = noteId && !match ? "这条意见不在本轮剩余案例中，返回案例库后可查看。" : ""
            updating = false
            return
        }
        resetFilters()
        updating = true
        library.refresh()
        const match = noteId ? rows.find(row => row.noteId === noteId) : rows[0]
        pick(match || rows[0])
        if (noteId && !match) {
            notice = "未找到这条复核意见，已显示全部案例。"
            noticeError = true
        }
        updating = false
        Qt.callLater(function() {
            if (caseList.currentIndex >= 0) caseList.positionViewAtIndex(caseList.currentIndex, ListView.Contain)
        })
    }
    function filter() {
        if (updating || dirty) return
        updating = true
        notice = ""
        library.setFilters({query: query.text, status: status.key, issue: issue.key, task: task.key,
            kind: kind.key, stage: stage.key, pool: pool.key, permission: permission.key,
            sceneTag: sceneTag?.key || "", family: family?.key || "",
            problem: problem?.key || "", batchIds: batchScope?.selected ? [batchScope.selected] : batchScope?.ids || []})
        pick(rows.find(row => row.id === currentId) || rows[0])
        updating = false
    }
    function selectedKey(dimension) {
        if (dimension === "sceneTag") return sceneTag?.key || ""
        if (dimension === "family") return family?.key || ""
        if (dimension === "problem") return problem?.key || ""
        if (dimension === "batch") return batchScope?.selected || ""
        return ({status: status, task: task, issue: issue, kind: kind})[dimension]?.key || ""
    }
    function selectBatch(key) {
        const ids = batchScope.ids
        batchScope = { ids: ids, selected: key, label: !key ? "对比的两批" : key === ids[0] ? "仅甲批次" : "仅乙批次" }
    }
    function drillCell(axis, group, column) {
        if (updating || dirty) return
        const sameGroup = group.key && selectedKey(axis) === group.key
        const sameColumn = column && problem?.key === column.key
        const clear = (!group.key || sameGroup) && (!column || sameColumn)
        if (group.key) {
            if (axis === "task") task.choose(clear ? "" : group.key)
            else if (axis === "batch") selectBatch(clear ? "" : group.key)
            else sceneTag = clear ? null : {key: group.key, label: group.label}
        }
        if (column) problem = clear ? null : {key: column.key, label: column.label}
        filter()
        caseList.positionViewAtBeginning()
    }
    function drill(dimension, key, label) {
        if (updating || dirty) return
        const next = selectedKey(dimension) === key ? "" : key
        if (dimension === "sceneTag") sceneTag = next ? {key: next, label: label} : null
        else if (dimension === "family") family = next ? {key: next, label: label} : null
        else if (dimension === "problem") problem = null
        else if (dimension === "batchScope") {
            if (batchScope.selected) selectBatch("")
            else {
                batchScope = null
                if (matrixAxis === "batch") matrixAxis = "sceneTag"
            }
        }
        else {
            const picker = ({status: status, task: task, issue: issue, kind: kind})[dimension]
            if (!picker) return
            picker.choose(next)
            if (dimension === "kind" && next) more = true
        }
        filter()
    }
    function startRound(resume) {
        updating = true
        if (resume ? library.resumeRound() : library.startRound()) {
            analyzing = false
            pick(rows.find(r => r.id === roundInfo.current) || rows[0])
        }
        updating = false
    }
    function reloadRound() {
        updating = true
        library.refresh()
        if (library.readError) {
            updating = false
            return
        }
        library.pauseRound("")
        if (resumable) startRound(true)
        else {
            pick(rows[0])
            notice = "本轮已在其他窗口结束。"
            noticeError = false
        }
        updating = false
    }
    function leaveRound(pause) {
        updating = true
        const summary = roundSummary
        const key = currentId
        const ok = pause ? library.pauseRound(key) : library.endRound()
        if (ok) {
            pick(rows.find(row => row.id === key) || rows[0])
            noticeError = false
            notice = pause ? "本轮已暂停，还剩 " + savedRound.remaining + " 条。"
                + (controller.localData.temporary ? "退出临时模式后清空。" : "重新打开应用后可以继续。") : summary
        } else {
            noticeError = true
            notice = library.message
        }
        updating = false
    }
    function advance(fields) {
        const id = currentId
        const index = caseList.currentIndex
        const skip = fields === null
        updating = true
        const ok = skip ? library.skipRound(id) : library.save(id, fields, selectedRow.revision)
        if (ok) {
            const row = rows.find(r => r.id === id)
            pick(reviewing ? rows.find(r => r.id === roundInfo.current) || rows[0]
                           : row || rows[index] || rows[0])
            noticeError = false
            notice = reviewing ? (skip ? "已跳过，原意见未改动。" : library.message)
                               : row ? "" : "已保存。原案例不再符合当前筛选条件。"
        }
        if (editor) {
            editor.feedback = ok ? (currentId === id ? "已保存修改" : "") : library.message
            editor.error = library.error
        }
        updating = false
    }
    function browse(delta) {
        const row = rows[caseList.currentIndex + delta]
        if (row) proceed(function() { page.selectRow(row) })
    }
    Connections {
        target: page.library
        function onFeedbackChanged() {
            if (page.visible && !page.dirty) {
                page.noticeError = page.library.error
                page.notice = page.library.message
            }
        }
        function onChanged() {
            if (page.visible && !page.updating && !page.dirty && !page.library.roundConflict)
                page.pick(page.rows.find(r => r.id === page.currentId) || page.rows[0])
        }
    }
    AppDialog {
        id: finish
        objectName: "caseRoundEndDialog"
        width: 460; eyebrow: "连续复核"; title: "结束本轮复核？"
        confirmText: "结束本轮"; standardButtons: Dialog.Cancel | Dialog.Ok
        contentItem: Text {
            text: "还剩 " + page.rows.length + " 条未处理。结束后保留已保存的意见，清除本轮进度。需要稍后继续，请取消并选择「暂停并返回」。"
            color: "#355349"; font.pixelSize: 14; wrapMode: Text.Wrap; lineHeight: 1.4
        }
        onAccepted: page.leaveRound(false)
    }
    AppDialog {
        id: discard
        objectName: "caseDiscard"
        width: 440; eyebrow: "案例库"; title: "放弃尚未保存的修改？"
        confirmText: "放弃修改"; standardButtons: Dialog.Cancel | Dialog.Ok
        contentItem: Text {
            text: "可取消并继续编辑，保存后再离开。"
            color: "#355349"; font.pixelSize: 14; wrapMode: Text.Wrap
        }
        onAccepted: {
            const action = page.pending
            page.pending = null
            if (page.editor) page.editor.load(page.editor.record)
            if (action) action()
        }
        onRejected: page.pending = null
    }

    ColumnLayout {
        visible: !blind.visible
        anchors.fill: parent; spacing: page.compact ? 11 : 16
        RowLayout {
            Layout.fillWidth: true; spacing: 11
            ColumnLayout {
                Layout.fillWidth: true; spacing: 5
                Text { text: page.reviewing ? "连续复核" : "案例库"; color: "#294f42"; font.family: "SimSun"; font.pixelSize: 26; font.bold: true }
                Text {
                    objectName: "caseNotice"
                    Layout.fillWidth: true; elide: Text.ElideRight; textFormat: Text.PlainText
                    text: page.library.readError || (page.library.roundConflict ? "复核进度已在其他窗口更改或清除。请保留需要的草稿，再重新载入。" :
                          page.notice || (page.reviewing ? (controller.localData.temporary
                              ? "临时模式仅在本次使用中保留进度。"
                              : "本机自动保存进度，可暂停后继续。未保存的草稿不会保留。") :
                          page.resumable ? "上轮开始于 " + page.savedRound.started.slice(0,16).replace("T"," ")
                              + "，还剩 " + page.savedRound.remaining + " / " + page.savedRound.total + " 条。" :
                          page.analyzing ? "点图表筛选左侧案例，再点一条意见查看原批次。" :
                          "按人工复核意见整理问题，追溯到原检测批次和画面。"))
                    color: page.library.readError || page.library.roundConflict || (page.notice && page.noticeError) ? "#963d24" : "#536d60"; font.pixelSize: 13
                    ToolTip.visible: truncated && noteHover.hovered; ToolTip.text: text
                    HoverHandler { id: noteHover }
                }
            }
            AppButton {
                visible: !page.reviewing && !!page.library.readError
                text: "重新载入"; implicitHeight: 39; primary: true; enabled: !page.dirty
                onClicked: page.library.refresh()
            }
            AppButton {
                objectName: "caseRoundStart"; visible: !page.reviewing && !page.resumable && !page.library.readError
                implicitHeight: 39; text: "连续复核  ·  " + page.pendingCount
                enabled: page.pendingCount > 0 && !page.dirty && !controller.busy
                ToolTip.visible: hovered; ToolTip.delay: 400
                ToolTip.text: "逐条查看当前筛选中的待核实意见，保存或跳过后进入下一条。"
                onClicked: page.startRound(false)
            }
            AppButton {
                objectName: "caseRoundResume"; visible: page.resumable
                implicitHeight: 39; primary: true; enabled: !page.dirty && !controller.busy
                text: page.savedRound.remaining ? "继续复核  ·  " + page.savedRound.remaining : "查看上轮结果"
                ToolTip.visible: hovered; ToolTip.delay: 400
                ToolTip.text: "恢复上轮的范围和进度，不受当前筛选影响。结束上轮后可开始新一轮。"
                onClicked: page.startRound(true)
            }
            AppButton {
                objectName: "caseStatsToggle"; implicitHeight: 39
                visible: !page.reviewing
                text: page.analyzing ? "查看明细" : "统计分析"
                primary: page.analyzing; enabled: !page.dirty
                onClicked: {
                    if (page.analyzing && !page.currentId) page.pick(page.rows[0])
                    page.analyzing = !page.analyzing
                }
            }
            Item {
                visible: !page.reviewing
                implicitWidth: 135; implicitHeight: 39
                readonly property string criteria: "仅含当前筛选中已获评测许可、填好来源与同源组且无分组冲突的独立评测候选。每份原件只看一次。"
                AppButton {
                    objectName: "caseBlindStart"; anchors.fill: parent
                    text: "盲看复查  ·  " + page.library.blindCount
                    enabled: page.library.blindCount > 0 && !page.dirty && !controller.busy
                    Accessible.description: parent.criteria
                    onClicked: blind.begin()
                }
                HoverHandler { id: blindInfo }
                ToolTip.visible: blindInfo.hovered && !blind.visible
                ToolTip.delay: 400; ToolTip.text: criteria
            }
            AppButton {
                objectName: "caseExport"; text: "导出筛选清单"; implicitHeight: 39
                visible: !page.reviewing
                enabled: page.rows.length > 0 && !page.dirty
                ToolTip.visible: hovered; ToolTip.delay: 400
                ToolTip.text: "导出当前筛选的 " + page.rows.length + " 条 CSV 记录，不导出照片和视频。"
                onClicked: page.library.exportCsv()
            }
            AppButton {
                objectName: "caseRoundExport"; visible: page.reviewing && !page.library.roundConflict
                text: "本轮报告"; implicitHeight: 39; enabled: !page.dirty
                onClicked: if (page.library.prepareRoundReport()) report.open()
            }
            AppButton {
                objectName: "caseRoundFinish"; visible: page.reviewing && page.rows.length && !page.library.roundConflict
                text: "结束本轮"; implicitHeight: 39; enabled: !page.dirty
                onClicked: finish.open()
            }
            AppButton {
                objectName: "caseBack"; implicitHeight: 39; primary: !page.resumable
                text: page.library.roundConflict ? "重新载入" : !page.reviewing ? "返回"
                      : page.rows.length ? "暂停并返回" : "完成并返回"
                onClicked: page.proceed(function() {
                    if (page.library.roundConflict) page.reloadRound()
                    else if (page.reviewing) page.leaveRound(page.rows.length > 0)
                    else page.backRequested()
                })
            }
        }
        RowLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 16
            Rectangle {
                Layout.preferredWidth: Math.max(404, Math.min(488, page.width * .392))
                Layout.fillHeight: true; radius: 16; color: "#fcfbf7"; border.color: "#dfe2d6"
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: page.compact ? 14 : 17; spacing: page.compact ? 9 : 12
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 8; enabled: !page.dirty
                        visible: !page.reviewing
                        RowLayout {
                            Layout.fillWidth: true; spacing: 7
                            TextField {
                                id: query
                                objectName: "caseSearch"
                                Layout.fillWidth: true; Layout.preferredHeight: 37
                                placeholderText: "搜索编号、文件、场景或同源组"
                                color: "#294f42"; font.pixelSize: 13; placeholderTextColor: "#728073"
                                leftPadding: 12; rightPadding: 12; selectByMouse: true
                                onTextEdited: page.filter()
                                onAccepted: page.filter()
                                background: Rectangle { radius: 10; color: "#f8f9f3"; border.color: query.activeFocus ? "#44715d" : "#d4dcd0" }
                            }
                            AppButton {
                                objectName: "caseFilterMore"; implicitHeight: 36; implicitWidth: 100
                                text: (page.more ? "收起筛选" : "更多筛选") + (page.extraCount ? " · " + page.extraCount : "")
                                primary: page.more || page.extraCount > 0
                                onClicked: page.more = !page.more
                            }
                        }
                        GridLayout {
                            Layout.fillWidth: true; columns: 3; columnSpacing: 7; uniformCellWidths: true
                            CaseChoice { id: status; objectName: "caseFilterStatus"; allLabel: "全部状态"; entries: page.choices.status; onActivated: page.filter() }
                            CaseChoice { id: task; objectName: "caseFilterTask"; allLabel: "全部任务"; entries: page.choices.task; onActivated: page.filter() }
                            CaseChoice { id: issue; objectName: "caseFilterIssue"; allLabel: "全部问题"; entries: page.choices.issue; onActivated: page.filter() }
                        }
                        GridLayout {
                            visible: page.more; Layout.fillWidth: true
                            columns: 2; columnSpacing: 7; rowSpacing: 7; uniformCellWidths: true
                            CaseChoice { id: kind; objectName: "caseFilterKind"; allLabel: "全部媒体"; entries: page.choices.kind; onActivated: page.filter() }
                            CaseChoice { id: stage; objectName: "caseFilterStage"; allLabel: "全部进度"; entries: page.choices.stage; onActivated: page.filter() }
                            CaseChoice { id: pool; objectName: "caseFilterPool"; allLabel: "全部用途"; entries: page.choices.pool; onActivated: page.filter() }
                            CaseChoice { id: permission; objectName: "caseFilterPermission"; allLabel: "全部许可"; entries: page.choices.permission; onActivated: page.filter() }
                        }
                        RowLayout {
                            visible: !!(page.sceneTag || page.family || page.problem || page.batchScope)
                            Layout.fillWidth: true; spacing: 6
                            Repeater {
                                model: ["batchScope", "sceneTag", "family", "problem"]
                                delegate: Button {
                                    id: chip
                                    required property string modelData
                                    readonly property var choice: page[modelData]
                                    objectName: "caseChip_" + modelData
                                    visible: !!choice; Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: 30
                                    onClicked: page.drill(modelData, "", "")
                                    background: Rectangle { color: chip.hovered ? "#dce9da" : "#ebf1e6"; radius: 7 }
                                    contentItem: RowLayout {
                                        Text {
                                            Layout.fillWidth: true; elide: Text.ElideRight; font.pixelSize: 12; color: "#335e4c"
                                            textFormat: Text.PlainText
                                            text: (chip.modelData === "sceneTag" ? "场景  " : "") + (chip.choice?.label || "")
                                        }
                                        Text { text: "×"; font.pixelSize: 17; color: "#335e4c" }
                                    }
                                    ToolTip.visible: hovered && !!choice
                                    ToolTip.text: "移除筛选  " + (choice?.label || "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
                                }
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 9
                        visible: !page.reviewing
                        Text {
                            objectName: "caseSubtotal"
                            text: page.filtered ? "筛出 " + page.rows.length + " / " + page.library.total + " 条" : "共 " + page.library.total + " 条"
                            color: "#315542"; font.pixelSize: 13; font.bold: true
                        }
                        Text {
                            Layout.fillWidth: true; elide: Text.ElideRight
                            text: "待核实 " + page.pendingCount +
                                  "  ·  已核实 " + page.rows.filter(r => r.status === "verified").length +
                                  "  ·  依据不足 " + page.rows.filter(r => r.status === "insufficient").length
                            color: "#657768"; font.pixelSize: 12
                        }
                        AppButton {
                            objectName: "caseClearFilters"; text: "清除筛选"; quiet: true
                            implicitWidth: 75; implicitHeight: 27; enabled: !page.dirty && page.filtered
                            onClicked: { page.clearCriteria(); page.filter() }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 10; visible: page.reviewing
                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                objectName: "caseRoundRemaining"
                                Layout.fillWidth: true; color: "#294d3f"; font.pixelSize: 16; font.bold: true
                                text: "本轮剩余  " + page.rows.length + " / " + page.roundInfo.total
                            }
                            Text { text: "已跳过 " + page.roundInfo.skipped; color: "#886336"; font.pixelSize: 13 }
                        }
                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: 6; radius: 3; color: "#e2e8dd"
                            Rectangle {
                                height: parent.height; radius: 3; color: "#40785b"
                                width: page.reviewing ? parent.width * (1 - page.rows.length / page.roundInfo.total) : 0
                                Behavior on width { enabled: !controller.reducedMotion; NumberAnimation { duration: 150 } }
                            }
                        }
                        Text {
                            Layout.fillWidth: true; color: "#526e5e"; font.pixelSize: 13; wrapMode: Text.Wrap
                            text: "已核实 " + page.roundInfo.verified + "    依据不足 " + page.roundInfo.insufficient
                                + "    保留待核实 " + page.roundInfo.pending
                                + (page.roundInfo.unavailable ? "    已变更 " + page.roundInfo.unavailable : "")
                        }
                    }
                    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: "#dfe4d9" }
                    ListView {
                        id: caseList
                        objectName: "caseList"
                        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 5
                        model: page.rows; currentIndex: page.rows.findIndex(row => row.id === page.currentId)
                        boundsBehavior: Flickable.StopAtBounds
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                        keyNavigationEnabled: false; activeFocusOnTab: true
                        Keys.onUpPressed: page.browse(-1)
                        Keys.onDownPressed: page.browse(1)
                        Text {
                            anchors.centerIn: parent; width: parent.width - 24
                            visible: !caseList.count; wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter
                            text: page.reviewing ? "本轮清单已处理完毕" : page.library.total ? "没有匹配的案例，试试清除筛选。" : "暂无复核意见"
                            color: "#617769"; font.pixelSize: 14
                        }
                        delegate: ItemDelegate {
                            id: entry
                            required property var modelData
                            objectName: "caseRow"
                            readonly property bool selected: page.currentId === modelData.id
                            readonly property color statusColor: modelData.status === "verified" ? "#28614b"
                                : modelData.status === "pending" ? "#8b582b" : "#617164"
                            width: caseList.width - 10; height: page.compact ? 83 : 92
                            padding: 12; hoverEnabled: true
                            Accessible.name: modelData.code + " " + modelData.title + " " + modelData.statusLabel
                            onClicked: {
                                caseList.forceActiveFocus()
                                const target = modelData
                                if (!selected || page.analyzing) page.proceed(function() {
                                    page.selectRow(target)
                                    page.analyzing = false
                                })
                            }
                            background: Rectangle {
                                color: entry.selected ? "#e5eee2" : entry.hovered ? "#f0f3ec" : "transparent"
                                radius: 9; border.color: entry.visualFocus ? "#a28b5a" : entry.selected ? "#b9cfba" : "transparent"
                                Rectangle {
                                    x: 1; y: 11; width: 3; height: parent.height - 22; radius: 2
                                    visible: entry.selected; color: "#386850"
                                }
                            }
                            contentItem: ColumnLayout {
                                spacing: 4
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        Layout.fillWidth: true; elide: Text.ElideRight
                                        text: entry.modelData.issueLabel + "  ·  " + entry.modelData.taskLabel
                                        font.pixelSize: 14; font.bold: true; color: "#294d3f"
                                    }
                                    Text { text: entry.modelData.statusLabel; color: entry.statusColor; font.pixelSize: 12; font.bold: true }
                                }
                                Text {
                                    Layout.fillWidth: true; elide: Text.ElideMiddle; textFormat: Text.PlainText
                                    text: entry.modelData.fileName + "   ·   " + entry.modelData.title
                                    color: "#3b5547"; font.pixelSize: 12
                                }
                                Text {
                                    Layout.fillWidth: true; elide: Text.ElideRight; textFormat: Text.PlainText
                                    text: (page.batchScope?.ids.includes(entry.modelData.batchId)
                                              ? (entry.modelData.batchId === page.batchScope.ids[0] ? "甲   ·   " : "乙   ·   ") : "")
                                        + entry.modelData.code + "   ·   " + entry.modelData.stageLabel + "   ·   "
                                        + (entry.modelData.scene || entry.modelData.source || entry.modelData.time)
                                    color: "#627465"; font.pixelSize: 11
                                }
                            }
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                        }
                    }
                }
            }
            Loader {
                id: editorHost
                active: !!page.selectedRow; visible: active && !page.analyzing
                Layout.fillWidth: true; Layout.fillHeight: true
                sourceComponent: CaseEditor {
                    reviewing: page.reviewing
                    lastInRound: page.rows.length === 1
                    stale: page.stale || page.library.roundConflict
                    onSaveRequested: fields => page.advance(fields)
                    onSkipRequested: page.advance(null)
                    onReloadRequested: page.proceed(function() {
                        if (page.library.roundConflict) page.reloadRound()
                        else page.pick(page.rows.find(r => r.id === page.currentId) || page.rows[0])
                    })
                    onOriginRequested: page.proceed(function() {
                        const row = page.selectedRow
                        if (row) page.openRequested(row.recordId, row.batchId, row.noteId)
                    })
                }
            }
            Loader {
                active: page.analyzing; visible: active
                Layout.fillWidth: true; Layout.fillHeight: true
                sourceComponent: CaseStatistics { desk: page }
            }
            Rectangle {
                visible: !page.selectedRow && !page.analyzing
                Layout.fillWidth: true; Layout.fillHeight: true
                radius: 16; color: "#fcfbf7"; border.color: "#dfe2d6"
                Column {
                    anchors.centerIn: parent; width: parent.width - 72; spacing: 15
                    Text {
                        width: parent.width; font.family: "SimSun"; font.pixelSize: 22; font.bold: true
                        text: page.reviewing ? "本轮复核结束" : page.rows.length ? "选择一条复核意见" : page.library.total ? "没有符合条件的案例" : "从一条复核意见开始"
                        horizontalAlignment: Text.AlignHCenter; color: "#2f5444"
                    }
                    Text {
                        width: parent.width; wrapMode: Text.Wrap; lineHeight: 1.5
                        objectName: "caseRoundSummary"
                        text: page.reviewing ? page.roundSummary + "\n可先导出「本轮报告」。完成并返回后会清除本轮进度。" :
                              page.rows.length ? "从左侧清单选取案例，或打开统计分析。" :
                              page.library.total ? "换个关键词，或放宽左侧的筛选条件。" :
                              "检测后进入「人工复核」，选择人脸记录意见，或标出漏检位置。保存后就能在这里整理依据和来源。"
                        horizontalAlignment: Text.AlignHCenter; color: "#586e62"; font.pixelSize: 14
                    }
                    AppButton {
                        objectName: "caseRevisitSkipped"
                        anchors.horizontalCenter: parent.horizontalCenter
                        visible: page.reviewing && page.roundInfo.skipped > 0
                        text: "再看跳过的意见"; primary: true
                        onClicked: {
                            page.updating = true
                            if (page.library.revisitSkipped()) page.pick(page.rows[0])
                            page.updating = false
                        }
                    }
                }
            }
        }
    }
}
