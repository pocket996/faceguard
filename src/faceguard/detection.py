"""Qt worker and presentation helpers for the independent inference package."""
import threading
import math
from pathlib import Path
from datetime import datetime, timedelta, timezone
from PySide6.QtCore import QThread, Signal

from faceguard.inference.inference_control import InferenceCancelled


class DetectionWorker(QThread):
    progress = Signal(str, int, int)
    suspended = Signal()
    completed = Signal(dict)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, path, task='auto', analyzer=None, generation_profile='stable', source_signature=None):
        super().__init__()
        self.path, self.task, self.analyzer = path, task, analyzer
        self.generation_profile = generation_profile
        self.source_signature = source_signature
        self.cancel_event = threading.Event()
        self._resume = threading.Event()
        self._resume.set()

    def set_paused(self, paused):
        if paused and not self.cancel_event.is_set():
            self._resume.clear()
        else:
            self._resume.set()

    def cancel(self):
        self.cancel_event.set()
        self._resume.set()

    def check_cancel(self):
        if not self._resume.is_set() and not self.cancel_event.is_set():
            self.suspended.emit()
            self._resume.wait()
        if self.cancel_event.is_set():
            raise InferenceCancelled()

    def report(self, stage, done, total):
        self.check_cancel()
        self.progress.emit(stage, done, total)

    def run(self):
        try:
            self.report('loading_models', 0, 0)
            if self.analyzer is None:
                import cv2
                import torch
                from faceguard.inference.face_analysis import FaceAnalyzer
                from faceguard.model_registry import checked_generation_profile
                torch.set_num_threads(2)
                cv2.setNumThreads(1)
                self.analyzer = FaceAnalyzer(generation_checkpoint=checked_generation_profile(self.generation_profile))
            self.check_cancel()
            before = Path(self.path).stat()
            if self.source_signature and self.source_signature != dict(size=before.st_size, mtime_ns=before.st_mtime_ns):
                raise ValueError('文件在预览后发生变化，请重新选择。')
            result = self.analyzer.predict(self.path, task=self.task, progress=self.report)
            from faceguard.model_registry import generation_profiles
            profile = next(p for p in generation_profiles() if p['id'] == self.generation_profile)
            result['generation_model_profile'] = profile['id']
            generation = result.get('results', {}).get('generation')
            if generation is None and result.get('task') == 'whole_face_generation':
                generation = result
            if generation is not None:
                generation['model_label'] = profile['label']
            self.check_cancel()
            after = Path(self.path).stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError('文件在检测期间发生变化，请重新选择。')
            result['source_signature'] = dict(size=before.st_size, mtime_ns=before.st_mtime_ns)
            result['detected_at_beijing'] = datetime.now(timezone(timedelta(hours=8))).isoformat()
            self.check_cancel()
            self.completed.emit(result)
        except InferenceCancelled:
            self.cancelled.emit()
        except Exception as error:
            self.failed.emit(str(error))


class DetailPreviewWorker(QThread):
    ready = Signal(str, str)
    failed = Signal(str)
    heatmapReady = Signal(str, dict)
    heatmapFailed = Signal(str)

    def __init__(self, source, record, destination, explain=False, generation_profile='stable', source_signature=None,
                 *, frame_only=False):
        super().__init__()
        self.source, self.record, self.destination = source, record, Path(destination)
        self.explain, self.generation_profile = explain, generation_profile
        self.frame_only = frame_only
        self.source_signature = source_signature
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def check_cancel(self):
        if self.cancel_event.is_set():
            raise InferenceCancelled()

    def check_source(self):
        self.check_cancel()
        if self.source_signature is not None:
            stat = Path(self.source).stat()
            if self.source_signature != dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns):
                raise ValueError('原文件已变化，请重新检测。')

    def run(self):
        try:
            self.check_source()
            from PIL import Image, ImageOps
            if self.record['frame_index'] >= 0:
                import cv2
                from .video_decode import read_frame, sparse_capture
                capture = sparse_capture(self.source)
                try:
                    self.check_cancel()
                    if not capture.isOpened():
                        raise ValueError('无法读取该视频采样帧')
                    frame = read_frame(capture, self.record['frame_index'])
                finally:
                    capture.release()
                self.check_source()
                image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                del frame
            else:
                with Image.open(self.source) as original:
                    image = ImageOps.exif_transpose(original).convert('RGB')
            self.frame_size = image.size
            self.destination.parent.mkdir(parents=True, exist_ok=True)
            if not self.frame_only:
                face = image.crop(self.record['bbox']) if self.record.get('bbox') else image.copy()
                face.thumbnail((1000, 1000))
                face.save(self.destination, format='PNG')
            frame_path = self.destination.with_name(self.destination.stem + '-frame.png')
            # Review has no crop or heatmap consumer. Resize in place in that case.
            preview = image if self.frame_only and not self.explain else image.copy()
            preview.thumbnail((2000, 2000))
            self.check_cancel()
            preview.save(frame_path, format='PNG')
            self.check_source()
            self.ready.emit('' if self.frame_only else str(self.destination), str(frame_path))
            if self.explain:
                try:
                    from .inference.heatmaps import explain_face, render_overlay
                    payload = explain_face(image, self.record, self.generation_profile, self.check_cancel)
                    self.check_source()
                    overlay = render_overlay(payload, image.size, self.record.get('bbox'), output_size=preview.size)
                    heatmap_path = self.destination.with_name(self.destination.stem + '-heatmap.png')
                    overlay.save(heatmap_path, format='PNG')
                    self.check_source()
                    self.heatmapReady.emit(str(heatmap_path), payload)
                except InferenceCancelled:
                    raise
                except Exception as error:
                    self.heatmapFailed.emit(str(error))
        except InferenceCancelled:
            pass
        except Exception as error:
            self.failed.emit(str(error))


