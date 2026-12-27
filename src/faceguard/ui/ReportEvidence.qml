pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: graph
    objectName: "reportEvidenceView"
    required property var desk
    readonly property var report: desk.report
    readonly property var points: report.evidencePoints
    readonly property var current: report.evidence
    readonly property int index: report.evidenceIndex
    readonly property bool video: desk.doc.media === "视频"
    readonly property bool compact: height < 580
    property bool showHeatmap: false
    readonly property int chosenDetail: report.evidenceDetail
    onChosenDetailChanged: showHeatmap = false
    function toggleMap() {
        if (showHeatmap) { showHeatmap = false; return }
        if (chosenDetail < 0 || photo.status !== Image.Ready) return
        if (controller.selectedDetailIndex !== chosenDetail || (!controller.detailBusy && !controller.heatmapUrl.toString()))
            controller.selectDetail(chosenDetail)
        showHeatmap = controller.selectedDetailIndex === chosenDetail
        if (!showHeatmap) desk.feedback = controller.errorText
    }
    readonly property int nextAlert: following(false)
    readonly property int nextWindow: following(true)
    spacing: 16

    function following(sameWindow) {
        if (index < 0 || (sameWindow && !current.link)) return -1
        for (let step = 1; step < points.length; ++step) {
            const i = (index + step) % points.length
            if (sameWindow ? points[i].link === current.link : points[i].tone === "alert")
                return i
        }
        return -1
    }
    function choose(position, detail = -1) {
        desk.feedback = ""
        report.selectEvidence(position, detail)
    }
    function centerSelection() {
        if (visible && index >= 0) {
            strip.positionViewAtIndex(index, ListView.Contain)
            scroll.contentY = 0
        }
    }
    onIndexChanged: Qt.callLater(centerSelection)
    onVisibleChanged: {
        showHeatmap = false
        if (visible) Qt.callLater(centerSelection)
    }

    Rectangle {
        Layout.fillHeight: true; Layout.fillWidth: true
        radius: 16; color: "#fcfbf7"; border.color: "#dce1d7"
        ColumnLayout {
            anchors.fill: parent; anchors.margins: graph.compact ? 14 : 19; spacing: graph.compact ? 10 : 13
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                Text {
                    text: graph.current.code || ""; visible: !!text; color: graph.desk.pigment(graph.current.tone)
                    font.pixelSize: 16; font.bold: true
                }
                Text {
                    text: (graph.video && graph.current.label ? graph.current.label + " · " : "") +
                          (graph.current.title || "")
                    color: "#254e41"; font.pixelSize: 17; font.bold: true
                    Layout.fillWidth: true; elide: Text.ElideRight
                }
                AppButton {
                    objectName: "evidenceHeatmap"; visible: graph.chosenDetail >= 0
                    enabled: photo.status === Image.Ready
                    text: graph.showHeatmap ? "隐藏热力图" : "查看热力图"
                    implicitWidth: 100; implicitHeight: 34; primary: graph.showHeatmap
                    onClicked: graph.toggleMap()
                }
                AppButton {
                    objectName: "evidenceNextWindow"; visible: graph.nextWindow >= 0
                    implicitHeight: 34; text: "同片段下一处"
                    onClicked: graph.choose(graph.nextWindow)
                }
            }
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true; radius: 10; color: "#192e29"; clip: true
                Image {
                    id: photo; objectName: "evidenceImage"
                    anchors.fill: parent; anchors.margins: 7
                    source: graph.visible ? graph.report.frameUrl : ""
                    fillMode: Image.PreserveAspectFit; cache: false
                    asynchronous: true
                }
                Image {
                    id: overlay; objectName: "evidenceOverlay"
                    anchors.centerIn: photo
                    width: photo.paintedWidth; height: photo.paintedHeight; opacity: .63
                    source: graph.showHeatmap && graph.chosenDetail === controller.selectedDetailIndex &&
                            !controller.detailBusy && photo.status === Image.Ready ? controller.heatmapUrl : ""
                    cache: false
                    visible: status === Image.Ready
                }
                FaceOverlay {
                    image: photo; selectable: true
                    markers: graph.report.evidenceMarkers
                    onPicked: function(index) { graph.choose(index) }
                }
                Text {
                    anchors.centerIn: parent; width: parent.width - 50; horizontalAlignment: Text.AlignHCenter
                    color: "#eceee4"; font.pixelSize: 14; wrapMode: Text.Wrap
                    visible: photo.status !== Image.Ready
                    text: graph.report.frameHint || (photo.status === Image.Error ? "无法显示此画面。" : "正在载入…")
                }
            }
            Text {
                visible: graph.showHeatmap
                Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 12; color: "#4b6155"
                textFormat: Text.PlainText
                text: controller.detailBusy ? "正在计算所选人脸的关注区域…" :
                      overlay.status === Image.Error ? "热力图读取失败，请重新检测。" :
                      overlay.status === Image.Ready ? "模型关注区域只用于解释当前判分，不能当作精确的篡改边界。" : controller.heatmapStatus
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 7
                Text {
                    text: graph.report.evidenceMarkers.length > 1 ? "点画面中的人脸框切换" :
                          graph.video ? "按采样时间排列" : "原图仅用于本地核对"
                    Layout.fillWidth: true; color: "#506b5e"; font.pixelSize: 12; elide: Text.ElideRight
                }
                AppButton {
                    objectName: "evidencePrev"; text: "上一处"; implicitWidth: 68; implicitHeight: 32
                    visible: graph.points.length > 1
                    enabled: graph.index > 0; onClicked: graph.choose(graph.index - 1)
                }
                Text { visible: graph.points.length > 1; text: (graph.index + 1) + " / " + graph.points.length; font.pixelSize: 12; color: "#425f51" }
                AppButton {
                    objectName: "evidenceNext"; text: "下一处"; implicitWidth: 68; implicitHeight: 32
                    visible: graph.points.length > 1
                    enabled: graph.index + 1 < graph.points.length; onClicked: graph.choose(graph.index + 1)
                }
                AppButton {
                    objectName: "evidenceNextAlert"; visible: graph.nextAlert >= 0
                    text: "下一条提示"; implicitWidth: 95; implicitHeight: 32
                    onClicked: graph.choose(graph.nextAlert)
                }
            }
            ListView {
                id: strip; objectName: "evidenceStrip"
                Layout.fillWidth: true; Layout.preferredHeight: 70; visible: count > 1
                clip: true; orientation: ListView.Horizontal; spacing: 6
                model: graph.points; currentIndex: graph.index
                boundsBehavior: Flickable.StopAtBounds; keyNavigationEnabled: false
                ScrollBar.horizontal: ScrollBar { }
                delegate: Button {
                    id: stop; objectName: "evidencePoint"
                    required property int index
                    required property var modelData
                    readonly property bool chosen: graph.index === index
                    width: graph.video ? 126 : 104; height: 57; padding: 8
                    Accessible.name: modelData.label + " " + modelData.title
                    onClicked: graph.choose(index)
                    background: Rectangle {
                        color: stop.chosen ? "#e5efe5" : stop.hovered ? "#edf0e6" : "#f4f4ed"
                        border.color: stop.visualFocus ? "#ae8547" : stop.chosen ? "#4a7660" : "#e4e7dc"
                        radius: 8
                    }
                    contentItem: Column {
                        spacing: 3
                        Text {
                            text: stop.modelData.label; color: "#284f41"
                            font.pixelSize: 13; font.bold: true; width: parent.width; elide: Text.ElideRight
                        }
                        Text {
                            width: parent.width; elide: Text.ElideRight; font.pixelSize: 12
                            text: stop.modelData.title + (stop.modelData.tone === "alert" ? " · 提示" : "")
                            color: stop.modelData.tone === "alert" ? "#9d442e" : "#506858"
                        }
                    }
                }
            }
        }
    }

    component StepHeading: RowLayout {
        required property string title
        required property string number
        Layout.fillWidth: true; spacing: 10
        Rectangle {
            Layout.preferredWidth: 24; Layout.preferredHeight: 24; radius: 12; color: "#336450"
            Text { anchors.centerIn: parent; text: parent.parent.number; color: "#faf8ed"; font.pixelSize: 13; font.bold: true }
        }
        Text {
            text: parent.title; color: "#254e41"; font.family: "SimSun"; font.bold: true; font.pixelSize: 18
        }
        Item { Layout.fillWidth: true }
    }
    component Description: Text {
        Layout.fillWidth: true; Layout.leftMargin: 34
        textFormat: Text.PlainText; wrapMode: Text.Wrap; visible: !!text
        font.pixelSize: 13; lineHeight: 1.2; color: "#52695e"
    }

    Rectangle {
        Layout.fillHeight: true; Layout.preferredWidth: Math.min(472, graph.desk.width * 0.425)
        color: "#fcfbf7"; radius: 16; border.color: "#dce1d7"
        ColumnLayout {
            anchors.fill: parent; anchors.margins: graph.compact ? 15 : 20; spacing: 10
            Flickable {
                id: scroll; objectName: "evidenceFlow"
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                boundsBehavior: Flickable.StopAtBounds; contentHeight: steps.height
                ScrollBar.vertical: ScrollBar { policy: scroll.contentHeight > scroll.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff }
                Rectangle {
                    x: 11; y: 17; width: 1; height: Math.max(0, reviewStep.y - y)
                    color: "#cad8c9"
                }
                ColumnLayout {
                    id: steps
                    width: scroll.width - 10; spacing: graph.compact ? 6 : 10
                    StepHeading { number: "1"; title: "人脸定位与画质" }
                    Description { text: graph.current.condition || "" }
                    Description {
                        text: graph.current.quality ? "画质  ·  " + graph.current.quality :
                              graph.current.measured ? "画质  ·  未记录明显的光线或细节问题" :
                              graph.chosenDetail >= 0 ? "画质  ·  此位置缺少可用的画质记录" : ""
                        color: graph.current.quality ? "#805426" : "#506859"
                    }
                    Description { text: graph.current.context || ""; color: graph.current.link ? "#92432e" : "#52695e" }
                    StepHeading { number: "2"; title: graph.video ? "模型判分 · 单帧与全片" : "模型判分"; Layout.topMargin: 4 }
                    Repeater {
                        model: graph.current.scores || []
                        delegate: Button {
                            id: score; objectName: "evidenceScore"
                            required property var modelData
                            readonly property bool selectable: modelData.detail >= 0 && !graph.video
                            readonly property bool active: selectable && modelData.detail === graph.report.evidenceDetail
                            readonly property color tint: graph.desk.pigment(modelData.tone)
                            Layout.fillWidth: true; Layout.leftMargin: 34; padding: 10
                            implicitHeight: body.implicitHeight + (graph.compact ? 14 : 18)
                            enabled: selectable
                            Accessible.name: modelData.title + " " + modelData.verdict + " " + modelData.reading
                            onClicked: graph.choose(graph.index, modelData.detail)
                            background: Rectangle {
                                radius: 8
                                color: score.active ? "#eaf2e8" : score.hovered ? "#f1f3ea" : "#f5f4ed"
                                border.color: score.visualFocus ? "#b28a47" : score.active ? "#84a38c" : "#e6e7dc"
                            }
                            contentItem: ColumnLayout {
                                id: body; spacing: graph.compact ? 4 : 6
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 7
                                    Text { text: score.modelData.title; color: "#315544"; font.bold: true; font.pixelSize: 13 }
                                    Text {
                                        text: score.modelData.verdict; color: score.tint; font.pixelSize: 13
                                        Layout.fillWidth: true; horizontalAlignment: Text.AlignRight; wrapMode: Text.Wrap
                                    }
                                }
                                Item {
                                    Layout.fillWidth: true; Layout.preferredHeight: 9
                                    visible: score.modelData.value >= 0
                                    Rectangle {
                                        anchors.verticalCenter: parent.verticalCenter; height: 5; width: parent.width
                                        color: "#d8dfd4"; radius: 3
                                        Rectangle {
                                            height: parent.height; radius: 3; color: score.tint
                                            width: Math.max(0, score.modelData.value) * parent.width
                                        }
                                    }
                                    Rectangle {
                                        x: (parent.width - width) * score.modelData.threshold
                                        height: parent.height; width: 2; color: "#1f352d"
                                    }
                                }
                                RowLayout {
                                    visible: !!score.modelData.reading; Layout.fillWidth: true
                                    Text {
                                        text: score.modelData.reading; color: "#445f51"; font.pixelSize: 12
                                        Layout.fillWidth: true; elide: Text.ElideRight
                                    }
                                    Text {
                                        visible: score.selectable; text: score.active ? "已选" : "切换"
                                        color: "#2c604a"; font.pixelSize: 12; font.bold: score.active
                                    }
                                }
                            }
                        }
                    }
                    Description {
                        font.pixelSize: 12
                        text: !(graph.current.scores || []).length ? "无判分记录，无法判断生成或篡改。人工补标不会改变原检测结论。" :
                              graph.video ? "整段和片段结果来自全片采样。短线标示阈值，模型分不是真假概率。" :
                              "短线标示阈值。模型分不是真假概率，画质提示不参与判分。"
                    }
                    StepHeading { id: reviewStep; number: "3"; title: "人工复核"; Layout.topMargin: 4 }
                    Description { text: (graph.current.notes || []).length ? "" : "此位置暂无复核记录。" }
                    Repeater {
                        model: graph.current.notes || []
                        delegate: Button {
                            id: note; objectName: "evidenceNote"
                            required property var modelData
                            Layout.fillWidth: true; Layout.leftMargin: 34; implicitHeight: 34
                            onClicked: graph.desk.locate(modelData)
                            background: Rectangle { color: note.hovered ? "#e4ecdf" : "#eff2e9"; radius: 6 }
                            contentItem: RowLayout {
                                Text {
                                    text: note.modelData.label; textFormat: Text.PlainText
                                    Layout.fillWidth: true; elide: Text.ElideRight; color: "#315544"; font.pixelSize: 13
                                }
                                Text { text: note.modelData.status + "  ›"; color: "#466d58"; font.pixelSize: 13 }
                            }
                        }
                    }
                }
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; visible: !!text; textFormat: Text.PlainText
                text: graph.desk.feedback; color: "#963e29"; font.pixelSize: 12
            }
            AppButton {
                objectName: "evidenceLocate"; Layout.fillWidth: true; implicitHeight: 40; primary: true
                enabled: !!graph.current.available && photo.status === Image.Ready
                text: {
                    if (graph.video) return "在复核页查看此帧"
                    const task = (graph.current.scores || []).find(row => row.detail === graph.report.evidenceDetail)
                    return task ? "复核" + graph.current.title + " · " + task.title : "在复核页补标人脸"
                }
                onClicked: graph.desk.locate({frame: graph.current.frame, detail: graph.report.evidenceDetail})
            }
        }
    }
}
