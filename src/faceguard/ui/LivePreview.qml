import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtMultimedia

AppDialog {
    id: dialog
    objectName: "livePreview"
    width: Math.min(884, parent ? parent.width - 80 : 884)
    height: Math.min(754, parent ? parent.height - 60 : 754)
    title: "实时人脸定位"
    eyebrow: "谛听 · 实时取景"
    confirmText: "关闭取景"
    footerNote: "仅在本机标出人脸位置，不识别身份、不判断真伪。画面不录制、不写入历史。"
    readonly property bool hasFile: controller.mediaKind === "video" && !!controller.fileName
    readonly property bool fileMode: hasFile && sourcePicker.currentIndex === 0
    readonly property bool running: feed.active
    property string notice: ""

    function stop(message) {
        controller.liveFaces.detach()
        if (feed.item) feed.item.finish()
        feed.active = false
        notice = message || ""
    }
    function fail(message, item) {
        // Let the source finish delivering its signal before tearing it down.
        Qt.callLater(function() {
            if (feed.item === item && dialog.running) dialog.stop(message)
        })
    }
    onAboutToShow: {
        notice = ""
        points.checked = false
        sourcePicker.currentIndex = 0
    }
    onAboutToHide: stop("")
    Connections {
        target: controller
        function onSettingsChanged() { if (controller.petMode && dialog.visible) dialog.close() }
    }
    Connections {
        target: controller.liveFaces
        function onUnavailable(message) { dialog.fail(message, feed.item) }
    }

    component Screen: VideoOutput {
        id: screen
        objectName: "liveVideoSurface"
        fillMode: VideoOutput.PreserveAspectFit
        orientation: 0
        FaceOverlay {
            videoRect: screen.contentRect
            markers: controller.liveFaces.markers
            showPoints: points.checked
            numbered: false
        }
    }
    Component {
        id: fileFeed
        Item {
            id: video
            function begin() {
                controller.liveFaces.attach(fileSurface.videoSink, display.videoSink)
                player.source = controller.previewUrl
                player.play()
            }
            function finish() { player.stop(); player.source = "" }
            VideoOutput { id: fileSurface; visible: false }
            Screen { id: display; anchors.fill: parent }
            MediaPlayer {
                id: player; objectName: "liveVideoPlayer"
                videoOutput: fileSurface
                audioOutput: AudioOutput { muted: true }
                onErrorOccurred: function(error, message) { dialog.fail("无法播放这段视频。" + message, video) }
                onMediaStatusChanged: {
                    if (player.mediaStatus === MediaPlayer.EndOfMedia) dialog.fail("已播放完毕，可以重新播放。", video)
                }
            }
        }
    }
    Component {
        id: cameraFeed
        Item {
            id: cameraPanel
            function begin() {
                const device = devices.item.videoInputs[sourcePicker.currentIndex - (dialog.hasFile ? 1 : 0)]
                if (!device) { dialog.fail("未找到该摄像头，请重新选择。", cameraPanel); return }
                camera.cameraDevice = device
                controller.liveFaces.attach(cameraSurface.videoSink, cameraDisplay.videoSink)
                camera.start()
            }
            function finish() { camera.stop() }
            VideoOutput { id: cameraSurface; visible: false }
            Screen { id: cameraDisplay; anchors.fill: parent }
            CaptureSession {
                videoOutput: cameraSurface
                camera: Camera {
                    id: camera; objectName: "liveCamera"
                    active: false
                    onErrorOccurred: function(error, message) {
                        dialog.fail("摄像头无法使用。请检查系统权限或其他程序是否正在占用。" + message, cameraPanel)
                    }
                }
            }
            Timer {
                running: true; interval: 6000
                onTriggered: if (!camera.active || cameraSurface.sourceRect.width <= 0)
                    dialog.fail("没有收到画面，请检查摄像头连接与权限。", cameraPanel)
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent; spacing: 14
        Loader {
            id: devices
            visible: false; active: dialog.visible
            sourceComponent: Component {
                MediaDevices {
                    onVideoInputsChanged: {
                        if (dialog.running && !feed.fromFile) dialog.stop("设备已变更，请重新选择摄像头。")
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            AppComboBox {
                id: sourcePicker
                objectName: "liveSourcePicker"
                Layout.fillWidth: true; enabled: !dialog.running && count > 0
                textRole: "label"
                model: {
                    const list = []
                    if (dialog.hasFile) list.push({label: "当前视频  ·  " + controller.fileName})
                    if (devices.item) {
                        const inputs = devices.item.videoInputs
                        for (let i = 0; i < inputs.length; i++)
                            list.push({label: inputs[i].description})
                    }
                    return list
                }
                displayText: count ? currentText : "没有可用摄像头"
                onActivated: dialog.notice = ""
            }
            AppSwitch { id: points; objectName: "livePoints"; text: "显示五点" }
            AppButton {
                objectName: "toggleLive"
                text: dialog.running ? "停止取景" : dialog.fileMode ? "播放并定位" : "开启摄像头"
                enabled: dialog.running || (sourcePicker.count > 0 && sourcePicker.currentIndex >= 0)
                primary: !dialog.running; implicitWidth: 126
                onClicked: {
                    if (dialog.running) dialog.stop("取景已停止。")
                    else {
                        dialog.notice = ""
                        feed.fromFile = dialog.fileMode
                        feed.active = true
                    }
                }
            }
        }
        Rectangle {
            Layout.fillHeight: true; Layout.fillWidth: true
            color: dialog.running ? "#192f2a" : "#eef2e9"; radius: 12
            Loader {
                id: feed
                anchors.fill: parent; anchors.margins: 4
                active: false
                // Freeze the type on start. Changing devices must never open a camera on its own.
                property bool fromFile: false
                sourceComponent: fromFile ? fileFeed : cameraFeed
                onLoaded: item.begin()
                onStatusChanged: if (status === Loader.Error) dialog.stop("无法载入取景组件。")
            }
            Column {
                anchors.centerIn: parent; spacing: 15; visible: !dialog.running
                width: parent.width - 60
                Image { width: 88; height: 88; anchors.horizontalCenter: parent.horizontalCenter; source: "face-scan.svg" }
                Text {
                    width: parent.width; horizontalAlignment: Text.AlignHCenter
                    text: dialog.fileMode ? "跟随视频定位人脸" : sourcePicker.count ? "摄像头尚未开启" : "未检测到摄像头"
                    font.pixelSize: 21; font.bold: true; color: "#295441"
                }
                Text {
                    width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                    text: dialog.notice || (dialog.fileMode ? "播放时会在画面上标出人脸，视频保持静音。"
                          : sourcePicker.count ? "点击上方按钮授权取景。关闭窗口或最小化后自动停止。"
                          : "连接摄像头，或返回工作台选择本地视频后再打开实时取景。")
                    font.pixelSize: 14; color: "#536b5e"
                }
            }
        }
        Text {
            objectName: "liveStatus"; Layout.fillWidth: true; wrapMode: Text.Wrap
            text: dialog.running ? controller.liveFaces.status : "取景时请让面部朝向镜头，保持光线均匀。"
            color: "#315843"; font.pixelSize: 14
        }
    }
}
