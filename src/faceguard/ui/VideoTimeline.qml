pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: timeline
    property bool reviewMode: false
    objectName: reviewMode ? "reviewVideoTimeline" : "videoTimeline"
    implicitHeight: reviewMode ? 76 : 106
    visible: samples.length > 0
    readonly property var dataMap: controller.videoTimeline
    readonly property var samples: dataMap.samples
    readonly property var order: dataMap.order
    readonly property var alerts: dataMap.alerts
    readonly property var review: dataMap.review
    readonly property var highlights: dataMap.highlights || []
    readonly property int current: reviewMode ? controller.review.selectedDetailIndex : controller.selectedDetailIndex
    readonly property int currentFrame: reviewMode ? controller.review.reviewFrame : -1
    readonly property int selectedSample: samples.findIndex(s => reviewMode ? currentFrame === s.frame
                                                           : current >= s.first && current < s.first + s.count)
    readonly property real cursorPosition: {
        if (selectedSample >= 0) return samples[selectedSample].position
        if (!reviewMode || samples.length < 2) return -1
        const start = samples[0].frame, end = samples[samples.length - 1].frame
        return currentFrame >= start && currentFrame <= end && end > start ? (currentFrame - start) / (end - start) : -1
    }
    readonly property int hoverSample: track.containsMouse ? nearest(track.mouseX) : -1
    readonly property color jade: "#537c69"
    readonly property color clay: "#a04a32"
    readonly property color muted: "#657666"

    function nearest(px) {
        let closest = -1, distance = Infinity
        for (let i = 0; i < samples.length; ++i) {
            const gap = Math.abs(px - track.pixel(samples[i]))
            if (gap < distance) { distance = gap; closest = i }
        }
        return closest
    }

    function jump(detail) {
        if (!reviewMode) { controller.selectDetail(detail); return }
        const s = samples.find(point => detail >= point.first && detail < point.first + point.count)
        if (s) controller.review.selectReviewFrame(s.frame, detail)
    }

    function selectSample(i) {
        const s = samples[i]
        if (!s) return
        if (!s.count) {
            if (!controller.review.selectReviewFrame(s.frame, -1))
                controller.showError(controller.review.message || "无法定位到这一采样帧。")
            return
        }
        // Start with the first flagged face. Repeated clicks visit every face in that frame.
        const target = i === selectedSample && current >= s.first ? s.first + (current - s.first + 1) % s.count
                                           : s.alerts.length ? s.alerts[0] : s.first
        if (target !== current) jump(target)
    }

    function step(delta) {
        if (reviewMode) {
            let i = samples.findIndex(s => s.frame >= currentFrame)
            if (i < 0) i = samples.length
            if (delta < 0 || selectedSample >= 0) i += delta
            selectSample(i)
            return
        }
        const index = order.indexOf(current)
        const target = order[index < 0 ? (delta > 0 ? 0 : order.length - 1) : index + delta]
        if (target !== undefined) controller.selectDetail(target)
    }

    function nextTarget(targets) {
        if (!targets.length) return
        for (const detail of targets) {
            const point = samples.find(s => detail >= s.first && detail < s.first + s.count)
            if (!point) continue
            const frame = reviewMode ? currentFrame : selectedSample < 0 ? -1 : samples[selectedSample].frame
            if (point.frame > frame || (point.frame === frame && detail > current)) {
                jump(detail)
                return
            }
        }
        if (targets[0] !== current) jump(targets[0])
    }

    RowLayout {
        anchors.left: parent.left; anchors.right: parent.right; height: 30; spacing: 10
        Text {
            text: (timeline.reviewMode ? "原采样 " : "采样风险 · ") + timeline.samples.length + " 帧"
            color: "#355349"; font.pixelSize: 13; font.bold: true
        }
        Text {
            objectName: timeline.reviewMode ? "reviewRiskReadout" : "riskReadout"
            readonly property var point: timeline.samples[timeline.hoverSample >= 0 ? timeline.hoverSample : timeline.selectedSample]
            Layout.fillWidth: true; elide: Text.ElideRight
            text: {
                if (!point) return timeline.currentFrame >= 0 ? "帧 " + timeline.currentFrame +
                    (controller.review.addedFrame ? " · 本次补采" : " · 原检测未采样") : "点击任一刻度查看采样画面"
                const score = typeof point.peak === "number" ? "单脸最高 " + (100 * point.peak).toFixed(1) + "/100" : ""
                const people = point.count ? score || point.count + " 张已分类" : point.skipped ? point.skipped + " 张未分类" : "未找到人脸"
                const evidence = point.evidence.length ? " · 片段证据" : ""
                const flagged = point.alerts.length ? " · " + point.alerts.length + " 张提示" : ""
                const skipped = point.count && point.skipped ? " · 另有 " + point.skipped + " 张未分类" : ""
                return point.label + "  /  " + people + evidence + flagged + skipped
            }
            color: timeline.muted; font.pixelSize: 12
        }
        AppButton {
            objectName: timeline.reviewMode ? "reviewNextWindow" : "nextReviewWindow"
            visible: timeline.review.length > 0
            enabled: timeline.review.length > 1 || timeline.review[0] !== timeline.current
            text: timeline.review.length > 1 ? "下一片段" : "定位片段"
            implicitHeight: 30; implicitWidth: 84
            onClicked: timeline.nextTarget(timeline.review)
        }
        AppButton {
            objectName: timeline.reviewMode ? "reviewNextFaceAlert" : "nextFaceAlert"
            visible: timeline.alerts.length > 0
            enabled: timeline.alerts.length > 1 || timeline.alerts[0] !== timeline.current
            text: "下一张提示人脸"; implicitHeight: 30; implicitWidth: 116
            onClicked: timeline.nextTarget(timeline.alerts)
        }
    }

    MouseArea {
        id: track
        objectName: timeline.reviewMode ? "reviewTimelineTrack" : "timelineTrack"
        anchors.left: parent.left; anchors.right: parent.right; y: 32; height: timeline.height - 52
        hoverEnabled: true; activeFocusOnTab: timeline.samples.length > 0
        cursorShape: Qt.PointingHandCursor
        Accessible.name: timeline.reviewMode ? "视频时间轴，左右键切换采样帧" : "视频时间轴，左右键切换人脸"
        ToolTip.visible: containsMouse && !pressed && timeline.samples.length > 0
        ToolTip.delay: 1000
        ToolTip.text: "每根柱表示一个采样帧，柱高按该帧最高单脸分显示。分数并非概率。\n"
                      + "点击就近定位，重复点击切换同帧人脸。无脸和未分类帧在人工复核中打开。\n"
                      + "左右键切换" + (timeline.reviewMode ? "采样帧" : "人脸") + "，下键跳到提示人脸，上键跳到复核片段。"
        Keys.onLeftPressed: timeline.step(-1)
        Keys.onRightPressed: timeline.step(1)
        Keys.onDownPressed: timeline.nextTarget(timeline.alerts)
        Keys.onUpPressed: timeline.nextTarget(timeline.review)
        Keys.onPressed: function(event) {
            if (event.key !== Qt.Key_Home && event.key !== Qt.Key_End) return
            const first = event.key === Qt.Key_Home
            if (timeline.reviewMode || !timeline.order.length)
                timeline.selectSample(first ? 0 : timeline.samples.length - 1)
            else timeline.jump(timeline.order[first ? 0 : timeline.order.length - 1])
            event.accepted = true
        }
        onClicked: function(mouse) {
            forceActiveFocus()
            timeline.selectSample(timeline.nearest(mouse.x))
        }
        function pixel(point) { return Math.round(5 + point.position * (width - 10)) }
        Rectangle {
            anchors.fill: parent; radius: 5; color: timeline.reviewMode ? "transparent" : "#f1f2ea"
            border.color: track.activeFocus ? "#b39a64" : "transparent"
        }
        Rectangle {
            visible: !timeline.reviewMode && timeline.hoverSample >= 0
            x: visible ? track.pixel(timeline.samples[timeline.hoverSample]) - 5 : 0
            width: 10; height: track.height; radius: 4; color: "#196c856a"
        }
        Repeater {
            model: timeline.samples
            Rectangle {
                required property var modelData
                readonly property var point: modelData
                readonly property bool flagged: point.alerts.length > 0
                readonly property bool hasScore: typeof point.peak === "number"
                readonly property real score: hasScore ? point.peak : -1
                objectName: timeline.reviewMode ? "reviewRiskMark" : "riskMark"
                width: timeline.samples.length > 96 ? 2 : timeline.samples.length > 52 || timeline.reviewMode ? 3 : 5
                radius: 1.5
                x: track.pixel(point) - Math.floor(width / 2); y: track.height - 4 - height
                height: hasScore ? 4 + Math.round((track.height - 17) * score)
                                 : point.count ? 6 : point.skipped ? 5 : 3
                color: flagged ? timeline.clay : point.count ? timeline.jade : point.skipped ? "#92691d" : "#a4ada2"
                z: flagged || point.evidence.length ? 1 : 0
                Rectangle {
                    visible: parent.point.evidence.length > 0
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: -4
                    width: 7; height: 3; radius: 1; color: "#813722"
                }
                Rectangle {
                    visible: parent.point.skipped > 0 && parent.point.count > 0
                    y: parent.height + 1; width: parent.width; height: 2; radius: 1; color: "#92691d"
                }
            }
        }
        Rectangle {
            visible: timeline.cursorPosition >= 0; z: 2
            width: 6; height: 6; radius: 1; rotation: 45; y: 1; color: "#89692c"
            x: visible ? Math.round(5 + timeline.cursorPosition * (track.width - 10)) - 3 : 0
            Behavior on x { enabled: !controller.reducedMotion && timeline.visible; NumberAnimation { duration: 110 } }
        }
        Rectangle {
            visible: timeline.hoverSample >= 0; z: 3
            width: 6; height: 2; radius: 1; y: track.height - 2; color: "#355349"
            x: visible ? track.pixel(timeline.samples[timeline.hoverSample]) - 3 : 0
        }
    }

    RowLayout {
        anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
        Text { text: timeline.samples.length ? timeline.samples[0].label : ""; color: timeline.muted; font.pixelSize: 11 }
        Item { Layout.fillWidth: true }
        Row {
            spacing: timeline.width < 680 ? 7 : 12
            Repeater {
                model: ["当前帧", "单脸提示", "未提示", "有脸未分类", "未找到脸", "片段证据",
                        timeline.width >= 640 ? "留白未采样 · 分数非概率" : "留白未采样"]
                Row {
                    id: legend
                    required property int index
                    required property string modelData
                    visible: (index !== 5 || timeline.review.length > 0) && (index !== 6 || !timeline.reviewMode)
                    spacing: 5
                    Rectangle {
                        visible: legend.index !== 6
                        width: legend.index === 0 ? 6 : legend.index === 5 ? 7 : 3
                        height: [6, 13, 9, 7, 5, 3, 0][legend.index]; radius: 1
                        anchors.verticalCenter: parent.verticalCenter; rotation: legend.index === 0 ? 45 : 0
                        color: ["#89692c", timeline.clay, timeline.jade, "#92691d", "#a4ada2", "#813722", "transparent"][legend.index]
                    }
                    Text { text: legend.modelData; color: timeline.muted; font.pixelSize: 11 }
                }
            }
        }
        Item { Layout.fillWidth: true }
        Text { text: timeline.samples.length > 1 ? timeline.samples[timeline.samples.length - 1].label : ""; color: timeline.muted; font.pixelSize: 11 }
    }
}
