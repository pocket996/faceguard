import QtQuick
import QtQuick.Controls

Button {
    id: button
    property bool primary: false
    property bool quiet: false
    implicitHeight: 44
    implicitWidth: Math.max(90, contentItem.implicitWidth + 34)
    hoverEnabled: true
    font.family: "Microsoft YaHei UI"
    font.pixelSize: 13
    padding: 12
    contentItem: Text {
        text: button.text
        font: button.font
        color: !button.enabled ? "#737f75" : button.primary ? "#fcfbf7" : "#294f42"
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
    }
    background: Rectangle {
        radius: 9
        color: !button.enabled ? (button.quiet ? "transparent" : "#e8ebe4") : button.primary ? (button.down ? "#163d32" : button.hovered ? "#3b715e" : "#265646") : (button.hovered ? "#e5eadf" : button.quiet ? "transparent" : "#fcfbf7")
        border.width: button.visualFocus ? 2 : button.primary || button.quiet ? 0 : 1
        border.color: button.activeFocus ? "#9c8758" : "#d9ddd1"
        Behavior on color { enabled: !controller.reducedMotion; ColorAnimation { duration: 120 } }
    }
    HoverHandler { cursorShape: button.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
}
