import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

AppComboBox {
    id: choice
    required property var entries
    property string allLabel: ""
    readonly property string key: model[currentIndex]?.key || ""
    function choose(key) {
        currentIndex = model.findIndex(entry => entry.key === key)
    }
    model: allLabel ? [{key: "", label: allLabel}].concat(Array.from(entries)) : entries
    textRole: "label"
    Layout.fillWidth: true
    Layout.preferredWidth: 120
    Layout.preferredHeight: 35
    leftPadding: 11; rightPadding: 27
    indicator: Item {
        x: choice.width - 24; y: (choice.height - height) / 2
        width: 12; height: 8; rotation: choice.popup.visible ? 180 : 0
        Rectangle { width: 8; height: 1.5; y: 3; x: 0; radius: 1; rotation: 42; color: "#52705c" }
        Rectangle { width: 8; height: 1.5; y: 3; x: 5; radius: 1; rotation: -42; color: "#52705c" }
    }
    popup.objectName: objectName + "Popup"
    popup.margins: 8
    popup.width: Math.max(width, 148)
    popup.implicitHeight: Math.min(9, count) * 36 + 12
    popup.y: (Window.window && mapToItem(null, 0, 0).y + height + popup.height + 12 > Window.window.height)
             ? -popup.height - 5 : height + 5
    delegate: ItemDelegate {
        id: option
        required property var modelData
        required property int index
        width: choice.popup.width - 12; height: 36
        highlighted: choice.highlightedIndex === index
        contentItem: Text {
            text: modelData.label; font.pixelSize: 13; color: "#355349"
            elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle { radius: 7; color: option.highlighted ? "#e4ecdf" : "transparent" }
    }
}
