"""Checked random access for local video files. No frames or capture handles are cached."""
import math
import os


def sparse_capture(path):
    """Keep FFmpeg's decode-ahead pool small for repeated seeks on many-core hosts.

    Do not change process-wide OpenCV settings, override a user-chosen backend
    or constrain sequential playback. The caller owns and releases the handle.
    """
    import cv2
    name = str(path)
    if (hasattr(cv2, 'CAP_PROP_N_THREADS') and cv2.getNumberOfCPUs() > 8
            and not os.environ.get('OPENCV_FFMPEG_THREADS')
            and not os.environ.get('OPENCV_FFMPEG_CAPTURE_OPTIONS')
            and cv2.videoio_registry.getStreamBackends()[:1] == (cv2.CAP_FFMPEG,)):
        try:
            capture = cv2.VideoCapture(name, cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 8])
            if capture.isOpened():
                return capture
            capture.release()
        except (cv2.error, TypeError):
            # A backend or binding may not accept open-time thread parameters.
            pass
    return cv2.VideoCapture(name)


def frame_count(capture):
    import cv2
    if not capture.isOpened():
        raise ValueError('无法打开原视频，请检查文件格式。')
    count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
    if not math.isfinite(count) or count < 1:
        raise ValueError('无法读取视频帧数。')
    return int(count)


def read_frame(capture, index):
    """Seek every target as before. Reject a failed decode or an inconsistent position."""
    import cv2
    if index < 0 or not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
        raise ValueError(f'视频无法定位第 {index} 帧。')
    ok, frame = capture.read()
    if not ok or frame is None or not frame.size:
        raise ValueError(f'视频第 {index} 帧无法解码。')
    actual = capture.get(cv2.CAP_PROP_POS_FRAMES) - 1
    if not math.isfinite(actual) or abs(actual - index) > .5:
        raise ValueError(f'视频后端未能准确定位第 {index} 帧。')
    return frame
