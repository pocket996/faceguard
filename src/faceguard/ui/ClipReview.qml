pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtMultimedia

AppDialog {
    id: reviewDialog
    objectName: "clipReview"
    width: Math.min(parent ? parent.width - 64 : 900, 920, (height - 286) * 16 / 9 + 48)
    height: Math.min(parent ? parent.height - 56 : 740, 784)
    title: explicitRange ? "复核片段回放" : "采样点前后回放"
    eyebrow: ready ? "本机静音  /  " + timestamp(startMs) + " – " + timestamp(endMs) : "视频复核  /  本机静音"
    confirmText: "关闭回放"
    footerNote: "时间按原视频近似定位。回放只供查看，不会逐帧重新检测。"

    property bool explicitRange: false
    property var highlights: []
    property int highlightIndex: -1
    readonly property var highlight: highlights[highlightIndex] || null
    signal browseRequested(int index)
    signal locateRequested(int detail)
    property int centerMs: 0
    property int startMs: 0
    property int endMs: 0
    property string errorText: ""
    property bool ready: false
    property bool atEnd: false
    property real playbackRate: 1
    property bool loopClip: false
    property bool playRequested: false
    readonly property bool compact: width < 820
    property MediaPlayer player: null
    readonly property bool playing: ready && player && player.playbackState === MediaPlayer.PlayingState
    readonly property int currentMs: atEnd ? endMs : ready && player
                                     ? Math.max(startMs, Math.min(player.position, endMs)) : startMs
    readonly property color ink: "#294f42"
    readonly property color secondary: "#586e62"

    function timestamp(ms) {
        const hours = Math.floor(ms / 3600000)
        const pad = n => String(Math.floor(n)).padStart(2, "0")
        return (hours ? pad(hours) + ":" : "") + pad(ms / 60000 % 60) + ":"
               + pad(ms / 1000 % 60) + "." + pad(ms / 10 % 100)
    }

    function releasePlayer() {
        repeatClip.stop()
        playRequested = false
        ready = false
        const old = player
        player = null
        if (old) {
            old.stop()
            old.source = ""
        }
        surface.active = false
    }

    function review(url, centerSeconds, startSeconds, endSeconds) {
        releasePlayer()
        highlightIndex = -1
        errorText = ""
        atEnd = false
        explicitRange = startSeconds >= 0 && endSeconds >= 0
        open()
        if (!String(url).startsWith("file:")) {
            errorText = "无法打开原视频，请重新选择本机文件。"
            return
        }
        if (!Number.isFinite(centerSeconds) || centerSeconds < 0 ||
                (explicitRange && (!Number.isFinite(endSeconds) || startSeconds > centerSeconds || endSeconds < centerSeconds))) {
            errorText = "缺少有效的采样时间，请返回查看采样帧。"
            return
        }
        centerMs = Math.round(centerSeconds * 1000)
        startMs = explicitRange ? Math.round(startSeconds * 1000) : Math.max(0, centerMs - 2000)
        endMs = explicitRange ? Math.round(endSeconds * 1000) : centerMs + 2000
        surface.active = true
        player.source = url
    }

    function begin(loadedPlayer) {
        // Stopping an old player can emit LoadedMedia before a new review opens.
        if (!player || player !== loadedPlayer || ready || errorText) return
        if (!player.hasVideo || !player.seekable || player.duration <= 0) {
            errorText = "无法定位这段视频，请检查文件格式和时长。"
            return
        }
        endMs = Math.min(endMs, player.duration)
        if (centerMs > endMs || startMs >= endMs) {
            errorText = "采样时间超出视频范围，请检查原文件并重新检测。"
            return
        }
        ready = true
        seek(startMs, true)
    }

    function seek(ms, resume) {
        if (!ready || !player) return
        repeatClip.stop()
        playRequested = false
        const target = Math.max(startMs, Math.min(endMs, Math.round(ms)))
        atEnd = target === endMs
        // Calling pause() on a player already stopped at EOF briefly seeks to zero.
        if (player.mediaStatus !== MediaPlayer.EndOfMedia) player.pause()
        player.position = Math.min(target, player.duration - 1)
        playRequested = resume && !atEnd
        if (playRequested) player.play()
    }

    function finish() {
        if (!ready || atEnd || !playRequested) return
        atEnd = true
        if (playing) player.pause()
        if (loopClip) repeatClip.restart()
        else {
            playRequested = false
            if (player.position > endMs) player.position = endMs
        }
    }

    function pausePlayback() {
        repeatClip.stop()
        playRequested = false
        if (playing) player.pause()
    }

    function togglePlayback() {
        if (!ready) return
        if (playing || repeatClip.running) pausePlayback()
        else if (atEnd) seek(startMs, true)
        else {
            playRequested = true
            player.play()
        }
    }

    onAboutToHide: {
        releasePlayer()
        highlightIndex = -1
        loopClip = false
        playbackRate = 1
    }
    // Restart outside the player's end-of-media callback. Stop, seek, closing
    // and changing the highlight must all be able to cancel this pending seek.
    Timer {
        id: repeatClip
        interval: 1
        onTriggered: {
            if (reviewDialog.ready && reviewDialog.loopClip && reviewDialog.playRequested
                    && reviewDialog.atEnd && !scrubber.pressed)
                reviewDialog.seek(reviewDialog.startMs, true)
        }
    }
    Timer {
        interval: 12000
        running: surface.active && !reviewDialog.ready && !reviewDialog.errorText
        onTriggered: {
            reviewDialog.releasePlayer()
            reviewDialog.errorText = "视频读取超时，请检查文件是否可用。"
        }
    }
    component RateButton: AppButton {
        required property real rate
        implicitWidth: 50; implicitHeight: 32; padding: 4
        enabled: reviewDialog.ready; quiet: true
        text: rate + "×"
        primary: reviewDialog.playbackRate === rate
        Accessible.name: "播放速度 " + rate + " 倍"
        Accessible.checked: primary
        onClicked: reviewDialog.playbackRate = rate
    }
    contentItem: ColumnLayout {
        spacing: 8
        RowLayout {
            Layout.fillWidth: true
            visible: !!reviewDialog.highlight
            spacing: 8
            Text {
                objectName: "clipCaption"
                Layout.fillWidth: true; elide: Text.ElideRight; textFormat: Text.PlainText
                text: !reviewDialog.highlight ? "" : reviewDialog.highlight.caption || ("速览 " + (reviewDialog.highlightIndex + 1)
                      + " / " + reviewDialog.highlights.length + "     "
                      + (reviewDialog.highlight.kind === "window" ? "片段提示" :
                         reviewDialog.highlight.frameCount > 1 ? reviewDialog.highlight.frameCount + " 帧中最高分" : "单帧提示")
                      + " · " + reviewDialog.highlight.label)
                color: reviewDialog.ink; font.pixelSize: 14; font.bold: true
                ToolTip.visible: truncated && captionHover.hovered
                ToolTip.text: text
                HoverHandler { id: captionHover }
            }
            AppButton {
                objectName: "clipPrevious"
                implicitWidth: 76; implicitHeight: 34; text: "上一处"
                enabled: reviewDialog.highlightIndex > 0
                onClicked: reviewDialog.browseRequested(reviewDialog.highlightIndex - 1)
            }
            AppButton {
                objectName: "clipNext"
                implicitWidth: 76; implicitHeight: 34; text: "下一处"
                enabled: reviewDialog.highlightIndex + 1 < reviewDialog.highlights.length
                onClicked: reviewDialog.browseRequested(reviewDialog.highlightIndex + 1)
            }
            AppButton {
                objectName: "clipLocate"; primary: true
                implicitWidth: 124; implicitHeight: 34; text: "查看对应人脸"
                enabled: !!reviewDialog.highlight && Number.isInteger(reviewDialog.highlight.detail)
                         && reviewDialog.highlight.detail >= 0
                onClicked: reviewDialog.locateRequested(reviewDialog.highlight.detail)
            }
        }
        Rectangle {
            Layout.fillWidth: true; Layout.fillHeight: true; color: "#172a25"; radius: 10
            Loader {
                id: surface
                anchors.fill: parent; active: false
                visible: reviewDialog.ready
                sourceComponent: VideoOutput {
                    id: output
                    objectName: "clipOutput"
                    fillMode: VideoOutput.PreserveAspectFit
                    MediaPlayer {
                        id: media
                        objectName: "clipPlayer"
                        Component.onCompleted: reviewDialog.player = media
                        videoOutput: output
                        playbackRate: reviewDialog.playbackRate
                        // No AudioOutput: the review never sends sound to a device.
                        onMediaStatusChanged: {
                            if (reviewDialog.player !== media) return
                            if (media.mediaStatus === MediaPlayer.LoadedMedia) Qt.callLater(reviewDialog.begin, media)
                            if (media.mediaStatus === MediaPlayer.EndOfMedia) reviewDialog.finish()
                        }
                        onPositionChanged: if (reviewDialog.player === media && reviewDialog.playing && media.position >= reviewDialog.endMs) reviewDialog.finish()
                        onErrorOccurred: {
                            if (reviewDialog.player !== media) return
                            reviewDialog.ready = false
                            reviewDialog.errorText = "原视频无法播放，请检查文件是否存在或编码是否受支持。"
                        }
                    }
                }
            }
            Text {
                visible: !reviewDialog.ready; anchors.centerIn: parent; width: parent.width - 50
                horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                color: "#f3f3e9"; font.pixelSize: 15
                text: reviewDialog.errorText || "正在读取原视频…"
            }
            TapHandler { enabled: reviewDialog.ready; onTapped: reviewDialog.togglePlayback() }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            Text {
                text: reviewDialog.ready ? reviewDialog.timestamp(scrubber.pressed ? scrubber.value : reviewDialog.currentMs) : "--:--.--"
                color: reviewDialog.ink; font.family: "Consolas"; font.pixelSize: 14
            }
            Slider {
                id: scrubber
                objectName: "clipScrubber"
                Accessible.name: "片段播放位置"
                Layout.fillWidth: true; implicitHeight: 30; enabled: reviewDialog.ready
                from: reviewDialog.startMs; to: Math.max(from + 1, reviewDialog.endMs)
                value: reviewDialog.currentMs
                property bool resumeAfterSeek: false
                onPressedChanged: {
                    if (!reviewDialog.ready) return
                    if (pressed) {
                        resumeAfterSeek = reviewDialog.playing
                        reviewDialog.pausePlayback()
                    } else reviewDialog.seek(value, resumeAfterSeek)
                }
                onMoved: if (!pressed) reviewDialog.seek(value, reviewDialog.playing)
                background: Rectangle {
                    x: scrubber.leftPadding + scrubber.handle.width / 2
                    width: scrubber.availableWidth - scrubber.handle.width
                    y: (scrubber.height - height) / 2; height: 5; radius: 3; color: "#dce3d9"
                    Rectangle { width: scrubber.visualPosition * parent.width; height: 5; radius: 3; color: "#3b715e" }
                    Rectangle {
                        visible: reviewDialog.ready
                        x: (reviewDialog.centerMs - scrubber.from) / (scrubber.to - scrubber.from) * parent.width - 1
                        y: -5; width: 3; height: 15; radius: 1; color: "#b38c46"
                    }
                }
                handle: Rectangle {
                    x: scrubber.leftPadding + scrubber.visualPosition * (scrubber.availableWidth - width)
                    y: (scrubber.height - height) / 2; implicitWidth: 16; implicitHeight: 16
                    radius: 8; color: "#fcfbf7"; border.width: 2
                    border.color: scrubber.visualFocus ? "#9c783d" : "#265646"
                }
            }
            Text {
                text: reviewDialog.ready ? reviewDialog.timestamp(reviewDialog.endMs) : "--:--.--"
                color: reviewDialog.secondary; font.family: "Consolas"; font.pixelSize: 14
            }
        }
        RowLayout {
            Layout.fillWidth: true; Layout.bottomMargin: 12; spacing: reviewDialog.compact ? 6 : 10
            AppButton {
                objectName: "clipToggle"; primary: true; enabled: reviewDialog.ready
                implicitHeight: 38; implicitWidth: reviewDialog.compact ? 78 : 90
                text: reviewDialog.playing || repeatClip.running ? "暂停" : reviewDialog.atEnd ? "再次播放" : "播放"
                onClicked: reviewDialog.togglePlayback()
            }
            AppButton {
                objectName: "clipStop"; enabled: reviewDialog.ready
                implicitHeight: 38; implicitWidth: reviewDialog.compact ? 58 : 70; text: "停止"
                onClicked: reviewDialog.seek(reviewDialog.startMs, false)
            }
            AppButton {
                objectName: "clipReplay"; enabled: reviewDialog.ready
                implicitHeight: 38; implicitWidth: reviewDialog.compact ? 78 : 90; text: "从头重播"
                onClicked: reviewDialog.seek(reviewDialog.startMs, true)
            }
            Item { Layout.fillWidth: true }
            Rectangle {
                implicitWidth: 160; implicitHeight: 38
                radius: 11; color: "#e9efe6"
                Row {
                    anchors.centerIn: parent; spacing: 2
                    RateButton { objectName: "clipSpeedHalf"; rate: .5 }
                    RateButton { objectName: "clipSpeedNormal"; rate: 1 }
                    RateButton { objectName: "clipSpeedFast"; rate: 1.5 }
                }
            }
            AppButton {
                objectName: "clipLoop"; enabled: reviewDialog.ready
                implicitHeight: 38; implicitWidth: reviewDialog.compact ? 80 : 92
                checkable: true; checked: reviewDialog.loopClip; primary: checked
                text: checked ? "已开循环" : "循环播放"
                onToggled: reviewDialog.loopClip = checked
            }
            Item { Layout.fillWidth: true }
            Text { text: "采样点"; color: "#84642d"; font.pixelSize: 13; visible: reviewDialog.ready && !reviewDialog.compact }
            AppButton {
                objectName: "clipCenter"; visible: reviewDialog.ready
                text: (reviewDialog.compact ? "定位 " : "定位到 ") + reviewDialog.timestamp(reviewDialog.centerMs)
                implicitHeight: 38
                onClicked: reviewDialog.seek(reviewDialog.centerMs, false)
            }
        }
    }
}