VERDICTS = {
    'suspected_generation': '疑似 AI 整脸生成',
    'no_generation_detected': '未检出明显生成特征',
    'suspected_manipulation': '疑似换脸 / 面部篡改',
    'no_manipulation_detected': '未检出明显篡改特征',
    'no_face': '未找到人脸，无法判断',
    'multiple_face_results': '多张人脸，请逐脸查看',
}


def task_state(result, task):
    """Presentation tone follows actual decisions, including multi-face alerts."""
    if not result:
        return 'idle'
    if task in result.get('errors', {}):
        return 'unavailable'
    if result.get('media_type') == 'video':
        if task == 'generation':
            return 'unavailable'
        item = result.get('legacy_baseline', result)
        if result.get('temporal_review', {}).get('decision') == 'review_alerts':
            return 'attention'
    else:
        item = result.get('results', {}).get(task)
        if item is None:
            expected = 'whole_face_generation' if task == 'generation' else 'face_manipulation'
            item = result if result.get('task') == expected else {}
    decision = item.get('decision', '')
    if decision.startswith('suspected_') or any(f.get('decision', '').startswith('suspected_') for f in item.get('face_results', [])):
        return 'attention'
    if decision in {'no_generation_detected', 'no_manipulation_detected'}:
        return 'clear'
    if decision == 'multiple_face_results' and item.get('face_results') and all(
            f.get('decision') in {'no_generation_detected', 'no_manipulation_detected'}
            for f in item['face_results']):
        return 'clear'
    return 'unavailable'


def task_summary(result, task):
    if not result:
        return '等待检测'
    if task in result.get('errors', {}):
        return '检测未完成，请查看详情'
    if result.get('media_type') == 'video':
        if task == 'generation':
            return '视频暂不支持此项'
        item = result.get('legacy_baseline', result)
        if result.get('temporal_review', {}).get('decision') == 'review_alerts' and item.get('decision') != 'suspected_manipulation':
            return '局部片段需复核'
    else:
        item = result.get('results', {}).get(task)
        if item is None:
            expected = 'whole_face_generation' if task == 'generation' else 'face_manipulation'
            item = result if result.get('task') == expected else None
        if item is None:
            return '本次未运行此项'
    if item['decision'] == 'multiple_face_results' and item.get('face_results'):
        faces = item['face_results']
        flagged = sum(f['decision'].startswith('suspected_') for f in faces)
        if flagged:
            return f'{len(faces)} 张中有 {flagged} 张需复核'
        if task_state(result, task) == 'clear':
            return f'已分析的 {len(faces)} 张均未检出'
    return VERDICTS.get(item['decision'], '请查看详细结果')


def overview_rows(result, video, busy):
    """Two distinct checks for each medium. Frame alerts are not segment decisions."""
    if video:
        baseline = result.get('legacy_baseline', result)
        review = result.get('temporal_review', {}).get('decision')
        summary, state = {
            'review_alerts': ('局部片段需复核', 'attention'),
            'no_review_alerts': ('未触发片段提示', 'clear'),
        }.get(review, ('缺少可复核的相邻帧或规则', 'unavailable'))
        rows = [('整段篡改检测', VERDICTS.get(baseline.get('decision'), '无法判断'),
                 task_state({'results': {'manipulation': baseline}}, 'manipulation'),
                 '抽取最多 16 帧，检查每帧的主要人脸。'),
                ('短片段复核', summary, state, '对照相邻采样帧，查找需要回看的片段。')]
    else:
        rows = [(title, task_summary(result, key), task_state(result, key), hint) for title, key, hint in (
            ('AI 整脸生成', 'generation', '逐脸检查整张人脸的生成痕迹。'),
            ('换脸与面部篡改', 'manipulation', '检查换脸等修改痕迹，普通照片仅供参考。'))]
        if result.get('decision') == 'no_face':
            rows = [(title, '无法判断', 'unavailable', hint) for title, _, _, hint in rows]
    return [dict(title=title, summary=summary if result else hint,
                 state='working' if busy else state if result else 'idle')
            for title, summary, state, hint in rows]


