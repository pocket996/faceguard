import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppDialog {
    id: editor
    objectName: "reviewEditor"
    readonly property var review: controller.review
    property var area: ({})
    property real startTime: -1
    property real endTime: -1
    property bool editing: false
    property var choices: []
    property string validation: ""
    readonly property var states: [{label:"待核实",key:"pending"},{label:"已核实",key:"verified"},{label:"依据不足",key:"insufficient"}]
    width: Math.min(540, parent ? parent.width - 60 : 540)
    title: editing ? "更新复核记录" : area.w !== undefined ? "保存人工补标" : startTime >= 0 ? "标记视频区间" : "记录复核意见"
    eyebrow: editing ? "本机记录" : "人工复核"
    closePolicy: Popup.CloseOnEscape
    function showForm(edit, rect, from, to) {
        editing = edit
        area = rect; startTime = from; endTime = to
        validation = ""
        choices = (area.w !== undefined ? ["疑似漏脸", "不确定"] :
            from >= 0 ? ["请求复查", "疑似漏报", "不确定"] : review.choices).map(t => ({label:t}))
        choice.currentIndex = 0
        state.currentIndex = edit ? states.findIndex(s => s.key === review.currentNote.status) : 0
        reason.text = edit ? review.currentNote.reason : ""
        open()
    }
    function save() {
        if (state.currentIndex < 0 || !editing && choice.currentIndex < 0) return
        const status = states[state.currentIndex].key
        const ok = editing ? review.updateNote(review.focusId, status, reason.text) :
            review.saveNote(choice.currentText, status, reason.text, area, startTime, endTime)
        if (ok) close()
        else validation = review.message
    }
    contentItem: ColumnLayout {
        spacing: 12
        Text {
            Layout.fillWidth: true; color: "#284d42"; font.pixelSize: 15; font.bold: true
            wrapMode: Text.Wrap; textFormat: Text.PlainText
            text: editor.editing ? editor.review.currentNote.title || "" :
                  editor.startTime >= 0 ? editor.startTime.toFixed(2) + " – " + editor.endTime.toFixed(2) + " 秒" :
                  editor.area.w !== undefined ? "虚线框标记人工位置，尚未分析" : editor.review.positionLabel
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 14
            ColumnLayout {
                visible: !editor.editing; Layout.fillWidth: true; spacing: 6
                Text { text: "我的意见"; color: "#466156"; font.pixelSize: 13 }
                AppComboBox { id: choice; objectName: "reviewOpinion"; Layout.fillWidth: true; model: editor.choices; textRole: "label" }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 6
                Text { text: "核实状态"; color: "#466156"; font.pixelSize: 13 }
                AppComboBox { id: state; objectName: "reviewStatus"; Layout.fillWidth: true; model: editor.states; textRole: "label" }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Text { text: state.currentIndex === 1 ? "核实依据（必填）" : "依据或备注"; color: "#466156"; font.pixelSize: 13 }
            Item { Layout.fillWidth: true }
            Text { text: reason.length + " / 500"; font.pixelSize: 12; color: reason.length > 500 ? "#963d22" : "#627368" }
        }
        ScrollView {
            Layout.fillWidth: true; Layout.preferredHeight: 112
            clip: true; ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            background: Rectangle { color: "#f2f4ec"; border.color: "#cfd8cb"; radius: 9 }
            TextArea {
                id: reason; objectName: "reviewReason"
                placeholderText: "例如，原片和转发版对比，转发版里有一张侧脸没有框。"
                color: "#23483b"; placeholderTextColor: "#69796e"; padding: 12
                wrapMode: TextEdit.Wrap; selectByMouse: true; font.pixelSize: 14
                textFormat: TextEdit.PlainText
            }
        }
        Text {
            Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 13; lineHeight: 1.35
            color: editor.validation ? "#963d22" : "#586e62"
            text: editor.validation || "意见与本次检测一起保存在本机，不改变原始分数，也不会自动用于训练。"
        }
    }
    footer: Item {
        implicitHeight: 76
        Row {
            anchors.right: parent.right; anchors.rightMargin: 24; anchors.verticalCenter: parent.verticalCenter; spacing: 10
            AppButton { text: "取消"; quiet: true; onClicked: editor.close() }
            AppButton { objectName: "saveReview"; text: "保存记录"; primary: true; onClicked: editor.save() }
        }
    }
}
