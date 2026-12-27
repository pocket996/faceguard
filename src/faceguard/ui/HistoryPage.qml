import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: page
    objectName: "historyPage"
    signal backRequested()
    signal fileOpened()
    signal reviewOpened()
    signal casesRequested(var batches)
    readonly property var library: controller.library
    readonly property bool compact: width < 1150
    property string query: ""
    property string kindFilter: "all"
    property string reviewFilter: "all"
    property bool onlyFavorites: false
    property string categoryFilter: ""
    property string feedback: ""
    readonly property var rows: library.rows
    readonly property var filters: ({query, kind: kindFilter, review: reviewFilter, favorite: onlyFavorites, category: categoryFilter})
    onFiltersChanged: if (library) library.setFilters(filters)
    function focusSearch() { search.forceActiveFocus(); search.selectAll() }
    function resetFilters() {
        query = ""
        kindFilter = reviewFilter = "all"
        categoryFilter = feedback = ""
        onlyFavorites = false
        category.currentIndex = 0
        for (const dialog of [comparison, organize, deleteDialog, clearDialog]) dialog.close()
        organize.forget()
        deleteDialog.recordId = deleteDialog.filename = ""
        library.reset()
        list.positionViewAtBeginning()
    }
    Connections {
        target: page.library
        function onCategoriesChanged() {
            if (page.categoryFilter && !page.library.categories.some(c => c.key === page.categoryFilter))
                page.categoryFilter = ""
            Qt.callLater(function() { category.choose(page.categoryFilter) })
        }
    }
    readonly property var reviewLabels: ({pending:"待核实", verified:"已核实", insufficient:"依据不足"})
    function matchingNotes(row) {
        return (row.reviews || []).filter(function(note) {
            return page.reviewFilter === "all" || note.status === page.reviewFilter
        })
    }
    function openRecord(row, noteId) {
        if (controller.busy) return
        feedback = ""
        if (row.batch_id) {
            if (controller.reopenBatch(row.id, row.batch_id, noteId)) page.reviewOpened()
        } else if (controller.reopenRecord(row.id)) page.fileOpened()
    }
    ColumnLayout {
        anchors.fill: parent; spacing: 16
        RowLayout {
            Layout.fillWidth: true
            Column { spacing: 7
                Text { text: "历史记录"; color: "#355349"; font.family: "SimSun"; font.pixelSize: 28 }
                Text { text: (controller.localData.temporary ? "临时模式 · " : "") + page.rows.length + " 条记录 · 勾选两个已完成批次，可对照保存的结果。"; color: "#536d60"; font.pixelSize: 13 }
            }
            Item { Layout.fillWidth: true }
            AppButton {
                objectName: "historyClearSelection"; text: "取消勾选"; quiet: true
                visible: page.library.selected.length > 0
                onClicked: page.library.clearSelection()
            }
            AppButton {
                objectName: "historyCompare"; text: "对比批次  " + page.library.selected.length + " / 2"
                primary: enabled; enabled: page.library.selected.length === 2
                onClicked: if (page.library.compare()) comparison.open()
            }
            AppButton { objectName: "clearHistory"; text: "清空历史"; enabled: !controller.busy && controller.historyCount > 0; onClicked: clearDialog.open() }
            AppButton { text: "返回工作台 ↗"; primary: true; onClicked: page.backRequested() }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 6
            TextField {
                id: search
                objectName: "historySearch"
                Layout.fillWidth: true; Layout.minimumWidth: 180; implicitHeight: 42
                placeholderText: "文件名、批次、分类或意见"; text: page.query
                leftPadding: 14; color: "#294f42"; font.pixelSize: 13
                onTextEdited: page.query = text
                background: Rectangle { color: "#fcfbf7"; radius: 10; border.color: parent.activeFocus ? "#668977" : "#d9ddd1" }
            }
            CaseChoice {
                id: category; objectName: "historyCategoryFilter"
                entries: page.library.categories; allLabel: "全部分类"
                Layout.fillWidth: false; Layout.preferredWidth: page.compact ? 118 : 155; Layout.preferredHeight: 40
                onActivated: page.categoryFilter = key
            }
            AppButton {
                objectName: "historyFavorites"; text: "仅收藏"; primary: page.onlyFavorites
                implicitWidth: 76; implicitHeight: 38
                onClicked: page.onlyFavorites = !page.onlyFavorites
            }
            Repeater { model: [{label:"全部", value:"all"},{label:"照片", value:"image"},{label:"视频", value:"video"}]
                AppButton { required property var modelData; text: modelData.label; primary: page.kindFilter === modelData.value; quiet: !primary; implicitWidth: page.compact ? 54 : 62; implicitHeight: 38; onClicked: page.kindFilter = modelData.value }
            }
            Rectangle { Layout.leftMargin: 6; Layout.rightMargin: 6; implicitWidth: 1; implicitHeight: 22; color: "#c4cebf" }
            Repeater {
                model: ["all", "pending", "verified", "insufficient"]
                AppButton {
                    required property string modelData
                    objectName: "historyReviewFilter_" + modelData
                    text: modelData === "all" ? "全部状态" : page.reviewLabels[modelData]
                    primary: page.reviewFilter === modelData; quiet: !primary
                    implicitWidth: (text.length > 3 ? 84 : 72) - (page.compact ? 8 : 0); implicitHeight: 38
                    onClicked: page.reviewFilter = modelData
                }
            }
            AppButton {
                objectName: "historyReset"; text: "重置"; quiet: true; implicitWidth: 52; implicitHeight: 38
                onClicked: page.resetFilters()
            }
        }
        Rectangle {
            Layout.fillWidth: true; Layout.fillHeight: true
            color: "#fcfbf7"; radius: 18; border.color: "#e1dfd3"
            ColumnLayout {
                anchors.fill: parent; anchors.margins: 18; spacing: 0
                RowLayout { Layout.fillWidth: true; Layout.preferredHeight: 38; Layout.rightMargin: 12; spacing: 10
                    Text { text: "对比"; Layout.preferredWidth: 32; color: "#536d60"; font.pixelSize: 12 }
                    Text { text: "收藏"; Layout.preferredWidth: 32; color: "#536d60"; font.pixelSize: 12 }
                    Text { text: "文件与批次"; Layout.fillWidth: true; color: "#536d60"; font.pixelSize: 12 }
                    Text { text: "记录时间 · 北京时间"; Layout.preferredWidth: 158; color: "#536d60"; font.pixelSize: 12 }
                    Text { text: "检测状态"; Layout.preferredWidth: 86; color: "#536d60"; font.pixelSize: 12 }
                    Text { text: "复核意见"; Layout.preferredWidth: 110; horizontalAlignment: Text.AlignHCenter; color: "#536d60"; font.pixelSize: 12 }
                    Text { text: "操作"; Layout.preferredWidth: 220; horizontalAlignment: Text.AlignHCenter; color: "#536d60"; font.pixelSize: 12 }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: "#e5e2d6" }
                ListView {
                    id: list
                    objectName: "historyList"
                    Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                    model: page.rows; spacing: 0
                    ScrollBar.vertical: ScrollBar { }
                    delegate: Item {
                        id: entry
                        required property var modelData
                        readonly property var notes: page.matchingNotes(modelData)
                        property bool expanded: page.reviewFilter !== "all"
                        width: list.width - 12; height: 80 + opinions.height
                        RowLayout {
                            width: parent.width; height: 80; spacing: 10
                            CheckBox {
                                id: pick; objectName: "historyPick"
                                Layout.preferredWidth: 32; implicitHeight: 36; padding: 0
                                checked: page.library.selected.includes(entry.modelData.batch_id)
                                enabled: entry.modelData.comparable && (checked || page.library.selected.length < 2)
                                Accessible.name: "对比 " + entry.modelData.file_name + " 第 " + entry.modelData.batch_no + " 批"
                                nextCheckState: function() { return pick.checkState }
                                onClicked: page.library.toggleBatch(entry.modelData.id, entry.modelData.batch_id)
                                indicator: Rectangle {
                                    anchors.centerIn: parent; width: 19; height: 19; radius: 5
                                    color: pick.checked ? "#306151" : pick.enabled ? "#fcfbf7" : "#eeefe8"
                                    border.color: pick.activeFocus ? "#b08139" : pick.checked ? "#306151" : "#c1ccb8"
                                    Text {
                                        anchors.centerIn: parent
                                        text: pick.checked ? (page.library.selected[0] === entry.modelData.batch_id ? "甲" : "乙") : ""
                                        font.pixelSize: 12; font.bold: true; color: "#ffffff"
                                    }
                                }
                            }
                            AppButton {
                                objectName: "historyFavorite"
                                Layout.preferredWidth: 32; implicitHeight: 36; padding: 0; quiet: true
                                enabled: !controller.localData.busy
                                Accessible.name: entry.modelData.favorite ? "取消本次导入的收藏" : "收藏本次导入"
                                onClicked: page.library.setFavorite(entry.modelData.id, !entry.modelData.favorite)
                                contentItem: Text {
                                    text: entry.modelData.favorite ? "★" : "☆"; font.pixelSize: 22
                                    color: entry.modelData.favorite ? "#a97826" : "#778f80"
                                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                                }
                            }
                            ColumnLayout { Layout.fillWidth: true; spacing: 5
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 5
                                    Text { text: entry.modelData.file_name; textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideMiddle; color: "#355349"; font.pixelSize: 14; font.bold: true }
                                    AppButton {
                                        objectName: "historyComparePrevious"
                                        visible: !!entry.modelData.priorBatch && !page.library.selected.length
                                        text: "对比上次"; quiet: true; implicitHeight: 28; implicitWidth: 68; padding: 2; font.pixelSize: 12
                                        ToolTip.visible: hovered; ToolTip.text: "以同次导入的上一已完成批次为甲，当前批次为乙。"
                                        onClicked: if (page.library.comparePrevious(entry.modelData.id, entry.modelData.batch_id)) comparison.open()
                                    }
                                }
                                Text { text: (modelData.batch_no ? "第 " + modelData.batch_no + " 批 · " : "") + (modelData.kind === "image" ? "照片" : "视频") + " · " + (modelData.category || "未分类") + " · " + modelData.metadata; textFormat: Text.PlainText; Layout.fillWidth: true; elide: Text.ElideRight; color: "#63766b"; font.pixelSize: 11 }
                            }
                            Text { text: modelData.display_time; Layout.preferredWidth: 158; color: "#536d60"; font.pixelSize: 12 }
                            Text {
                                Layout.preferredWidth: 86; color: modelData.status === "completed" ? "#265646" : "#886939"; font.pixelSize: 13
                                text: ({pending:"待检测",running:"检测中",completed:"已检测",partial:"部分完成",
                                        failed: modelData.batch_id ? "重测未完成" : "未完成",
                                        cancelled: modelData.batch_id ? "重测已取消" : "已取消"})[modelData.status] || "未完成"
                            }
                            Item {
                                Layout.preferredWidth: 110; implicitHeight: 36
                                Text { anchors.centerIn: parent; visible: !entry.notes.length; text: "暂无意见"; color: "#748479"; font.pixelSize: 12 }
                                AppButton {
                                    objectName: "historyExpandNotes"; visible: entry.notes.length > 0
                                    anchors.fill: parent; text: entry.notes.length + " 条" + (entry.expanded ? "  收起" : "  展开")
                                    onClicked: entry.expanded = !entry.expanded
                                }
                            }
                            AppButton {
                                objectName: "historyOpenBatch"; text: modelData.batch_id ? "打开批次" : "重新打开"
                                enabled: !controller.busy; implicitWidth: 88; implicitHeight: 36
                                onClicked: page.openRecord(entry.modelData, "")
                            }
                            AppButton {
                                objectName: "historyOrganize"; text: "整理"; implicitWidth: 54; implicitHeight: 36
                                enabled: !controller.localData.busy
                                onClicked: organize.edit(entry.modelData)
                            }
                            AppButton {
                                objectName: "historyDelete"; text: "删除"; quiet: true; implicitWidth: 58; implicitHeight: 36; enabled: !controller.busy
                                onClicked: {
                                    deleteDialog.recordId = entry.modelData.id
                                    deleteDialog.filename = entry.modelData.file_name
                                    deleteDialog.open()
                                }
                            }
                        }
                        ListView {
                            id: opinions
                            objectName: "historyOpinions"
                            x: 84; y: 80; width: parent.width - 84
                            height: Math.min(count, 4) * 48
                            clip: true; interactive: count > 4
                            model: entry.expanded ? entry.notes : []
                            ScrollBar.vertical: ScrollBar { }
                            delegate: Rectangle {
                                required property var modelData
                                width: opinions.width; height: 48; color: "#eff3eb"
                                RowLayout {
                                    anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 12; spacing: 12
                                    Text {
                                        text: page.reviewLabels[modelData.status] || "待核实"
                                        color: modelData.status === "pending" ? "#86532d" : modelData.status === "verified" ? "#265646" : "#5d7064"
                                        font.pixelSize: 13; font.bold: true; Layout.preferredWidth: 74
                                    }
                                    Text { text: modelData.title; textFormat: Text.PlainText; color: "#355349"; Layout.fillWidth: true; font.pixelSize: 13; elide: Text.ElideRight }
                                    AppButton {
                                        objectName: "historyOpenReview"; text: "查看意见 ↗"; quiet: true; implicitHeight: 36
                                        enabled: !controller.busy; onClicked: page.openRecord(entry.modelData, modelData.id)
                                    }
                                }
                            }
                        }
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: "#efeee6" }
                    }
                    Column { anchors.centerIn: parent; spacing: 15; visible: page.rows.length === 0
                        Text { text: controller.historyCount ? "没有匹配的记录" : "还没有工作记录"; color: "#355349"; font.family: "SimSun"; font.pixelSize: 23; anchors.horizontalCenter: parent.horizontalCenter }
                        Text { text: controller.historyCount ? "换个文件名或筛选条件试试。" : "选择照片或视频后，导入信息会保存在这里。"; color: "#7c8778"; font.pixelSize: 12; anchors.horizontalCenter: parent.horizontalCenter }
                    }
                }
            }
        }
        Text {
            text: page.library.message || page.feedback || page.library.safeError(controller.errorText)
                  || "收藏和分类适用于本次导入的全部批次。原片移动后，点击“整理”可重新关联。"
            textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.Wrap
            color: page.library.message || controller.errorText ? "#9c6335" : "#536d60"; font.pixelSize: 12
        }
    }
    BatchComparison {
        id: comparison; library: page.library
        onCasesRequested: batches => page.casesRequested(batches)
    }
    AppDialog {
        id: organize; objectName: "historyOrganizeDialog"
        property string recordId: ""
        property string batchId: ""
        property string filename: ""
        property string error: ""
        property string previous: ""
        width: 510; title: "整理本次导入"; eyebrow: "历史记录"
        confirmText: "完成"; standardButtons: Dialog.Cancel | Dialog.Ok
        function edit(row) {
            recordId = row.id
            batchId = row.batch_id
            filename = row.file_name
            previous = categoryText.text = row.category
            existing.currentIndex = 0
            error = page.feedback = ""
            open()
            categoryText.forceActiveFocus()
        }
        function forget() { recordId = batchId = filename = categoryText.text = previous = error = "" }
        onAccepted: {
            if (recordId && categoryText.text !== previous && page.library.setCategory(recordId, categoryText.text))
                page.feedback = "分类已更新。"
        }
        onClosed: forget()
        contentItem: ColumnLayout {
            spacing: 12
            Text {
                Layout.fillWidth: true; text: organize.filename; textFormat: Text.PlainText
                color: "#294f42"; elide: Text.ElideMiddle; font.pixelSize: 15; font.bold: true
            }
            Text { text: "分类 · 对全部批次生效，留空可取消分类"; color: "#5d7266"; font.pixelSize: 13 }
            RowLayout {
                Layout.fillWidth: true
                TextField {
                    id: categoryText; objectName: "historyCategoryText"
                    Layout.fillWidth: true; implicitHeight: 40; maximumLength: 30
                    placeholderText: "输入分类名称"; leftPadding: 12; color: "#294f42"; font.pixelSize: 13
                    background: Rectangle { radius: 8; border.color: categoryText.activeFocus ? "#537c69" : "#ced8cc" }
                }
                CaseChoice {
                    id: existing
                    objectName: "historyCategoryChoice"; Layout.fillWidth: false; Layout.preferredWidth: 160
                    entries: page.library.categories; allLabel: "已有分类"
                    onActivated: if (key) categoryText.text = key.slice(2)
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: "#e3e6da" }
            RowLayout {
                Layout.fillWidth: true; Layout.bottomMargin: 12; spacing: 12
                AppButton {
                    objectName: "historyRelink"; text: "重新关联原片"
                    enabled: !!organize.batchId && !controller.busy && !controller.localData.busy
                    onClicked: {
                        if (controller.relinkRecord(organize.recordId, organize.batchId)) {
                            organize.error = ""
                            page.feedback = "已为本次导入重新关联原片。"
                            if (categoryText.text === organize.previous) organize.close()
                        } else organize.error = page.library.safeError(controller.errorText || controller.localData.message)
                                                || "未更改原片关联。"
                    }
                }
                Text {
                    Layout.fillWidth: true; text: organize.error || page.feedback || (organize.batchId
                        ? "原片移动后，可为本次导入的全部批次选择新位置。此操作单独生效。"
                        : "尚无检测批次，无法核对原片版本。")
                    color: organize.error ? "#9c4129" : "#536d60"; font.pixelSize: 12
                    textFormat: Text.PlainText; wrapMode: Text.Wrap
                }
            }
        }
    }
    AppDialog {
        id: deleteDialog
        objectName: "deleteHistoryDialog"
        property string recordId: ""
        property string filename: ""
        width: 450; title: "删除这条导入记录？"
        eyebrow: "历史管理"; confirmText: "删除记录"
        standardButtons: Dialog.Cancel | Dialog.Ok
        onAccepted: controller.deleteRecord(recordId)
        contentItem: Text {
            text: "将删除「" + deleteDialog.filename + "」本次导入的全部检测批次、复核意见与已读标记。原文件不受影响。"
            textFormat: Text.PlainText; wrapMode: Text.Wrap; color: "#355349"; font.pixelSize: 14; lineHeight: 1.4
        }
    }
    AppDialog {
        id: clearDialog
        objectName: "clearHistoryDialog"
        parent: Overlay.overlay; anchors.centerIn: parent; width: 420; modal: true
        title: "清空全部历史记录？"
        eyebrow: "历史管理 / HISTORY"; confirmText: "清空记录"
        standardButtons: Dialog.Cancel | Dialog.Ok
        onAccepted: controller.clearHistory()
        contentItem: Text { text: "将清除全部导入记录、检测批次、复核意见与已读标记。原始照片和视频不受影响。"; wrapMode: Text.Wrap; color: "#355349"; font.pixelSize: 13 }
    }
}
