pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: desk
    objectName: "videoSequence"
    signal inspect(int detail)
    signal intervalRequested(int frame, int detail, real first, real last)
    property var initialSelection: null
    readonly property var session: controller.review
    readonly property var dataMap: session.sequenceData
    readonly property var samples: dataMap.samples || []
    readonly property var points: dataMap.points || []
    readonly property var tracks: dataMap.tracks || []
    readonly property var events: dataMap.events || []
    readonly property var intervals: dataMap.intervals || []
    readonly property bool compact: height < 588
    readonly property color ink: "#264e41"
    readonly property color muted: "#566f60"
    readonly property color rust: "#a24229"
    readonly property color amber: "#8a6125"
    readonly property var reasons: ({start:"新位置", cut:"画面变化后重起", ambiguous:"位置重叠，另起轨迹",
                                    invalid:"缺少可靠位置", gap:"间隔过长，另起轨迹",
                                    matched:"相邻位置匹配", "return":"短时缺失后重新关联"})
    property int tab: 0
    property int sampleIndex: -1
    property int detail: -1
    property int spanIndex: -1
    property bool follow: true
    property string failure: ""
    readonly property var sample: samples[sampleIndex] || null
    readonly property var point: points[detail] || null
    readonly property var pair: point?.pair || null
    readonly property var track: point ? tracks.find(t => t.id === point.track) : null
    readonly property var active: events[point ? point.event : sample?.gap ?? -1] || null
    readonly property var span: intervals[spanIndex] || null
    readonly property var currentRange: {
        if (!dataMap.timed || !sample) return null
        if (span) return {start:span.start, end:span.end, center:sample.seconds}
        if (active && active.start >= 0)
            return {start:active.start, end:active.end, center:sample.seconds}
        return {start:Math.max(0,sample.seconds-1), end:Math.min(dataMap.duration,sample.seconds+1), center:sample.seconds}
    }
    readonly property var pins: session.ready && session.reviewFrame === sample?.frame ?
        session.markers.map(marker => Object.assign({}, marker, {
            number: "T" + (points[marker.detail]?.track ?? "?"),
            attention: marker.attention || !!points[marker.detail]?.evidence
        })) : []
    readonly property var visibleRows: {
        if (tab === 2) return intervals
        if (tab === 1) return tracks.filter(t => !trackFilter.key || (trackFilter.key === "flags"
                         ? t.alerts || t.evidence : t.members.length > 1))
        return events.filter(g => !eventFilter.key || eventFilter.key === g.kind)
    }
    readonly property var playable: !dataMap.timed || tab !== 0 ? [] : visibleRows.filter(g => g.start >= 0)
        .map(g => Object.assign({},g,{caption: g.title + (g.track ? "  ·  T"+g.track : "") + "    " + g.label}))
    readonly property int activeRow: visibleRows.findIndex(r => tab === 0 ? active?.id === r.id
                                               : tab === 1 ? r.id === track?.id : r.index === span?.index)
    readonly property bool knownTrack: follow && !!track
    readonly property int step: knownTrack ? point.order : sampleIndex
    readonly property int steps: knownTrack ? track.members.length : samples.length
    spacing: 16

    function focusSample(index, face, interval = -1) {
        const s = samples[index]
        if (!s || !(face < 0 || s.members.includes(face))) return
        if (!session.previewSample(s.frame, face)) {
            failure = session.message || "无法打开采样帧，请核对原片。"
            return
        }
        failure = ""
        detail = face
        sampleIndex = index
        spanIndex = interval
        if (face < 0) follow = false
        Qt.callLater(reveal)
    }
    function pickFace(d) {
        if (points[d]) focusSample(points[d].sample,d)
    }
    function move(delta) {
        const i = step + delta
        if (i < 0 || i >= steps) return
        if (knownTrack) pickFace(track.members[i])
        else focusSample(i, samples[i].peakDetail)
    }
    function chooseGroup(g) {
        if (g.detail >= 0) { pickFace(g.detail); follow = true }
        else focusSample(g.steps[0], -1)
    }
    function selectRow(i) {
        const r = visibleRows[i]
        if (!r) return
        if (tab === 0) chooseGroup(r)
        if (tab === 1) { pickFace(r.peak); follow = true }
        if (tab === 2) {
            const j = r.index
            focusSample(j, samples[j].peakDetail, i)
            follow = false
        }
    }
    function reveal() {
        if (activeRow >= 0 && activeRow < rows.count) rows.positionViewAtIndex(activeRow,ListView.Contain)
    }
    function enterReview(withRange) {
        if (!sample) return
        if (!session.checkSource()) { failure = session.message; return }
        if (withRange && currentRange)
            intervalRequested(sample.frame, detail, currentRange.start, currentRange.end)
        else session.selectReviewFrame(sample.frame,detail)
    }
    function play(index) {
        const g = index >= 0 ? playable[index] : currentRange
        if (!g || !session.checkSource()) { failure = session.message; return }
        // A playlist opens over the current selection. Decode a still only
        // when the reviewer explicitly navigates back to the matching face.
        failure = ""
        player.review(controller.previewUrl, g.center, g.start, g.end)
        player.highlightIndex = index
    }
    function bookmark() {
        return {sample: sampleIndex, detail, span: spanIndex, tab, follow,
                eventKey: eventFilter.key, trackKey: trackFilter.key}
    }
    function openSelection() {
        if (!samples.length) { failure = "这份记录没有可定位的采样帧。"; return }
        const b = initialSelection
        if (b && samples[b.sample]) {
            eventFilter.choose(b.eventKey)
            trackFilter.choose(b.trackKey)
            tab = b.tab
            follow = b.follow
            focusSample(b.sample, b.detail, b.span)
            return
        }
        const d = controller.selectedDetailIndex
        if (points[d]) pickFace(d)
        else focusSample(0,samples[0].members[0] ?? -1)
        tab = events.length ? 0 : 1
    }
    Component.onCompleted: openSelection()
    onTabChanged: {
        if (tab !== 2) spanIndex = -1
        Qt.callLater(reveal)
    }
    Component.onDestruction: if (player.visible) player.close()
    ClipReview {
        id: player
        objectName: "sequencePlayer"
        highlights: desk.playable
        onBrowseRequested: index => desk.play(index)
        onLocateRequested: d => {
            close()
            if (d >= 0) desk.pickFace(d)
        }
    }

    component Note: Text {
        textFormat: Text.PlainText; font.pixelSize: 12; color: desk.muted
        elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
    }
    component Action: AppButton {
        implicitHeight: 34; implicitWidth: contentItem.implicitWidth + 22
    }
    component Rule: Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: "#dfe5d9" }
    component Card: Rectangle {
        color: "#fcfbf7"; border.color: "#dce2d6"; radius: 17
        Layout.fillHeight: true
    }
    Card {
        Layout.fillWidth: true
        ColumnLayout {
            anchors.fill: parent; anchors.margins: desk.compact ? 13 : 17
            spacing: desk.compact ? 7 : 10
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Note {
                    Layout.fillWidth: true
                    text: !desk.sample ? "采样画面" : desk.sample.label + "    帧 " + desk.sample.frame +
                          "   ·   " + (desk.sample.phase === "refinement" ? "局部加采" : desk.sample.phase === "coverage" ? "覆盖采样" : "已采样")
                    font.bold: true; color: desk.ink; font.pixelSize: 15
                }
                Action {
                    objectName: "sequenceHeatmap"; text: "查看热力图"
                    enabled: desk.detail >= 0 && desk.session.ready
                    onClicked: if (desk.session.checkSource()) desk.inspect(desk.detail)
                }
                Action {
                    objectName: "sequenceInterval"; text: "标记与补采"
                    enabled: !!desk.currentRange && desk.session.ready
                    onClicked: desk.enterReview(true)
                }
                Action {
                    objectName: "sequencePlay"; text: desk.span ? "回放间隔" : desk.active ? "回放片段" : "回放前后"
                    primary: true; enabled: !!desk.currentRange && desk.session.ready
                    onClicked: desk.play(-1)
                }
            }
            Rectangle {
                Layout.fillHeight: true; Layout.fillWidth: true; Layout.minimumHeight: 104
                color: "#162b25"; radius: 10; clip: true
                Image {
                    id: frameImage
                    objectName: "sequenceFrame"
                    anchors.fill: parent; fillMode: Image.PreserveAspectFit
                    source: desk.sample && desk.session.reviewFrame === desk.sample.frame ? desk.session.imageUrl : ""
                    cache: false; asynchronous: true
                }
                FaceOverlay {
                    image: frameImage; markers: desk.pins; selectable: true; numberPrefix: ""
                    onPicked: d => { desk.pickFace(d); desk.follow = true; desk.tab = 1 }
                }
                Note {
                    visible: frameImage.status !== Image.Ready
                    anchors.centerIn: parent; width: parent.width - 40; horizontalAlignment: Text.AlignHCenter
                    font.pixelSize: 15; color: "#f5f4e9"; wrapMode: Text.Wrap
                    text: desk.failure || (desk.session.error ? desk.session.message : "正在读取采样画面…")
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Note {
                    Layout.fillWidth: true; font.pixelSize: 13
                    font.bold: true
                    color: desk.point?.alert || desk.point?.evidence ? desk.rust : desk.ink
                    text: !desk.sample ? "未选择采样帧" :
                          !desk.point ? (desk.sample.skipped ? "有 " + desk.sample.skipped + " 张脸未判分" : "本采样点未检出人脸")
                          : "T" + desk.track.id + "  ·  本帧 #" + desk.point.number +
                            "    模型分 " + (desk.point.score === null ? "—" : desk.point.score.toFixed(4)) +
                            "   /   阈值 " + (desk.point.threshold === null ? "—" : desk.point.threshold.toFixed(4))
                }
                Note {
                    text: desk.span ? "取样间隔 " + desk.span.length.toFixed(2) + " 秒" :
                          desk.active ? desk.active.title : desk.point ? "未触发提示" : ""
                    color: desk.active && desk.active.kind !== "gap" ? desk.rust : desk.muted
                }
            }
            Rule {}
            RowLayout {
                spacing: 5
                Action {
                    objectName: "sequenceFollow"; primary: desk.knownTrack
                    text: desk.track ? "跟随 T" + desk.track.id : "跟随轨迹"
                    enabled: !!desk.track
                    onClicked: { desk.spanIndex = -1; desk.follow = true }
                }
                Action {
                    objectName: "sequenceAll"; primary: !desk.knownTrack; text: "全片峰值"
                    onClicked: {
                        desk.follow = false
                        if (desk.sample && desk.detail !== desk.sample.peakDetail)
                            desk.focusSample(desk.sampleIndex, desk.sample.peakDetail, desk.spanIndex)
                    }
                }
                Note {
                    horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true
                    text: (desk.knownTrack ? "轨迹内 " : "全片 ") + (desk.step + 1) + " / " + desk.steps + " 个采样点"
                }
                Action { objectName: "sequencePrev"; text: "上一点"; enabled: desk.step > 0; onClicked: desk.move(-1) }
                Action { objectName: "sequenceNext"; text: "下一点"; enabled: desk.step + 1 < desk.steps; onClicked: desk.move(1) }
            }
            SequenceChart {
                Layout.fillWidth: true; Layout.preferredHeight: desk.compact ? 85 : 108
                points: desk.points; samples: desk.samples
                track: desk.track || null; follow: desk.follow; selected: desk.sampleIndex
                event: desk.span ? ({steps:[desk.span.index,desk.span.index+1],kind:"gap"}) : desk.active
                onPicked: (i,d) => desk.focusSample(i,d)
                onMoved: delta => desk.move(delta)
            }
            Note {
                Layout.fillWidth: true
                text: desk.failure || (desk.session.error ? desk.session.message : "") ||
                      (desk.span ? "色带内为两个采样点之间的空档，需补采后才能查看中间画面的模型判断。" :
                      desk.point ? (desk.reasons[desk.point.reason] || "") + "   ·   红点为单帧提示，金色短线为片段证据，竖线标识画面变化。" :
                      "图上仅显示实际采样，灰色短线表示该处没有可用分数。")
                color: desk.failure || desk.session.error ? desk.rust : desk.muted
            }
        }
    }
    Card {
        Layout.preferredWidth: desk.width < 1150 ? 344 : 392
        ColumnLayout {
            anchors.fill: parent; anchors.margins: desk.compact ? 14 : 17
            spacing: desk.compact ? 8 : 11
            RowLayout {
                Note {
                    text: "复核导航"; font.family: "SimSun"; font.pixelSize: 21; color: desk.ink; font.bold: true
                    Layout.fillWidth: true
                }
                Note { text: desk.samples.length + " 帧  ·  多脸 " + (desk.dataMap.multi || 0) + " 帧" }
            }
            Note {
                Layout.fillWidth: true
                text: "原片段提示 " + (desk.dataMap.windows || 0) + "   ·   单脸提示 " + (desk.dataMap.alerts || 0)
                    + "   ·   画面变化 " + (desk.dataMap.sceneKnown ? desk.dataMap.cuts : "未记录")
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 5
                Repeater {
                    model: ["片段", "轨迹", "间隔"]
                    Action {
                        required property int index
                        required property string modelData
                        objectName: "sequenceTab" + index
                        Layout.fillWidth: true; implicitWidth: 88
                        primary: desk.tab === index; text: modelData + "  " + [desk.events,desk.tracks,desk.intervals][index].length
                        onClicked: desk.tab = index
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                visible: desk.tab !== 2
                CaseChoice {
                    id: eventFilter
                    objectName: "sequenceKind"; visible: desk.tab === 0
                    allLabel: "全部片段"
                    entries: [{key:"window",label:"原片段证据"},{key:"alert",label:"单帧提示"},{key:"gap",label:"未判分与无脸"}]
                    onActivated: rows.positionViewAtBeginning()
                }
                CaseChoice {
                    id: trackFilter
                    objectName: "sequenceTrackFilter"; visible: desk.tab === 1
                    allLabel: "全部复核轨迹"
                    entries: [{key:"flags",label:"含提示或片段证据"},{key:"linked",label:"跨多个采样点"}]
                    onActivated: rows.positionViewAtBeginning()
                }
                Action {
                    objectName: "sequenceBrowse"; visible: desk.tab === 0
                    text: "依次回放"; enabled: desk.playable.length > 0
                    onClicked: desk.play(0)
                }
                Action {
                    objectName: "sequencePeak"; visible: desk.tab === 1; text: "定位峰值"
                    enabled: !!desk.track; onClicked: desk.pickFace(desk.track.peak)
                }
            }
            Note {
                Layout.fillWidth: true; font.pixelSize: 12; wrapMode: Text.Wrap
                text: desk.tab === 0 ? "按轨迹拆看片段证据。相邻单帧提示合并展示，未判分项单列。" :
                      desk.tab === 1 ? "点轨迹查看最高分所在帧。T 编号只表示临时位置关联，可能断开或串联。" :
                      "按间隔从长到短排列。选择后可回放或补采，空档本身不表示异常。"
            }
            Rule {}
            ListView {
                id: rows
                objectName: "sequenceRows"
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                model: desk.visibleRows; spacing: 3
                readonly property int slotsVisible: Math.max(1, Math.floor((height + spacing) / (desk.compact ? 60 : 69)))
                readonly property real rowHeight: Math.max(54, (height + spacing) / slotsVisible - spacing)
                boundsBehavior: Flickable.StopAtBounds
                snapMode: ListView.SnapToItem
                ScrollBar.vertical: ScrollBar {}
                delegate: ItemDelegate {
                    id: entry
                    required property int index
                    required property var modelData
                    readonly property var row: modelData
                    readonly property bool selected: desk.activeRow === index
                    readonly property bool risk: desk.tab === 0 ? row.kind !== "gap" : !!row.alerts || !!row.evidence
                    readonly property int n: desk.tab === 1 ? (row.members?.length || 0) : (row.steps?.length || 0)
                    objectName: "sequenceRow" + index
                    width: rows.width - 10; height: rows.rowHeight
                    hoverEnabled: true
                    onClicked: desk.selectRow(index)
                    background: Rectangle {
                        radius: 8; color: entry.selected ? "#e5eee2" : entry.hovered ? "#eef2ea" : "transparent"
                        border.color: entry.visualFocus ? "#b39860" : "transparent"
                        Rectangle {
                            visible: entry.selected
                            anchors.verticalCenter: parent.verticalCenter
                            height: parent.height - 22; width: 3; radius: 1
                            color: desk.ink
                        }
                    }
                    contentItem: ColumnLayout {
                        spacing: 4
                        RowLayout {
                            Note {
                                Layout.fillWidth: true; font.pixelSize: 14; font.bold: true
                                color: entry.risk ? desk.rust : desk.ink
                                text: desk.tab === 0 ? (entry.row.title || "") + (entry.row.track ? "  ·  T" + entry.row.track : "")
                                     : desk.tab === 1 ? "T" + entry.row.id + "    " + entry.n + " 个点"
                                     : "间隔 " + Number(entry.row.length || 0).toFixed(3) + " 秒"
                            }
                            Note {
                                text: desk.tab === 0 ? entry.n + " 帧" : desk.tab === 1 ?
                                      (desk.reasons[entry.row.reason] || "") : "查看起点"
                            }
                        }
                        RowLayout {
                            Note {
                                Layout.fillWidth: true
                                text: desk.tab === 0 ? (entry.row.label || "") :
                                      desk.tab === 1 ? entry.row.first + (entry.n > 1 ? " – " + entry.row.last : "") :
                                      Number(entry.row.start || 0).toFixed(3) + " – " + Number(entry.row.end || 0).toFixed(3) + " 秒"
                            }
                            Note {
                                readonly property var score: desk.tab === 1 ? desk.points[entry.row.peak]?.score : entry.row.peak
                                text: desk.tab === 2 || score === undefined || score === null ? "" : "峰值 " + score.toFixed(3)
                            }
                        }
                    }
                }
                Note {
                    visible: !rows.count; anchors.centerIn: parent
                    width: parent.width - 18; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                    text: desk.tab === 2 ? "没有可按秒定位的采样空档" :
                          desk.tab === 1 ? "没有符合条件的轨迹" : "没有符合条件的复核片段"
                }
            }
            Rule {}
            RowLayout {
                visible: desk.tab === 0 && !!desk.pair && desk.activeRow >= 0
                Layout.fillWidth: true
                Note {
                    Layout.fillWidth: true; color: desk.amber
                    text: desk.pair ? "配对均分 " + desk.pair.mean.toFixed(4) + "  /  片段阈值 " + desk.pair.threshold.toFixed(4) : ""
                }
                Action {
                    objectName: "sequencePair"; text: "定位配对帧"
                    onClicked: desk.pickFace(desk.pair.other)
                }
            }
            RowLayout {
                visible: desk.tab === 0 && !!desk.active && desk.activeRow >= 0
                Layout.fillWidth: true
                readonly property var steps: desk.active?.steps || []
                readonly property int at: steps.indexOf(desk.sampleIndex)
                function stepTo(i) {
                    if (i < 0 || i >= steps.length) return
                    desk.focusSample(steps[i], desk.active.members[i] ?? -1)
                }
                Action {
                    objectName: "sequencePriorEvidence"; text: "前一帧"; enabled: parent.at > 0
                    onClicked: parent.stepTo(parent.at - 1)
                }
                Note {
                    Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter
                    text: "片段内 " + (parent.at + 1) + " / " + parent.steps.length
                }
                Action {
                    objectName: "sequenceNextEvidence"; text: "后一帧"; enabled: parent.at + 1 < parent.steps.length
                    onClicked: parent.stepTo(parent.at + 1)
                }
            }
            Note {
                Layout.fillWidth: true; wrapMode: Text.Wrap; lineHeight: 1.18
                color: !desk.dataMap.timed || desk.dataMap.unresolved ? desk.amber : desk.muted
                text: !desk.dataMap.timed ? "采样时间不完整，按帧号查看，无法按秒回放或补采。"
                    : desk.dataMap.unresolved ? desk.dataMap.unresolved + " 个原片段缺少可靠配对信息，未指定人脸。"
                    : "图中仅有采样点读数。轨迹编号不代表身份，画面变化位置与时间为近似值。"
            }
        }
    }
}