def coverage_text(result):
    if not result:
        return ''
    skipped = result.get('unanalysed_faces', 0)
    if result.get('media_type') == 'video':
        total = result.get('sampled_frames', 0)
        with_face = result.get('face_frames', max(0, total - result.get('no_face_frames', 0)))
        text = f"采样 {total} 帧，{with_face} 帧有人脸"
    else:
        text = f"已分析 {result.get('faces', 0)} 张人脸" if result.get('faces') else '未找到可分析的人脸'
    return text + (f'，另有 {skipped} 张未分析' if skipped else '')


def detail_records(result):
    if not result:
        return []
    records = []
    if result.get('media_type') == 'video':
        for observation in result.get('observations', []):
            seconds = observation.get('seconds')
            frame = observation['frame_index']
            prefix = f'{seconds:.2f} 秒' if seconds is not None else f'帧 {frame}'
            for face in observation['faces']:
                records.append(dict(title=f'{prefix} · 人脸 #{face["face_id"]}',
                                    text=f'{VERDICTS.get(face["decision"], face["decision"])}\n模型分 {face["score"]:.4f} · 阈值 {face["threshold"]:.4f}',
                                    bbox=face['bbox'], frame_index=frame, task='manipulation',
                                    seconds=seconds, track_id=face.get('track_id'), quality=face.get('quality', {}),
                                    detected_bbox=face.get('detected_bbox'), landmarks=face.get('landmarks'),
                                    attention=face['decision'].startswith('suspected_'),
                                    face_id=face['face_id'], score=face['score'], threshold=face['threshold'],
                                    inference_device=result.get('inference_device'),
                                    model_sha256=result.get('model_sha256'), heatmap=face.get('heatmap')))
    else:
        tasks = result.get('results', {('generation' if result.get('task') == 'whole_face_generation' else 'manipulation'): result})
        for task, item in tasks.items():
            label = '生成' if task == 'generation' else '篡改'
            for face in item.get('face_results', []):
                records.append(dict(title=f'{label} · 人脸 #{face["face_id"]}',
                                    text=f'{VERDICTS.get(face["decision"], face["decision"])}\n模型分 {face["score"]:.4f} · 阈值 {face["threshold"]:.4f}',
                                    bbox=face.get('bbox'), frame_index=-1, task=task,
                                    quality=face.get('quality', {}),
                                    detected_bbox=face.get('detected_bbox'), landmarks=face.get('landmarks'),
                                    attention=face['decision'].startswith('suspected_'),
                                    face_id=face['face_id'], score=face['score'], threshold=face['threshold'],
                                    inference_device=item.get('inference_device'),
                                    model_sha256=item.get('model_sha256'), heatmap=face.get('heatmap')))
    return records


def photo_quality_hint(faces):
    """Mention each position once, even if both classifiers ran."""
    hints = {}
    for face in faces:
        summary = face.get('quality', {}).get('summary')
        if summary:
            hints.setdefault(face['face_id'], summary)
    if not hints:
        return ''
    number, suggestion = next(iter(hints.items()))
    suffix = f'，另有 {len(hints) - 1} 张需检查画质' if len(hints) > 1 else ''
    return f'人脸 #{number} · {suggestion}{suffix}'


def face_markers(records, size, selected=-1):
    """Project YuNet boxes, never the larger classifier crops, onto the displayed image."""
    width, height = size
    if not width or not height or not records:
        return []
    current = records[selected] if 0 <= selected < len(records) else records[0]
    markers = []
    for index, row in enumerate(records):
        if (row.get('frame_index'), row.get('task')) != (current.get('frame_index'), current.get('task')):
            continue
        box = row.get('detected_bbox')
        if not box or len(box) != 4 or not all(map(math.isfinite, box)):
            continue
        x, y, w, h = box
        left, top = max(x, 0), max(y, 0)
        right, bottom = min(x + w, width), min(y + h, height)
        if right <= left or bottom <= top:
            continue
        points = [dict(x=px / width, y=py / height) for px, py in (row.get('landmarks') or [])
                  if 0 <= px <= width and 0 <= py <= height]
        markers.append(dict(x=left / width, y=top / height, w=(right-left) / width,
                            h=(bottom-top) / height, points=points, number=row['face_id'],
                            detail=index, selected=index == selected, attention=row.get('attention', False)))
    return markers


def store_detail_heatmap(result, record, payload):
    """Persist only the selected face/task/frame, without changing its verdict."""
    if record['frame_index'] >= 0:
        faces = next(row['faces'] for row in result['observations']
                     if row['frame_index'] == record['frame_index'])
    else:
        item = result.get('results', {}).get(record['task'], result)
        faces = item['face_results']
    face = next(face for face in faces if face['face_id'] == record['face_id'])
    face['heatmap'] = payload
