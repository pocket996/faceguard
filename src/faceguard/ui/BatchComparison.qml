pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

AppDialog {
    id: dialog
    objectName: "batchComparison"
    required property var library
    readonly property var dataMap: library.comparison
    readonly property var diff: dataMap.diff || ({})
    readonly property int notes: (dataMap.sides || []).reduce((count, side) => count + side.notes, 0)
    property bool comparing: false
    signal showPoints(int left, int right)
    signal casesRequested(var batches)
    property bool compact: height < 750
    width: Math.min(parent ? parent.width - 56 : 1040, 1110)
    height: Math.min(parent ? parent.height - 42 : 700, 848)
    title: "批次结果对比"
    eyebrow: "历史对比  /  仅使用已保存的记录"
    confirmText: "关闭对比"
    footerNote: comparing ? "以甲为基准。新增与消失指模型提示的变化，不能作为误报、漏报或模型优劣的依据。"
                          : "两侧独立选择人脸，不按编号推断身份。短线表示阈值，模型分并非概率。画质提示不参与判定。"
    onAboutToShow: {
        comparing = !!diff.available
        differences.reset()
    }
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
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            AppButton {
                objectName: "comparisonDiff"; text: "差异清单"; implicitHeight: 35
                enabled: !!dialog.diff.available; primary: dialog.comparing
                onClicked: dialog.comparing = true
            }
            AppButton {
                objectName: "comparisonDual"; text: "双栏对照"; implicitHeight: 35
                primary: !dialog.comparing
                onClicked: dialog.comparing = false
            }
            Description {
                Layout.leftMargin: 8
                text: (dialog.diff.reason || dialog.dataMap.origin || "") + "  ·  " + (dialog.dataMap.model || "")
                color: "#755528"; font.pixelSize: 12
            }
            AppButton {
                objectName: "comparisonSwap"; text: "对调甲乙"; implicitHeight: 35; quiet: true
                onClicked: {
                    if (dialog.library.swapComparison()) {
                        differences.reset()
                        dialog.comparing = !!dialog.diff.available
                    }
                }
            }
            AppButton {
                objectName: "comparisonCases"; implicitHeight: 35
                text: "查看案例  ·  " + dialog.notes
                enabled: dialog.notes > 0 && !controller.busy && !controller.localData.busy
                onClicked: {
                    const batches = Array.from(dialog.library.selected)
                    dialog.close()
                    dialog.casesRequested(batches)
                }
            }
        }
        BatchDifferences {
            id: differences
            visible: dialog.comparing
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.bottomMargin: 8
            dataMap: dialog.dataMap
            onExportRequested: differences.feedback = dialog.library.exportComparison()
            onInspect: function(left, right) {
                dialog.comparing = false
                dialog.showPoints(left, right)
            }
        }
        RowLayout {
            visible: !dialog.comparing
            Layout.fillWidth: true; Layout.fillHeight: true; Layout.bottomMargin: 12; spacing: 12
            Repeater {
                model: dialog.dataMap.sides || []
                Rectangle {
                    id: card; objectName: "comparisonSide"
                    required property var modelData
                    required property int index
                    readonly property var points: modelData.points
                    readonly property var current: points[position.currentIndex] || {}
                    Connections {
                        target: dialog
                        function onShowPoints(left, right) {
                            position.currentIndex = card.index === 0 ? left : right
                            scroll.contentY = 0
                        }
                    }
                    readonly property int following: {
                        const stop = points.length + (position.currentIndex < 0 ? 1 : 0)
                        for (let i = 1; i < stop; ++i) {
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
                                    CaseChoice {
                                        id: position; objectName: "comparisonPosition"
                                        Layout.fillWidth: true; Layout.preferredHeight: 36
                                        entries: card.points
                                        displayText: currentIndex < 0 ? "此侧无对应位置" : currentText
                                        enabled: count > 0
                                    }
                                    AppButton {
                                        objectName: "comparisonNextAlert"
                                        implicitHeight: 36; implicitWidth: 90
                                        text: "下一处提示"; visible: card.following >= 0
                                        onClicked: position.currentIndex = card.following
                                    }
                                }
                                Description {
                                    text: position.currentIndex < 0 ? "本项在该批次缺少可对照的位置。可从上方独立选择其他记录。" : ""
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
