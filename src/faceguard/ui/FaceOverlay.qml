import QtQuick
import QtQuick.Controls

// Match the painted image, including the letterboxing inside a zoomed viewport.
Item {
    id: faceLayer
    property Image image: null
    property rect videoRect: Qt.rect(0, 0, 0, 0)
    property bool numbered: true
    property string numberPrefix: compact ? "" : "#"
    required property var markers
    property bool showPoints: false
    property bool selectable: false
    property bool compact: false
    signal picked(int detail)
    x: image ? image.x + (image.width - image.paintedWidth) / 2 : videoRect.x
    y: image ? image.y + (image.height - image.paintedHeight) / 2 : videoRect.y
    width: image ? image.paintedWidth : videoRect.width
    height: image ? image.paintedHeight : videoRect.height
    visible: image ? image.status === Image.Ready : width > 0 && height > 0
    Repeater {
        model: faceLayer.markers
        Item {
            id: box
            objectName: "faceMarker"
            required property var modelData
            readonly property int detailIndex: modelData.detail
            readonly property bool highlighted: modelData.selected || pointer.containsMouse
            readonly property color pigment: faceLayer.compact ? "#235549" : modelData.attention ? "#a03f24" : "#235549"
            x: faceLayer.width * modelData.x; y: faceLayer.height * modelData.y
            width: faceLayer.width * modelData.w; height: faceLayer.height * modelData.h
            Rectangle {
                anchors.fill: parent; radius: Math.min(6, width / 6)
                color: "transparent"; border.width: box.highlighted ? 3 : 2; border.color: box.pigment
                Rectangle {
                    anchors.fill: parent; anchors.margins: box.highlighted ? 2 : 1
                    radius: Math.max(0, parent.radius - 1); color: "transparent"
                    border.color: box.highlighted ? "#ffe098" : "#f0fffbef"
                }
            }
            Rectangle {
                id: label
                visible: faceLayer.numbered
                x: Math.min(0, faceLayer.width - box.x - width)
                y: box.y >= height ? 1 - height : 0
                width: number.implicitWidth + (faceLayer.compact ? 9 : 14)
                height: faceLayer.compact ? 16 : 22; radius: 4
                color: box.pigment
                Text {
                    id: number; anchors.centerIn: parent
                    text: faceLayer.numberPrefix + box.modelData.number
                    color: box.highlighted ? "#ffe3a7" : "#ffffff"
                    font.pixelSize: faceLayer.compact ? 10 : 12; font.bold: true
                }
            }
            MouseArea {
                id: pointer
                y: label.y; width: Math.max(box.width, label.width); height: Math.max(box.height - y, label.height)
                enabled: faceLayer.selectable
                hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                Accessible.name: "查看人脸 " + box.modelData.number
                onClicked: faceLayer.picked(box.modelData.detail)
            }
            Repeater {
                model: faceLayer.showPoints ? box.modelData.points : []
                Rectangle {
                    required property var modelData
                    objectName: "faceLandmark"
                    x: modelData.x * faceLayer.width - box.x - width / 2
                    y: modelData.y * faceLayer.height - box.y - height / 2
                    width: 6; height: 6; radius: 3
                    color: "#ffdb81"; border.color: "#173f33"
                }
            }
        }
    }
}
