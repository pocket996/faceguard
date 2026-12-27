pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs as Dialogs
import QtMultimedia

AppDialog {
    id: comparison
    objectName: "sourceComparison"
    width: Math.min(1220, parent ? parent.width - 64 : 1000)
    height: Math.min(800, parent ? parent.height - 56 : 660)
    title: "对照原片"
    eyebrow: "人工复核  /  本机对照"
    confirmText: "关闭对照"
    footerNote: "右侧文件由你选择，来源未经核实。仅供目视对照，不写入历史或报告。"

    readonly property var session: controller.review
    property url reference: ""
    property bool video: false
    property MediaPlayer player: null
    property bool playable: false
    property string failure: ""
    property real zoom: 1
    property real panX: .5
    property real panY: .5
    readonly property real anchorSeconds: session.video ? session.seconds : -1
    readonly property bool playing: playable && player && player.playbackState === MediaPlayer.PlayingState
    readonly property bool mismatch: playable && player && session.video && session.duration > 0 &&
                                     Math.abs(player.duration / 1000 - session.duration) > .1

    function choose() {
        if (!session.ready) return
        if (playing) player.pause()
        const picker = pickerFactory.createObject(comparison)
        picker.open()
    }

    function release() {
        const old = player
        playable = false
        player = null
        if (old) { old.stop(); old.source = "" }
        reference = ""
        video = false
        failure = ""
    }

    function compare(url) {
        release()
        zoom = 1
        panX = panY = .5
        open()
        const value = String(url)
        if (!/^file:\/\/\/[^/]/i.test(value) || !/\.(jpg|jpeg|png|webp|bmp|tiff?|mp4|mov|avi|mkv|webm|m4v|wmv)$/i.test(value)) {
            failure = "请选择受支持的本机照片或视频。"
            return
        }
        video = /\.(mp4|mov|avi|mkv|webm|m4v|wmv)$/i.test(value)
        reference = url
    }

    function seek(ms) {
        if (!playable || !player) return
        player.pause()
        player.position = Math.max(0, Math.min(player.duration - 1, Math.round(ms)))
    }

    function loaded(media) {
        if (!player || media !== player || playable) return
        if (!media.hasVideo || !media.seekable || media.duration <= 0) {
            failure = "参考视频无法定位，请更换可播放的本机视频。"
            return
        }
        playable = true
        seek(Math.max(0, anchorSeconds) * 1000)
    }

    onAboutToHide: release()
    Component {
        id: pickerFactory
        Dialogs.FileDialog {
            title: "选择用于对照的照片或视频"
            parentWindow: comparison.parent.Window.window
            nameFilters: ["照片和视频 (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff *.mp4 *.mov *.avi *.mkv *.webm *.m4v *.wmv)"]
            onAccepted: { comparison.compare(selectedFile); destroy() }
            onRejected: destroy()
        }
    }
    contentItem: ColumnLayout {
        spacing: 10
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Text {
                Layout.fillWidth: true; color: "#526a5e"; font.pixelSize: 13
                text: "同步缩放两边画面，放大后可拖动查看。"
            }
            AppButton { text: "适应"; implicitWidth: 60; implicitHeight: 34; onClicked: { comparison.zoom = 1; comparison.panX = comparison.panY = .5 } }
            AppButton { text: "－"; Accessible.name: "缩小"; implicitWidth: 40; implicitHeight: 34; enabled: comparison.zoom > 1; onClicked: comparison.zoom -= .5 }
            Text { text: Math.round(comparison.zoom * 100) + "%"; color: "#355349"; font.pixelSize: 13 }
            AppButton { objectName: "sourceZoomIn"; text: "＋"; Accessible.name: "放大"; implicitWidth: 40; implicitHeight: 34; enabled: comparison.zoom < 4; onClicked: comparison.zoom += .5 }
            AppButton { text: "更换对照文件"; implicitHeight: 34; onClicked: comparison.choose() }
        }
        RowLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 14
            Repeater {
                model: 2
                ColumnLayout {
                    id: pane
                    required property int index
                    readonly property bool rightSide: index === 1
                    Layout.fillWidth: true; Layout.preferredWidth: 1; Layout.fillHeight: true
                    Text {
                        color: "#294f42"; font.pixelSize: 15; font.bold: true
                        text: pane.rightSide ? "手动选择的对照文件" + (comparison.video ? "  ·  静音" : "")
                             : comparison.session.video ? "当前复核画面" + (comparison.anchorSeconds < 0 ? "" : "  ·  " + comparison.anchorSeconds.toFixed(2) + " 秒")
                             : "当前复核照片"
                    }
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true; color: "#edf0e8"; radius: 9
                        Flickable {
                            id: viewport
                            objectName: pane.rightSide ? "sourceRight" : "sourceLeft"
                            anchors.fill: parent; clip: true; boundsBehavior: Flickable.StopAtBounds
                            contentWidth: width * comparison.zoom; contentHeight: height * comparison.zoom
                            interactive: comparison.zoom > 1
                            function align() {
                                if (moving) return
                                contentX = (contentWidth-width)*comparison.panX
                                contentY = (contentHeight-height)*comparison.panY
                            }
                            onContentWidthChanged: align()
                            onContentHeightChanged: align()
                            onContentXChanged: if (moving && contentWidth > width) comparison.panX = contentX/(contentWidth-width)
                            onContentYChanged: if (moving && contentHeight > height) comparison.panY = contentY/(contentHeight-height)
                            Connections {
                                target: comparison
                                function onPanXChanged() { viewport.align() }
                                function onPanYChanged() { viewport.align() }
                            }
                            Image {
                                width: viewport.contentWidth; height: viewport.contentHeight
                                source: !comparison.visible ? "" : pane.rightSide ? (comparison.video ? "" : comparison.reference) : comparison.session.imageUrl
                                fillMode: Image.PreserveAspectFit; autoTransform: true
                                sourceSize: Qt.size(2800, 2800); cache: false; asynchronous: true
                                onStatusChanged: if (status === Image.Error && pane.rightSide) comparison.failure = "参考照片无法读取，请更换文件。"
                            }
                            Loader {
                                width: viewport.contentWidth; height: viewport.contentHeight
                                active: pane.rightSide && comparison.video
                                sourceComponent: VideoOutput {
                                    id: screen
                                    fillMode: VideoOutput.PreserveAspectFit
                                    MediaPlayer {
                                        id: media
                                        objectName: "sourcePlayer"
                                        videoOutput: screen
                                        // No AudioOutput. Opening a reference never sends audio to a device.
                                        source: comparison.reference
                                        Component.onCompleted: comparison.player = media
                                        onMediaStatusChanged: if (mediaStatus === MediaPlayer.LoadedMedia) Qt.callLater(comparison.loaded, media)
                                        onErrorOccurred: if (media === comparison.player) {
                                            comparison.playable = false
                                            comparison.failure = "参考视频无法读取，请检查文件或更换编码。"
                                        }
                                    }
                                }
                            }
                        }
                        Text {
                            visible: pane.rightSide && (!!comparison.failure || (comparison.video && !comparison.playable))
                            anchors.centerIn: parent; color: "#704331"; font.pixelSize: 14
                            text: comparison.failure || "正在载入参考视频…"
                        }
                    }
                }
            }
        }
        RowLayout {
            visible: comparison.video; enabled: comparison.playable; Layout.fillWidth: true; spacing: 9
            AppButton {
                objectName: "sourceToggle"; primary: true; implicitHeight: 36; implicitWidth: 80
                text: comparison.playing ? "暂停" : "播放"
                onClicked: comparison.playing ? comparison.player.pause() : comparison.player.play()
            }
            Slider {
                id: progress
                objectName: "sourceSeek"; Layout.fillWidth: true
                Accessible.name: "对照视频进度"
                from: 0; to: comparison.player ? Math.max(1, comparison.player.duration) : 1
                value: comparison.player ? comparison.player.position : 0
                onPressedChanged: if (comparison.playable) {
                    if (pressed) comparison.player.pause()
                    else comparison.seek(value)
                }
                onMoved: if (!pressed) comparison.seek(value)
                background: Rectangle {
                    x: progress.leftPadding; y: (progress.height-5)/2
                    width: progress.availableWidth; height: 5; radius: 3; color: "#dfe5db"
                    Rectangle { width: progress.visualPosition * parent.width; height: 5; radius: 3; color: "#3b715e" }
                }
            }
            Text { text: (progress.value/1000).toFixed(2) + " / " + (progress.to/1000).toFixed(2) + " 秒"; font.pixelSize: 13; color: "#355349" }
            AppButton { text: "−0.1 秒"; implicitHeight: 36; implicitWidth: 76; onClicked: comparison.seek(progress.value-100) }
            AppButton { text: "+0.1 秒"; implicitHeight: 36; implicitWidth: 76; onClicked: comparison.seek(progress.value+100) }
            AppButton {
                objectName: "sourceAlign"; visible: comparison.anchorSeconds >= 0
                text: "对齐当前时间"; implicitHeight: 36
                enabled: comparison.anchorSeconds * 1000 < progress.to
                onClicked: comparison.seek(comparison.anchorSeconds * 1000)
            }
        }
        Text {
            visible: comparison.video && comparison.playable
            Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: 13
            color: comparison.mismatch ? "#99402c" : "#526a5e"
            text: (comparison.mismatch ? "两段视频时长不同。 " : "") +
                  (comparison.anchorSeconds < 0 ? "左侧画面没有可用时间，请手动定位。" :
                   comparison.anchorSeconds * 1000 >= progress.to ? "当前时间超出参考视频范围，请手动定位。" :
                   "左侧画面保持静止。时间仅供近似对齐，请核对剪辑差异。")
        }
    }
}
