pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtMultimedia

Popup {
    id: blind
    objectName: "caseBlind"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(1220, parent ? parent.width - 64 : 1016)
    height: Math.min(790, parent ? parent.height - 64 : 656)
    padding: 22
    modal: true; focus: true; closePolicy: Popup.CloseOnEscape
    // Opaque at every frame, including when the next source is loading.
    Overlay.modal: Rectangle { color: "#e9e9de" }
    background: Rectangle { radius: 19; color: "#fcfbf7"; border.color: "#ccd7ca" }
    readonly property var library: controller.cases
    property MediaPlayer player: null
    readonly property bool playing: !!player && player.playbackState === MediaPlayer.PlayingState
    readonly property bool playable: !!player && player.hasVideo && player.duration > 0 && !mediaError
    readonly property bool reviewed: !mediaError && (isVideo ? playable && viewed : photo.status === Image.Ready)
    property bool isVideo: false
    property bool viewed: false
    property bool closing: false
    property int loaded: 0
    property string mediaError: ""
    property string feedback: ""

    function begin() {
        if (!library.startBlind()) return
        closing = false
        open()
        present()
    }
    function release() {
        const previous = player
        player = null
        if (previous) { previous.stop(); previous.source = "" }
        video.active = false
        photo.source = ""
        loaded = 0
        viewed = false
    }
    function present() {
        if (closing) return
        if (!library.blindTotal || !library.blindIndex) { close(); return }
        if (loaded === library.blindIndex) return
        release()
        loaded = library.blindIndex
        choice.currentIndex = -1
        reason.text = ""
        mediaError = ""
        feedback = ""
        isVideo = library.blindKind === "video"
        if (!library.blindUrl.toString().startsWith("file:")) {
            mediaError = "原件不可用，请退出后重新检查。"
        } else if (isVideo) {
            video.active = true
            player.source = library.blindUrl
        } else photo.source = library.blindUrl
    }
    function submit() {
        if (!reviewed || choice.currentIndex < 0 || reason.length > 500) return
        if (playing) player.pause()
        const ok = library.saveBlind(choice.currentText, reason.text)
        present()
        if (!ok && visible) feedback = library.message
    }
    function toggle() {
        if (!playable) return
        if (playing) player.pause()
        else {
            if (player.mediaStatus === MediaPlayer.EndOfMedia) player.position = 0
            player.play()
        }
    }
    function clock(ms) {
        const sec = Math.floor(ms / 1000)
        return Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0")
    }
    onAboutToHide: {
        closing = true
        release()
        reason.text = ""
        choice.currentIndex = -1
        library.stopBlind()
    }
    Connections {
        target: blind.library
        function onBlindChanged() {
            if (blind.visible && !blind.closing) Qt.callLater(blind.present)
        }
    }
    contentItem: ColumnLayout {
        spacing: 17
        RowLayout {
            Layout.fillWidth: true; spacing: 17
            Text { text: "盲看复查"; color: "#244f41"; font.family: "SimSun"; font.pixelSize: 25; font.bold: true }
            Text { text: "第 " + blind.library.blindIndex + " / " + blind.library.blindTotal + " 件"; color: "#627465"; font.pixelSize: 14 }
            Item { Layout.fillWidth: true }
            AppButton {
                objectName: "caseBlindClose"; text: "退出复查"; implicitHeight: 37
                onClicked: blind.close()
            }
        }
        RowLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 23
            ColumnLayout {
                Layout.fillWidth: true; Layout.fillHeight: true; spacing: 9
                Rectangle {
                    Layout.fillWidth: true; Layout.fillHeight: true
                    color: "#172b26"; radius: 12
                    Image {
                        id: photo; objectName: "caseBlindPhoto"
                        anchors.fill: parent; anchors.margins: 6
                        visible: !blind.isVideo && status === Image.Ready
                        fillMode: Image.PreserveAspectFit; autoTransform: true
                        cache: false; asynchronous: true
                        onStatusChanged: if (status === Image.Error) blind.mediaError = "无法读取原图，请检查文件。"
                    }
                    Loader {
                        id: video
                        anchors.fill: parent; anchors.margins: 6
                        active: false
                        sourceComponent: VideoOutput {
                            id: surface; objectName: "caseBlindSurface"
                            fillMode: VideoOutput.PreserveAspectFit
                            MediaPlayer {
                                id: media; objectName: "caseBlindPlayer"
                                Component.onCompleted: blind.player = media
                                videoOutput: surface
                                audioOutput: AudioOutput { muted: true }
                                onPlaybackStateChanged: if (playbackState === MediaPlayer.PlayingState) blind.viewed = true
                                onErrorOccurred: if (!blind.closing && media === blind.player)
                                                     blind.mediaError = "无法播放视频，请检查原件和编码。"
                                onMediaStatusChanged: if (media === blind.player && mediaStatus === MediaPlayer.LoadedMedia && !hasVideo)
                                                          blind.mediaError = "没有可读取的视频画面。"
                            }
                        }
                    }
                    Text {
                        anchors.centerIn: parent; width: parent.width - 50; wrapMode: Text.Wrap
                        horizontalAlignment: Text.AlignHCenter; color: "#f6f5eb"; font.pixelSize: 15
                        visible: !!blind.mediaError || !blind.reviewed || blind.player?.mediaStatus === MediaPlayer.EndOfMedia
                        text: blind.mediaError || (blind.playable ? (blind.viewed ? "播放结束" : "点击播放，静音查看原视频") : "正在读取原件…")
                    }
                    TapHandler { enabled: blind.playable; onTapped: blind.toggle() }
                }
                RowLayout {
                    visible: blind.isVideo
                    Layout.fillWidth: true; spacing: 10
                    AppButton {
                        objectName: "caseBlindPlay"; implicitWidth: 80; implicitHeight: 35
                        text: blind.playing ? "暂停" : blind.player?.mediaStatus === MediaPlayer.EndOfMedia ? "重播" : blind.viewed ? "继续播放" : "播放"
                        enabled: blind.playable; onClicked: blind.toggle()
                    }
                    Text { text: blind.clock(seek.pressed ? seek.value : blind.player?.position || 0); color: "#345746"; font.pixelSize: 13 }
                    Slider {
                        id: seek; objectName: "caseBlindSeek"
                        Layout.fillWidth: true; implicitHeight: 32
                        enabled: blind.playable && blind.player.seekable
                        from: 0; to: Math.max(1, blind.player?.duration || 0)
                        value: blind.player?.position || 0
                        onMoved: if (blind.player) blind.player.position = Math.round(value)
                        Accessible.name: "视频播放进度"
                        background: Rectangle {
                            x: seek.leftPadding + 8; width: seek.availableWidth - 16
                            y: (seek.height - height) / 2; height: 5; radius: 3; color: "#dbe4d8"
                            Rectangle { width: seek.visualPosition * parent.width; height: 5; radius: 3; color: "#3a715e" }
                        }
                        handle: Rectangle {
                            x: seek.leftPadding + seek.visualPosition * (seek.availableWidth - width)
                            y: (seek.height - height) / 2; implicitWidth: 16; implicitHeight: 16
                            radius: 8; color: "#fcfbf7"; border.width: 2
                            border.color: seek.visualFocus ? "#92703b" : "#265646"
                        }
                    }
                    Text { text: blind.clock(blind.player?.duration || 0) + "  ·  静音"; color: "#345746"; font.pixelSize: 13 }
                }
            }
            ColumnLayout {
                Layout.preferredWidth: 304; Layout.maximumWidth: 304; Layout.fillHeight: true
                spacing: 12
                Text { text: "第二意见"; color: "#254d3f"; font.bold: true; font.pixelSize: 18 }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap; color: "#506959"; font.pixelSize: 13; lineHeight: 1.35
                    text: "请只根据当前原件判断。缺少可核实的依据时，可选择“无法确认”。"
                }
                CaseChoice {
                    id: choice; objectName: "caseBlindChoice"
                    entries: blind.library.blindChoices.map(c => ({key: c, label: c}))
                    displayText: currentIndex < 0 ? "选择你的判断" : currentText
                    Accessible.name: "第二意见"
                    Layout.preferredHeight: 41
                }
                RowLayout {
                    Layout.fillWidth: true
                    Text { text: "判断依据（选填）"; color: "#355647"; font.pixelSize: 13; font.bold: true }
                    Item { Layout.fillWidth: true }
                    Text { text: reason.length + " / 500"; color: reason.length > 500 ? "#953e23" : "#647569"; font.pixelSize: 12 }
                }
                ScrollView {
                    Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 80
                    clip: true; ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    background: Rectangle { color: "#f6f7f1"; radius: 10; border.color: reason.activeFocus ? "#446c59" : "#d3dcca" }
                    TextArea {
                        id: reason; objectName: "caseBlindReason"
                        padding: 12; rightPadding: 18; selectByMouse: true; wrapMode: TextEdit.Wrap
                        textFormat: TextEdit.PlainText; font.pixelSize: 14; color: "#244839"; placeholderTextColor: "#6e8074"
                        placeholderText: "记录细节或需要核对的时间点。"
                    }
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 12; lineHeight: 1.4; color: blind.feedback ? "#923d27" : "#556d60"
                    text: blind.feedback || "仅复查筛选过的案例。第二意见单独保存，原分数不变，结果不能用于估计独立评测准确率。"
                }
                AppButton {
                    objectName: "caseBlindSave"
                    Layout.fillWidth: true; primary: true; implicitHeight: 42
                    text: blind.library.blindIndex < blind.library.blindTotal ? "保存并查看下一件" : "保存并完成"
                    enabled: blind.reviewed && choice.currentIndex >= 0 && reason.length <= 500
                    onClicked: blind.submit()
                }
            }
        }
    }
}
