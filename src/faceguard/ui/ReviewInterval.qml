import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppDialog {
    id: picker
    objectName: "reviewInterval"
    signal mark(real begin, real end)
    signal play(real begin, real end)
    readonly property var review: controller.review
    readonly property real duration: review.duration
    readonly property real begin: startEdit.text.trim() ? Number(startEdit.text) : NaN
    readonly property real end: last.text.trim() ? Number(last.text) : NaN
    readonly property bool valid: begin >= 0 && begin < end && end <= duration + .000001
    width: 568; title: "选择时间区间"; eyebrow: "按原视频时间定位"
    property string error: ""
    function syncRange() {
        if (valid && !times.first.pressed && !times.second.pressed)
            times.setValues(begin, end)
    }
    onBeginChanged: Qt.callLater(syncRange)
    onEndChanged: Qt.callLater(syncRange)
    function chooseRange(start, end) {
        error = ""
        startEdit.text = String(Math.floor(start * 1000000) / 1000000)
        // Round outwards so floor(end * fps) still includes the last evidence frame.
        last.text = String(Math.ceil(Math.min(duration, end) * 1000000) / 1000000)
        open()
    }
    function choose() {
        error = ""
        const n = review.currentNote
        startEdit.text = String(n.start >= 0 ? n.start : Math.max(0, review.seconds-1).toFixed(3))
        last.text = String(n.end >= 0 ? n.end : Math.floor(Math.min(duration, review.seconds+1)*1000)/1000)
        open()
    }
    component SecondsInput: TextField {
        Layout.fillWidth: true; implicitHeight: 46; padding: 12
        color: "#244f42"; selectionColor: "#416856"
        font.pixelSize: 16; selectByMouse: true; maximumLength: 15
        validator: RegularExpressionValidator { regularExpression: /[0-9]{0,10}([.][0-9]{0,6})?/ }
        background: Rectangle { radius: 9; color: "#f5f6ef"; border.color: parent.activeFocus ? "#587864" : "#ced7ca" }
    }
    contentItem: ColumnLayout {
        spacing: 14
        Text {
            Layout.fillWidth: true; color: "#36584c"; font.pixelSize: 14
            text: "视频总长 " + picker.duration.toFixed(3) + " 秒    ·    当前 " + picker.review.positionLabel
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 18
            ColumnLayout {
                Layout.fillWidth: true
                Text { text: "起点（秒）"; color: "#53695e"; font.pixelSize: 13 }
                SecondsInput { id: startEdit; objectName: "reviewFrom" }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Text { text: "终点（秒）"; color: "#53695e"; font.pixelSize: 13 }
                SecondsInput { id: last; objectName: "reviewTo" }
            }
        }
        RangeSlider {
            id: times
            Layout.fillWidth: true; from: 0; to: Math.max(.001, picker.duration)
            first.onMoved: startEdit.text = (Math.floor(times.first.value*1000)/1000).toString()
            second.onMoved: last.text = (Math.floor(times.second.value*1000)/1000).toString()
            background: Rectangle {
                x: times.leftPadding; y: (times.height-height)/2; width: times.availableWidth; height: 5
                color: "#e0e5d9"; radius: 3
                Rectangle {
                    x: times.first.visualPosition*parent.width
                    width: (times.second.visualPosition-times.first.visualPosition)*parent.width
                    height: parent.height; color: "#49816b"
                }
            }
            component Knob: Rectangle { implicitWidth: 20; implicitHeight: 20; radius: 10; color: "#fcfbf7"; border.color: "#326354"; border.width: 2; y: (times.height-height)/2 }
            first.handle: Knob { x: times.leftPadding + times.first.visualPosition*(times.availableWidth-width) }
            second.handle: Knob { x: times.leftPadding + times.second.visualPosition*(times.availableWidth-width) }
        }
        Text {
            Layout.fillWidth: true; font.pixelSize: 13; lineHeight: 1.4; wrapMode: Text.Wrap
            color: picker.valid && !picker.error ? "#53695e" : "#953e29"
            text: picker.error || (picker.valid ? "可先回放或记录意见。补查会优先填补未采样间隙，最多新增 48 帧，单独保存结果。" :
                "请在视频时长内填写起止秒数，终点须晚于起点。")
        }
    }
    footer: Item {
        implicitHeight: 77
        Row {
            anchors.centerIn: parent; spacing: 9
            AppButton { objectName: "reviewSeek"; text: "查看起点帧"; enabled: picker.valid
                onClicked: { if (picker.review.seek(picker.begin)) picker.close(); else picker.error = picker.review.message } }
            AppButton { text: "回放区间"; enabled: picker.valid
                onClicked: if (picker.review.checkSource()) { picker.close(); picker.play(picker.begin, picker.end) } else picker.error = picker.review.message }
            AppButton { objectName: "reviewMarkRange"; text: "标记区间"; enabled: picker.valid
                onClicked: { picker.close(); picker.mark(picker.begin, picker.end) } }
            AppButton { objectName: "recheckRange"; text: "补采并分析"; primary: true; enabled: picker.valid && !picker.review.busy
                onClicked: { if (picker.review.recheck({},picker.begin,picker.end)) picker.close(); else picker.error = picker.review.message } }
        }
    }
}
