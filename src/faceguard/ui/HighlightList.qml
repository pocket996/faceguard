pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: browser
    objectName: "highlightList"
    required property var highlights
    spacing: 6
    RowLayout {
        Layout.fillWidth: true
        Text {
            text: "提示位置 · " + browser.highlights.length
            font.pixelSize: 14; font.bold: true; color: "#355349"
        }
        Item { Layout.fillWidth: true }
        Text { text: "定位至最高分人脸"; font.pixelSize: 11; color: "#63786e" }
    }
    ListView {
        id: list
        Layout.fillWidth: true; Layout.preferredHeight: Math.min(3, count) * 36
        model: browser.highlights
        clip: true; spacing: 3
        boundsBehavior: Flickable.StopAtBounds
        currentIndex: browser.highlights.findIndex(h => h.members.includes(controller.selectedDetailIndex))
        onCurrentIndexChanged: if (currentIndex >= 0) positionViewAtIndex(currentIndex, ListView.Contain)
        ScrollBar.vertical: ScrollBar { }
        delegate: AppButton {
            id: entry
            objectName: "highlightEntry"
            required property var modelData
            required property int index
            readonly property bool segment: modelData.kind === "window"
            readonly property string kind: segment ? "片段" : "单帧"
            readonly property string score: typeof modelData.peak === "number"
                                            ? (modelData.peak * 100).toFixed(1) : "—"
            width: list.width - (list.count > 3 ? 11 : 0); implicitHeight: 33
            padding: 8
            Accessible.name: kind + "提示 " + modelData.label + "，最高单脸分 " + score
            onClicked: if (controller.selectedDetailIndex !== modelData.detail)
                           controller.selectDetail(modelData.detail)
            background: Rectangle {
                radius: 6
                color: entry.ListView.isCurrentItem ? "#f3e5da" : entry.hovered ? "#f0efe4" : "#f7f5ee"
                border.color: entry.visualFocus ? "#9c783d" : "transparent"
            }
            contentItem: RowLayout {
                spacing: 8
                Text { text: entry.kind; font.pixelSize: 12; font.bold: true; color: entry.segment ? "#93412a" : "#855921" }
                Text {
                    Layout.fillWidth: true; text: entry.modelData.label; elide: Text.ElideRight
                    font.pixelSize: 12; color: "#365449"
                }
                Text { text: entry.score + "/100"; font.pixelSize: 12; color: "#75412e" }
            }
        }
    }
}
