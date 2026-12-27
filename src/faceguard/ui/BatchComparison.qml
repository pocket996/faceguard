pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

AppDialog {
    id: dialog
    objectName: "batchComparison"
    required property var library
    readonly property var dataMap: library.comparison
    property bool compact: height < 750
    width: Math.min(parent ? parent.width - 56 : 1040, 1110)
    height: Math.min(parent ? parent.height - 42 : 700, 848)
    title: "批次结果对比"
    eyebrow: "历史对比  /  仅使用已保存的记录"
    confirmText: "关闭对比"
    footerNote: "两侧独立选择人脸，不按编号推断身份。短线表示阈值，模型分并非概率。画质提示不参与判定。"
    onClosed: library.clearComparison()
    onDataMapChanged: if (visible && !dataMap.sides) close()

    function ink(tone) {
        return tone === "alert" ? "#a1422a" : tone === "normal" ? "#265646" : "#68786e"
    }

    component Description: Text {
        Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
        color: "#516b5e"; visible: !!text; font.pixelSize: 12; lineHeight: 1.15
    }

    contentItem: ColumnLayout {
        spacing: 10
        Description {
            text: (dialog.dataMap.origin || "") + "  ·  " + (dialog.dataMap.model || "")
            color: "#7a5625"; font.pixelSize: 13
        }
        RowLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.bottomMargin: 12; spacing: 12
            Repeater {
                model: dialog.dataMap.sides || []
                Rectangle {
                    id: card; objectName: "comparisonSide"
                    required property var modelData
                    required property int index
                    readonly property var points: modelData.points
                    readonly property var current: points[position.currentIndex] || {}
                    readonly property int following: {
                        for (let i = 1; i < points.length; ++i) {
                            const n = (position.currentIndex + i) % points.length
                            if (points[n].tone === "alert") return n
                        }
                        return -1
                    }
                    Layout.fillWidth: true; Layout.preferredWidth: 1; Layout.fillHeight: true
                    color: "#f4f4ed"; radius: 14; border.color: "#d9dfd1"
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 14; spacing: 8
                        RowLayout {
                            Layout.fillWidth: true; spacing: 9
                            Rectangle {
                                implicitWidth: 26; implicitHeight: 26; radius: 7; color: "#d9e5d8"
                                Text {
                                    anchors.centerIn: parent; text: card.index ? "乙" : "甲"
                                    font.family: "SimSun"; font.pixelSize: 16; font.bold: true; color: "#315b4b"
                                }
                            }
                            Text {
                                Layout.fillWidth: true; text: card.modelData.fileName; textFormat: Text.PlainText
                                elide: Text.ElideMiddle; color: "#254d40"; font.pixelSize: 15; font.bold: true
                            }
                            Text { text: card.modelData.media + " · 第 " + card.modelData.number + " 批"; color: "#456457"; font.pixelSize: 12 }
                        }
                        Description {
                            text: card.modelData.time + "   ·   " + card.modelData.batch +
                                  "   ·   " + card.modelData.notes + " 条复核意见"
                        }
                        Flickable {
                            id: scroll
                            Layout.fillWidth: true; Layout.fillHeight: true
                            clip: true; boundsBehavior: Flickable.StopAtBounds
                            contentHeight: body.implicitHeight
                            ScrollBar.vertical: ScrollBar { }
                            ColumnLayout {
                                id: body; width: scroll.width - 10; spacing: dialog.compact ? 6 : 10
                                Description { text: card.modelData.coverage; color: "#2d5545"; font.pixelSize: 13; font.bold: true }
                                Repeater {
                                    model: card.modelData.conclusions
                                    Description {
                                        required property var modelData
                                        text: modelData.title + "  ·  " + modelData.text
                                        color: dialog.ink(modelData.tone); font.pixelSize: 13
                                    }
                                }
                                Description { text: card.modelData.models }
                                Rectangle { Layout.fillWidth: true; Layout.topMargin: 3; implicitHeight: 1; color: "#d8decf" }
                                RowLayout {
                                    Layout.fillWidth: true
                                    AppComboBox {
                                        id: position; objectName: "comparisonPosition"
                                        Layout.fillWidth: true; Layout.preferredHeight: 36
                                        model: card.points; textRole: "label"
                                        popup.y: mapToItem(null, 0, 0).y + height + popup.height + 12 >
                                                 (Window.window ? Window.window.height : 720) ? -popup.height - 5 : height + 5
                                    }
                                    AppButton {
                                        objectName: "comparisonNextAlert"
                                        implicitHeight: 36; implicitWidth: 90
                                        text: "下一处提示"; visible: card.following >= 0
                                        onClicked: position.currentIndex = card.following
                                    }
                                }
                                Description { text: card.current.condition || "" }
                                Description { text: card.current.quality || ""; color: "#865d24" }
                                Description { text: card.current.context || "" }
                                Repeater {
                                    model: card.current.scores || []
                                    ColumnLayout {
                                        id: score
                                        objectName: "comparisonReading"
                                        required property var modelData
                                        Layout.fillWidth: true; Layout.topMargin: 2; spacing: 3
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Text {
                                                text: score.modelData.title; color: "#355349"; font.pixelSize: 13; font.bold: true
                                            }
                                            Description {
                                                horizontalAlignment: Text.AlignRight
                                                text: score.modelData.verdict; color: dialog.ink(score.modelData.tone)
                                            }
                                        }
                                        Item {
                                            visible: score.modelData.value >= 0
                                            Layout.fillWidth: true; Layout.preferredHeight: 10
                                            Rectangle {
                                                y: 2; width: parent.width; height: 6; radius: 3; color: "#dbe1d5"
                                                Rectangle {
                                                    width: Math.max(0, score.modelData.value) * parent.width
                                                    height: parent.height; radius: 3; color: dialog.ink(score.modelData.tone)
                                                }
                                            }
                                            Rectangle {
                                                x: (parent.width - width) * score.modelData.threshold
                                                width: 2; height: 10; color: "#192e24"
                                            }
                                        }
                                        Description { text: score.modelData.reading }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
