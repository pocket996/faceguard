import QtQuick
import QtQuick.Layouts

Item {
    id: card
    property string title: ""
    property string summary: ""
    property string tone: "idle"
    readonly property bool pending: tone === "idle" || tone === "working"
    readonly property color accent: tone === "attention" ? "#9c4129" : tone === "clear" || tone === "located" ? "#245c48" : "#54695d"
    implicitHeight: info.implicitHeight + 6
    ColumnLayout {
        id: info
        width: parent.width; anchors.verticalCenter: parent.verticalCenter; spacing: 9
        RowLayout {
            Layout.fillWidth: true; spacing: 9
            Rectangle {
                width: 7; height: 7; radius: 1; rotation: 45
                color: card.pending ? "#b7995e" : card.accent
            }
            Text {
                text: card.title; color: "#36564a"; Layout.fillWidth: true
                font.pixelSize: card.pending ? 16 : 14; font.bold: card.pending
            }
        }
        Text {
            objectName: "overviewVerdict"
            Layout.fillWidth: true
            text: card.summary
            color: card.accent; font.pixelSize: card.pending ? 13 : 19; font.bold: !card.pending
            wrapMode: Text.Wrap; lineHeight: 1.25
        }
    }
}
