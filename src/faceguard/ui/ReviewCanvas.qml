import QtQuick
import QtQuick.Controls

Rectangle {
    id: canvas
    objectName: "reviewCanvas"
    color: "#e8ebe1"; radius: 12; clip: true
    readonly property var review: controller.review
    property bool drawing: false
    property var draft: ({})
    property string hint: ""
    property real zoom: 1
    readonly property bool hasDraft: draft.w !== undefined
    readonly property bool ready: image.status === Image.Ready && review.ready
    readonly property bool extra: ["region", "interval"].indexOf(review.currentNote.kind) >= 0
    function resetDraw() { drawing = false; draft = ({}); hint = "" }
    function fit() { zoom = 1; resetDraw() }
    function revealSelection() {
        if (!ready || zoom <= 1 || drawing) return
        const box = review.regions.find(b => b.selected) || review.markers.find(b => b.selected)
        if (!box) return
        viewport.cancelFlick()
        const cx = plane.x + (box.x + box.w/2) * plane.width
        const cy = plane.y + (box.y + box.h/2) * plane.height
        viewport.contentX = Math.max(0, Math.min(viewport.contentWidth - viewport.width, cx - viewport.width/2))
        viewport.contentY = Math.max(0, Math.min(viewport.contentHeight - viewport.height, cy - viewport.height/2))
    }
    onReadyChanged: if (ready) Qt.callLater(revealSelection)
    function toggleDraw() {
        if (drawing) resetDraw()
        else { drawing = true; draft = ({}); hint = "" }
    }
    Connections {
        target: canvas.review
        function onOpenRequested() { canvas.resetDraw(); Qt.callLater(canvas.revealSelection) }
        function onContextChanged() { canvas.fit() }
    }
    Flickable {
        id: viewport
        anchors.fill: parent; anchors.margins: 7; clip: true
        contentWidth: width * canvas.zoom; contentHeight: height * canvas.zoom
        interactive: !canvas.drawing && canvas.zoom > 1
        boundsBehavior: Flickable.StopAtBounds
        onContentWidthChanged: contentX = Math.max(0, (contentWidth-width)/2)
        onContentHeightChanged: contentY = Math.max(0, (contentHeight-height)/2)
        Image {
            id: image; objectName: "reviewImage"
            width: viewport.contentWidth; height: viewport.contentHeight
            asynchronous: true; cache: false; sourceSize.width: 2560
            autoTransform: true; fillMode: Image.PreserveAspectFit
            source: canvas.visible ? canvas.review.imageUrl : ""
        }
        FaceOverlay {
            id: overlay
            image: image; markers: canvas.review.markers
            showPoints: canvas.review.currentNote.kind === "region"
            selectable: !canvas.drawing && !canvas.extra
            onPicked: function(index) { canvas.review.selectDetail(index) }
        }
        Item {
            id: plane; objectName: "reviewImageBounds"
            x: overlay.x; y: overlay.y; width: overlay.width; height: overlay.height
            visible: canvas.ready
            component Mark: Item {
                id: shape
                required property var box
                property bool selected: false
                property string caption: ""
                x: box.x * plane.width; y: box.y * plane.height
                width: box.w * plane.width; height: box.h * plane.height
                Canvas {
                    id: border
                    anchors.fill: parent
                    onWidthChanged: requestPaint()
                    onHeightChanged: requestPaint()
                    onPaint: {
                        let c = getContext("2d")
                        c.reset()
                        if (width < 4 || height < 4) return
                        c.fillStyle = shape.selected ? "#25ffe0a3" : "#1514372f"
                        c.fillRect(0, 0, width, height)
                        c.setLineDash([6, 3])
                        c.lineWidth = 4; c.strokeStyle = "#243e33"
                        c.strokeRect(2, 2, width-4, height-4)
                        c.lineWidth = 2; c.strokeStyle = shape.selected ? "#ffdc80" : "#ffffe9"
                        c.strokeRect(2, 2, width-4, height-4)
                    }
                    Connections { target: shape; function onSelectedChanged() { border.requestPaint() } }
                }
                Rectangle {
                    id: flag
                    x: Math.min(0, plane.width-shape.x-width)
                    y: shape.y >= height ? 1-height : 0
                    width: label.implicitWidth+12; height: 21; radius: 5
                    color: shape.selected ? "#7b5115" : "#495d51"
                    Text { id: label; anchors.centerIn: parent; color: "#fff8e3"; text: shape.caption; font.pixelSize: 12 }
                }
            }
            Repeater {
                model: canvas.review.regions
                Mark {
                    required property var modelData
                    objectName: "manualBox"
                    box: modelData; selected: modelData.selected
                    caption: modelData.number ? "补标 " + modelData.number : "补查区域"
                    MouseArea {
                        anchors.fill: parent; enabled: !canvas.drawing && !canvas.extra
                        cursorShape: Qt.PointingHandCursor
                        onClicked: canvas.review.focusNote(parent.modelData.id)
                    }
                }
            }
            Mark {
                visible: canvas.hasDraft
                selected: true; caption: "选区"
                box: canvas.hasDraft ? canvas.draft : ({x:0, y:0, w:0, h:0})
            }
            MouseArea {
                id: draw; objectName: "drawReviewRect"
                anchors.fill: parent; enabled: canvas.drawing; preventStealing: true
                cursorShape: Qt.CrossCursor
                property real sx: 0
                property real sy: 0
                function update(x, y) {
                    const ex = Math.max(0, Math.min(width, x)), ey = Math.max(0, Math.min(height, y))
                    canvas.draft = {x:Math.min(sx, ex)/width, y:Math.min(sy, ey)/height,
                                    w:Math.abs(ex-sx)/width, h:Math.abs(ey-sy)/height}
                }
                onPressed: function(m) { sx=m.x; sy=m.y; canvas.draft=({}); canvas.hint="" }
                onPositionChanged: function(m) { if (pressed) update(m.x,m.y) }
                onReleased: function(m) {
                    update(m.x,m.y)
                    if (canvas.draft.w*width < 8 || canvas.draft.h*height < 8) {
                        canvas.draft=({})
                        canvas.hint="选区太小，请重新拖动框选。"
                    }
                }
                onCanceled: canvas.draft=({})
            }
        }
    }
    Text {
        anchors.centerIn: parent; visible: !canvas.ready; width: parent.width - 40
        horizontalAlignment: Text.AlignHCenter; color: "#556b60"; wrapMode: Text.Wrap
        text: canvas.review.error ? canvas.review.message : image.status === Image.Error ? "原画面无法读取" : "正在读取画面…"
    }
}
