pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls

Item {
    id: chart
    objectName: "sequenceChart"
    required property var samples
    required property var points
    required property var track
    required property int selected
    required property var event
    required property bool follow
    signal picked(int sample, int detail)
    signal moved(int delta)
    implicitHeight: 104
    readonly property bool single: follow && !!track
    readonly property bool zoomed: single && track.members.length > 1
    readonly property int first: zoomed ? points[track.members[0]].sample : 0
    readonly property int last: zoomed ? points[track.members[track.members.length - 1]].sample : samples.length - 1
    readonly property var values: {
        const result = []
        const bySample = new Map()
        if (single) {
            for (const i of track.members) bySample.set(points[i].sample, points[i])
        }
        const start = samples[first]?.position ?? 0
        const span = (samples[last]?.position ?? 1) - start
        for (const sample of samples) {
            const p = single ? bySample.get(sample.index) : points[sample.peakDetail]
            const position = span > 0 ? (sample.position - start) / span : .5
            result.push({position, sample, point: p})
        }
        return result
    }
    readonly property real threshold: {
        const known = values.filter(v => v.point && v.point.threshold !== null)
        return known.length && known.every(v => v.point.threshold === known[0].point.threshold)
               ? known[0].point.threshold : -1
    }
    readonly property int hovered: cursor.containsMouse ? nearest(cursor.mouseX) : -1
    readonly property var hover: values[hovered] || null
    function nearest(x) {
        const pos = (x - plot.x - 5) / Math.max(1, plot.width - 10)
        let best = -1, distance = Infinity
        for (let i=0; i<values.length; i++) {
            const v = values[i]
            if (single && !v.point) continue
            if (Math.abs(v.position - pos) < distance) {
                distance = Math.abs(v.position - pos)
                best = i
            }
        }
        return best
    }
    function tooltip() {
        if (!hover) return ""
        const p = hover.point
        return hover.sample.label + "  ·  " + (p ? "轨迹 T" + p.track + "   " +
                  (p.score === null ? "缺少读数" : p.score.toFixed(4)) +
                  (p.alert ? "  单帧提示" : "") + (p.evidence ? "  片段证据" : "")
                  : hover.sample.skipped ? "有脸未判分" : "未检出脸")
    }
    activeFocusOnTab: true
    Accessible.name: "按时间排列的采样分数，左右键移动"
    Keys.onLeftPressed: moved(-1)
    Keys.onRightPressed: moved(1)
    onValuesChanged: plot.requestPaint()
    onSelectedChanged: plot.requestPaint()
    onHoveredChanged: plot.requestPaint()
    onEventChanged: plot.requestPaint()
    Rectangle {
        anchors.fill: parent; radius: 9; color: "#f0f3ec"
        border.color: chart.activeFocus ? "#b49962" : "#e1e8db"
    }
    Canvas {
        id: plot
        anchors.fill: parent; anchors.leftMargin: 33; anchors.rightMargin: 12
        anchors.topMargin: 5; anchors.bottomMargin: 19
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            const space = height - 20
            const x = v => 5 + (width-10) * v.position
            const y = score => 6 + space * (1 - score)
            function line(a,b,c,d,tint,w) {
                ctx.strokeStyle = tint; ctx.lineWidth = w; ctx.beginPath()
                ctx.moveTo(a,b); ctx.lineTo(c,d); ctx.stroke()
            }
            if (chart.event && chart.event.steps.length && chart.values.length) {
                const steps = chart.event.steps
                const a = x(chart.values[steps[0]]), b = x(chart.values[steps[steps.length-1]])
                ctx.fillStyle = chart.event.kind === "gap" ? "#e0e4dc" : "#f2e5cd"
                ctx.fillRect(a-4,0,b-a+8,height)
            }
            for (const score of [0, .5, 1]) line(0,y(score),width,y(score),"#d8e0d7",1)
            if (chart.threshold >= 0)
                for (let i=0; i<width; i+=8) line(i,y(chart.threshold),i+4,y(chart.threshold),"#ae6844",1)
            let last = null
            for (const v of chart.values) {
                if (v.position < 0 || v.position > 1) continue
                const cx = x(v)
                if (v.sample.cut) line(cx,0,cx,height,"#b9ab96",1.2)
                const p = v.point
                if (!p || p.score === null) {
                    if (!chart.single) line(cx,height-6,cx,height-1,"#86938a",2)
                    last = null
                    continue
                }
                const cy = y(p.score)
                if (last && p.track === last.point.track && !v.sample.cut && !v.sample.breakBefore)
                    line(x(last),y(last.point.score),cx,cy,"#698977",1.35)
                ctx.fillStyle = p.alert ? "#ae4428" : "#356b57"
                ctx.beginPath(); ctx.arc(cx,cy,p.alert ? 3.4 : 2.3,0,2*Math.PI); ctx.fill()
                if (p.evidence || (!chart.single && v.sample.evidence)) {
                    ctx.fillStyle = "#a37025"; ctx.fillRect(cx-2,height-6,4,5)
                }
                last = v
            }
            if (chart.hover) line(x(chart.hover),0,x(chart.hover),height,"#819b8d",1)
            const selected = chart.values[chart.selected]
            if (selected) {
                const cx = x(selected)
                line(cx,0,cx,height,"#284c42",1.5)
                if (selected.point && selected.point.score !== null) {
                    ctx.beginPath(); ctx.arc(cx,y(selected.point.score),5,0,2*Math.PI)
                    ctx.strokeStyle = "#203f34"; ctx.lineWidth = 2; ctx.stroke()
                }
            }
        }
    }
    component Tick: Text { color: "#61766a"; font.pixelSize: 11 }
    Tick { x: 9; y: 4; text: "1.0" }
    Tick { x: 9; y: plot.height-16; text: "0.0" }
    Tick { x: plot.x; y: parent.height-18; text: chart.samples[chart.first]?.label || "" }
    Tick { anchors.right: plot.right; y: parent.height-18; text: chart.samples[chart.last]?.label || "" }
    MouseArea {
        id: cursor
        anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
        onClicked: mouse => {
            chart.forceActiveFocus()
            const v = chart.values[chart.nearest(mouse.x)]
            if (v) chart.picked(v.sample.index, v.point?.detail ?? -1)
        }
        ToolTip.visible: containsMouse && chart.hovered >= 0
        ToolTip.text: chart.tooltip()
    }
}
