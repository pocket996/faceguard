pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: rail
    readonly property var session: controller.review
    readonly property var selected: session.currentNote
    property bool showNotes: false
    signal edit()
    signal manage()
    signal checkRegion(var area)
    signal checkInterval()
    radius: 16; color: "#fcfbf7"; border.color: "#dfe2d6"
    Connections {
        target: rail.session
        function onOpenRequested() {
            rail.showNotes = !!rail.session.focusId
            if (rail.showNotes) Qt.callLater(function() {
                if (notes.currentIndex >= 0) notes.positionViewAtIndex(notes.currentIndex, ListView.Contain)
            })
        }
        function onContextChanged() { rail.showNotes = false }
    }
    ColumnLayout {
        anchors.fill: parent; anchors.margins: 16; spacing: 12
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            AppButton {
                objectName: "reviewGroupsTab"; text: rail.session.video ? "采样与片段" : "逐脸结果"
                primary: !rail.showNotes; implicitHeight: 37; Layout.fillWidth: true
                onClicked: {
                    rail.showNotes = false
                    if (rail.session.focusId) {
                        if (!rail.session.video) rail.session.enter(rail.session.selectedDetailIndex)
                        else if (rail.session.seconds >= 0) rail.session.seek(rail.session.seconds)
                        else rail.session.selectReviewFrame(rail.session.reviewFrame,rail.session.selectedDetailIndex)
                    }
                }
            }
            AppButton {
                objectName: "reviewNotesTab"; text: "复核记录  " + rail.session.notes.length
                primary: rail.showNotes; implicitHeight: 37; Layout.fillWidth: true
                onClicked: rail.showNotes = true
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#dce2d7" }
        VideoReviewList { visible: !rail.showNotes && rail.session.video; Layout.fillWidth: true; Layout.fillHeight: true }
        ColumnLayout {
            visible: !rail.showNotes && !rail.session.video
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 12
            Text { text: "同一张脸，分别核对两项检测"; color: "#52695e"; font.pixelSize: 13 }
            ListView {
                id: photos; objectName: "groupedPhotoList"
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 15
                model: rail.session.photoGroups
                currentIndex: rail.session.photoGroups.findIndex(g=>g.items.some(r=>r.index===rail.session.selectedDetailIndex))
                onCurrentIndexChanged: if (currentIndex>=0) positionViewAtIndex(currentIndex,ListView.Contain)
                ScrollBar.vertical: ScrollBar {}
                delegate: Column {
                    id: photo
                    required property var modelData
                    width: photos.width - 10; spacing: 6
                    Text { text: "人脸 #" + photo.modelData.number; font.pixelSize: 15; font.bold: true; color: "#294f42" }
                    Repeater {
                        model: photo.modelData.items
                        Button {
                            id: task
                            objectName: "reviewPhotoTask"
                            required property var modelData
                            readonly property bool current: rail.session.selectedDetailIndex === modelData.index && !rail.session.focusId
                            readonly property int detail: modelData.index
                            width: photo.width; height: 41; padding: 10; hoverEnabled: true
                            onClicked: rail.session.selectDetail(detail)
                            Accessible.name: "人脸 " + photo.modelData.number + modelData.label + modelData.verdict
                            background: Rectangle {
                                radius: 8
                                color: task.current ? "#e4eee5" : task.hovered ? "#eff2e8" : "#f5f5ef"
                                border.color: task.visualFocus ? "#af8947" : task.current ? "#3b735c" : "#e4e7db"
                            }
                            contentItem: RowLayout {
                                spacing: 5
                                Text { text: task.modelData.label; color: "#51685b"; font.pixelSize: 13 }
                                Item { Layout.fillWidth: true }
                                Text { text: task.modelData.verdict; color: task.modelData.attention ? "#973b24" : "#26533f"; font.pixelSize: 13; font.bold: task.current }
                            }
                        }
                    }
                }
                Text {
                    visible: !photos.count; anchors.centerIn: parent; width: parent.width - 24
                    horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap; lineHeight: 1.5
                    text: "没有可分析的人脸。\n如果画面中有人脸，可用“框选人脸”补标。"
                    color: "#536b60"; font.pixelSize: 14
                }
            }
            Text {
                Layout.fillWidth: true; text: "点图中编号切换人脸。补标与区域补查单独保存在复核记录里。"
                color: "#586e62"; font.pixelSize: 13; wrapMode: Text.Wrap; lineHeight: 1.4
            }
        }
        ColumnLayout {
            visible: rail.showNotes; Layout.fillWidth: true; Layout.fillHeight: true; spacing: 10
            RowLayout {
                Layout.fillWidth: true
                Text { text: "本次检测"; font.pixelSize: 16; font.bold: true; color: "#294e42" }
                Item { Layout.fillWidth: true }
                AppButton { objectName: "undoReview"; text: "撤销上一步"; implicitHeight: 30; quiet: true; enabled: rail.session.canUndo && !rail.session.busy; onClicked: rail.session.undo() }
            }
            ListView {
                id: notes; objectName: "reviewNotes"
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 68; clip: true; spacing: 6
                model: rail.session.notes
                currentIndex: rail.session.notes.findIndex(n=>n.id===rail.session.focusId)
                ScrollBar.vertical: ScrollBar {}
                delegate: Button {
                    id: noteRow
                    required property var modelData
                    objectName: "reviewNoteItem"
                    readonly property bool selected: rail.session.focusId === modelData.id
                    width: notes.width - 8; height: 62; padding: 9; hoverEnabled: true
                    onClicked: rail.session.focusNote(modelData.id)
                    Accessible.name: modelData.title + modelData.status
                    background: Rectangle {
                        radius: 9; color: noteRow.selected ? "#e5efe5" : noteRow.hovered ? "#f0f3e9" : "#f6f6f1"
                        border.color: noteRow.visualFocus ? "#aa8751" : noteRow.selected ? "#47765d" : "#e2e5d9"
                    }
                    contentItem: ColumnLayout {
                        spacing: 3
                        Text { Layout.fillWidth: true; text: noteRow.modelData.title; color: "#274d40"; font.pixelSize: 13; font.bold: true; elide: Text.ElideRight }
                        Text {
                            Layout.fillWidth: true; textFormat: Text.PlainText
                            text: noteRow.modelData.status + (!noteRow.selected && noteRow.modelData.reason ? "  ·  " + noteRow.modelData.reason : "")
                            color: noteRow.modelData.status === "待核实" ? "#81561d" : "#4e685b"; elide: Text.ElideRight; font.pixelSize: 12
                        }
                    }
                }
                Text {
                    visible: !notes.count; anchors.centerIn: parent; width: parent.width - 20
                    text: "记录意见、补标人脸或执行补查后，\n可在这里回看。"
                    wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter
                    color: "#5c7368"; font.pixelSize: 13; lineHeight: 1.5
                }
            }
            Text {
                visible: !!rail.selected.summary
                Layout.fillWidth: true; text: rail.selected.summary || ""; wrapMode: Text.Wrap
                font.pixelSize: 13; color: "#2e5445"; lineHeight: 1.25
            }
            ListView {
                id: samples
                objectName: "supplementFrames"
                visible: count>0; Layout.fillWidth: true; Layout.preferredHeight: 106
                clip: true; spacing: 4; model: rail.session.addedSamples
                currentIndex: rail.session.addedSamples.findIndex(r=>r.frame===rail.session.reviewFrame)
                onCurrentIndexChanged: if (currentIndex>=0) positionViewAtIndex(currentIndex,ListView.Contain)
                ScrollBar.vertical: ScrollBar {}
                delegate: AppButton {
                    required property var modelData
                    width: samples.width - 8; implicitHeight: 32; objectName: "supplementFrame"
                    primary: modelData.frame === rail.session.reviewFrame
                    text: modelData.title + (modelData.alert ? " · 提示" : "")
                    onClicked: rail.session.seeSample(modelData.frame)
                }
            }
            Text {
                visible: !!rail.selected.reason
                text: rail.selected.reason || ""; textFormat: Text.PlainText; Layout.fillWidth: true
                maximumLineCount: 2; elide: Text.ElideRight; wrapMode: Text.Wrap; color: "#53695d"; font.pixelSize: 13
            }
            AppButton {
                visible: ["manual","region","interval"].indexOf(rail.selected.kind)>=0
                enabled: rail.session.ready && !rail.session.busy
                objectName: "recheckNote"; text: rail.selected.kind === "interval" ? "调整区间或补采" : "在此区域重新定位"
                implicitHeight: 36; Layout.fillWidth: true; primary: true
                onClicked: rail.selected.kind === "interval" ? rail.checkInterval() : rail.checkRegion(rail.selected.rect)
            }
            RowLayout {
                Layout.fillWidth: true; visible: !!rail.session.focusId; enabled: !rail.session.busy
                spacing: 6
                AppButton { objectName: "editReview"; text: "状态与依据"; implicitWidth: 96; implicitHeight: 34; Layout.fillWidth: true; onClicked: rail.edit() }
                AppButton { objectName: "manageCase"; text: "整理案例"; implicitWidth: 88; implicitHeight: 34; Layout.fillWidth: true; onClicked: rail.manage() }
                AppButton {
                    objectName: "removeReview"; text: "移除记录"; implicitWidth: 86; implicitHeight: 34; Layout.fillWidth: true
                    onClicked: {
                        rail.session.removeNote()
                        // Keep the undo action in sight after the selection disappears.
                        rail.showNotes = true
                    }
                }
            }
        }
    }
}
