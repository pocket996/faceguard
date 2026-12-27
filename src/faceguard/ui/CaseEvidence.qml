import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: evidence
    objectName: "caseEvidence"
    required property string caseId
    property real maximumHeight: 260
    property bool expanded: false
    property bool zoomed: false
    property bool requested: false
    readonly property var preview: controller.cases.preview
    readonly property bool active: visible && expanded && requested && !!caseId
    readonly property bool ready: active && !preview.loading && picture.status === Image.Ready
    readonly property bool loading: active && (preview.loading || picture.status === Image.Loading)
    readonly property rect region: {
        const b = preview.box
        if (!b || ![b.x, b.y, b.w, b.h].every(Number.isFinite)) return Qt.rect(0, 0, 0, 0)
        const x = Math.max(0, b.x), y = Math.max(0, b.y)
        return Qt.rect(x, y, Math.max(0, Math.min(1, b.x + b.w) - x),
                             Math.max(0, Math.min(1, b.y + b.h) - y))
    }
    readonly property bool hasBox: ready && region.width > 0 && region.height > 0
    readonly property real magnification: hasBox ? Math.max(1, Math.min(24,
        stage.width / (picture.fitWidth * region.width * 1.35),
        stage.height / (picture.fitHeight * region.height * 1.35))) : 1
    Layout.fillWidth: true
    spacing: 7

    function release() {
        zoomed = false
        if (!requested) return
        requested = false
        if (typeof controller !== "undefined" && controller?.cases) controller.cases.clearPreview()
    }
    function load() {
        release()
        if (!visible || !expanded || !caseId) return
        requested = true
        controller.cases.previewCase(caseId)
    }
    onCaseIdChanged: if (expanded) load()
    onExpandedChanged: load()
    onVisibleChanged: if (!visible) expanded = false
    Component.onDestruction: release()

    RowLayout {
        Layout.fillWidth: true; spacing: 10
        AppButton {
            objectName: "caseEvidenceToggle"
            text: evidence.expanded ? "收起原画面" : "展开原画面"
            implicitHeight: 33; implicitWidth: 106; enabled: !!evidence.caseId
            onClicked: evidence.expanded = !evidence.expanded
        }
        Text {
            objectName: "caseEvidenceHint"
            Layout.fillWidth: true; elide: Text.ElideRight; textFormat: Text.PlainText
            font.pixelSize: 13; color: "#526d5e"
            text: {
                if (!evidence.expanded) return "展开时读取本机原件"
                if (evidence.loading) return "正在读取原画面…"
                if (!evidence.ready) return "暂时无法预览"
                const label = evidence.hasBox ? (evidence.preview.manual ? "人工框" : "检测框") : "无定位框"
                return label + (evidence.preview.hint ? "  ·  " + evidence.preview.hint : "")
            }
        }
        AppButton {
            objectName: "caseEvidenceZoom"
            visible: evidence.hasBox; enabled: evidence.magnification > 1 || evidence.zoomed
            text: evidence.zoomed ? "还原全图" : "放大选区"
            implicitWidth: 88; implicitHeight: 33; primary: evidence.zoomed
            onClicked: evidence.zoomed = !evidence.zoomed
        }
    }
    Rectangle {
        objectName: "caseEvidenceViewport"
        Layout.fillWidth: true; visible: evidence.expanded
        implicitHeight: evidence.ready || evidence.loading ? Math.min(evidence.maximumHeight, 260, width * .36) : 88
        radius: 10; color: evidence.ready ? "#1c312b" : "#f0f3eb"
        Item {
            id: stage
            anchors.fill: parent; anchors.margins: 6; clip: true
            Image {
                id: picture; objectName: "caseEvidenceImage"
                source: evidence.active && !evidence.preview.loading ? evidence.preview.url : ""
                cache: false; asynchronous: true; visible: evidence.ready
                readonly property real fit: Math.min(stage.width / Math.max(1, sourceSize.width),
                                                     stage.height / Math.max(1, sourceSize.height))
                readonly property real fitWidth: Math.max(1, sourceSize.width * fit)
                readonly property real fitHeight: Math.max(1, sourceSize.height * fit)
                readonly property real factor: evidence.zoomed ? evidence.magnification : 1
                width: fitWidth * factor; height: fitHeight * factor
                // Keep the focus box centered where possible. Clamp at the original frame edges.
                function offset(span, size, center) {
                    if (size <= span) return (span - size) / 2
                    return Math.max(span - size, Math.min(0, span / 2 - center * size))
                }
                x: offset(stage.width, width, evidence.region.x + evidence.region.width / 2)
                y: offset(stage.height, height, evidence.region.y + evidence.region.height / 2)
                Rectangle {
                    objectName: "caseEvidenceBox"
                    visible: evidence.hasBox
                    x: picture.width * evidence.region.x; y: picture.height * evidence.region.y
                    width: picture.width * evidence.region.width; height: picture.height * evidence.region.height
                    color: "transparent"; border.width: 2
                    border.color: evidence.preview.manual ? "#ffdc80" : "#edfff4"
                    Rectangle {
                        anchors.fill: parent; anchors.margins: 2; visible: parent.width > 6 && parent.height > 6
                        color: "transparent"; border.color: evidence.preview.manual ? "#744c15" : "#245741"
                    }
                }
            }
            RowLayout {
                visible: !evidence.ready
                anchors.fill: parent; anchors.margins: 9; spacing: 12
                Text {
                    objectName: "caseEvidenceMessage"
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    maximumLineCount: 3; elide: Text.ElideRight; font.pixelSize: 13
                    horizontalAlignment: Text.AlignHCenter
                    color: evidence.loading ? "#476857" : "#855321"
                    text: evidence.loading ? "正在核对原件…" : picture.status === Image.Error ?
                          "无法显示该画面，请检查原件。" : evidence.preview.hint || "请检查原件是否仍在原位置。"
                }
                AppButton {
                    objectName: "caseEvidenceRetry"; visible: !evidence.loading
                    text: "重试"; implicitWidth: 66; implicitHeight: 32
                    onClicked: evidence.load()
                }
            }
        }
    }
}
