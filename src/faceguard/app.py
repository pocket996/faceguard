"""Official Diting desktop application with independent local inference."""
import argparse
import json
import os
import sqlite3
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

from PySide6.QtCore import QObject, Property, QPropertyAnimation, QEasingCurve, QSettings, QSize, QStandardPaths, QTimer, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QFont, QIcon, QImageReader
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QSystemTrayIcon

from faceguard.history import HistoryStore
from faceguard.library import LibrarySession
from faceguard.local_data import LocalData, relink_source
from faceguard.detection import (DetectionWorker, DetailPreviewWorker, task_summary, task_state,
                                 detail_records, store_detail_heatmap, face_markers, coverage_text,
                                 overview_rows, photo_quality_hint)
from faceguard.live_faces import LiveFaces
from faceguard.photo_preview import PhotoPreview
from faceguard.preflight import PreflightSession
from faceguard.task_queue import TaskQueue
from faceguard.regression import RegressionSession
from faceguard.timeline import clip_range, video_timeline
from faceguard.model_registry import resource_status, generation_profiles
from faceguard.data_locations import resolve_data_path
from faceguard.reports import write_report
from faceguard.review import ReviewSession
from faceguard.cases import CaseLibrary
from faceguard.report_session import ReportSession

UI_DIRECTORY = Path(__file__).resolve().parent / 'ui'
# Keep Python-owned QML properties and rendering on the GUI thread on Windows.
os.environ.setdefault('QSG_RENDER_LOOP', 'basic')
PHOTOS = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff'}
VIDEOS = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v', '.wmv'}


class AppController(QObject):
    changed = Signal()
    settingsChanged = Signal()
    historyChanged = Signal()
    mediaOpened = Signal()
    detectionFinished = Signal()
    reviewChanged = Signal()
    trayRequested = Signal(str)

    def __init__(self, settings=None, history_path=None):
        super().__init__()
        self.settings = settings if settings is not None else QSettings('FaceGuard', 'Diting')
        self._name, self._url, self._metadata, self._error = '', QUrl(), '', ''
        self._kind = 'image'
        self._reduced = self.settings.value('reducedMotion', False, type=bool)
        self._onboarding_dismissed = self.settings.value('onboardingDismissed', False, type=bool)
        self._topmost = self.settings.value('topmost', False, type=bool)
        self._pet = False
        self.window = None
        self.tray = None
        self.work_geometry = None
        self._transitioning = False
        self._fade = None
        self._worker, self._analyzer = None, None
        self._photo_preview = PhotoPreview()
        self._live_faces = LiveFaces()
        self._preflight = PreflightSession(self)
        self._photo_preview.changed.connect(self._preview_changed)
        self._photo_size = self._frame_size = (0, 0)
        self._generation_models = generation_profiles()
        selected = self.settings.value('generationModel', 'stable')
        self._generation_model_index = next((i for i, p in enumerate(self._generation_models) if p['id'] == selected), 0)
        self._busy, self._cancelling = False, False
        self._pause_requested = self._paused = self._closing = False
        self._queue = TaskQueue(self, PHOTOS, VIDEOS)
        self._queue.runningChanged.connect(self.changed)
        self._regression = RegressionSession(self)
        self._regression.runningChanged.connect(self.changed)
        self._queue_preview = ''
        self._source_signature = None
        self._progress, self._result = '', {}
        self._published_result = self._result
        self._selected_record = {}
        self.changed.connect(self._refresh_review)
        self._history_id, self._batch_id = None, ''
        self._detail_url, self._detail_text = QUrl(), ''
        self._frame_url = QUrl()
        self._heatmap_url, self._heatmap_status = QUrl(), '选择人脸后查看模型关注区域'
        self._detail_busy, self._selected_detail, self._pending_detail = False, -1, None
        self._preview_workers, self._preview_token = [], None
        self._preview_directory = None
        self._engine_ready, self._engine_status = resource_status()
        if history_path is None:
            history_path = (Path(self.settings.fileName()).parent / 'history.sqlite3' if settings is not None
                            else Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)) / 'history.sqlite3')
        self.history = HistoryStore(history_path)
        self._review = ReviewSession(self.history, self)
        self._review.stored.connect(self.historyChanged)
        self._cases = CaseLibrary(self.history, self._review, self)
        self.historyChanged.connect(self._cases.refresh)
        self._cases.stored.connect(self.historyChanged)
        self._report = ReportSession(self)
        self._library = LibrarySession(self)
        self._local_data = LocalData(self)

    library = Property(QObject, lambda self: self._library, constant=True)
    localData = Property(QObject, lambda self: self._local_data, constant=True)
    fileName = Property(str, lambda self: self._name, notify=changed)
    previewUrl = Property(QUrl, lambda self: self._url, notify=changed)
    metadata = Property(str, lambda self: self._metadata, notify=changed)
    errorText = Property(str, lambda self: self._error, notify=changed)
    mediaKind = Property(str, lambda self: self._kind, notify=changed)
    petMode = Property(bool, lambda self: self._pet, notify=settingsChanged)
    petTransitioning = Property(bool, lambda self: self._transitioning, notify=settingsChanged)
    reducedMotion = Property(bool, lambda self: self._reduced, notify=settingsChanged)
    onboardingDismissed = Property(bool, lambda self: self._onboarding_dismissed, notify=settingsChanged)
    topmost = Property(bool, lambda self: self._topmost, notify=settingsChanged)
    historyRecords = Property('QVariantList', lambda self: self.history.list(), notify=historyChanged)
    historyCount = Property(int, lambda self: self._library.total, notify=historyChanged)
    generationModels = Property('QVariantList', lambda self: self._generation_models, notify=settingsChanged)
    generationModelIndex = Property(int, lambda self: self._generation_model_index, notify=settingsChanged)
    generationModelLabel = Property(str, lambda self: self._generation_models[self._generation_model_index]['label'], notify=settingsChanged)
    generationModelNotice = Property(str, lambda self: self._generation_models[self._generation_model_index].get('notice', '此候选仍可能漏检陌生生成工具，请同时关注真实照片误报。'), notify=settingsChanged)
    busy = Property(bool, lambda self: self._busy or self._queue.running or self._regression.running, notify=changed)
    regression = Property(QObject, lambda self: self._regression, constant=True)
    pauseRequested = Property(bool, lambda self: self._pause_requested, notify=changed)
    paused = Property(bool, lambda self: self._paused, notify=changed)
    canPause = Property(bool, lambda self: self._worker is not None and not self._cancelling and not self._result, notify=changed)
    taskQueue = Property(QObject, lambda self: self._queue, constant=True)
    preflight = Property(QObject, lambda self: self._preflight, constant=True)
    cancelling = Property(bool, lambda self: self._cancelling, notify=changed)
    engineReady = Property(bool, lambda self: self._engine_ready, notify=changed)
    engineStatus = Property(str, lambda self: self._engine_status, notify=changed)
    progressText = Property(str, lambda self: self._progress, notify=changed)
    hasResult = Property(bool, lambda self: bool(self._result), notify=changed)
    partialResult = Property(bool, lambda self: bool(self._result.get('errors')), notify=changed)
    hasFaces = Property(bool, lambda self: bool(self._result.get('faces')), notify=changed)
    overviewRows = Property('QVariantList', lambda self: overview_rows(self._result, self._kind == 'video', self._busy), notify=changed)
    coverageText = Property(str, lambda self: coverage_text(self._result), notify=changed)
    locationText = Property(str, lambda self: self._photo_preview.status, notify=changed)
    liveFaces = Property(QObject, lambda self: self._live_faces, constant=True)
    review = Property(QObject, lambda self: self._review, constant=True)
    cases = Property(QObject, lambda self: self._cases, constant=True)
    report = Property(QObject, lambda self: self._report, constant=True)
    videoTimeline = Property('QVariantMap', lambda self: video_timeline(self._result), notify=reviewChanged)
    reviewItems = Property('QVariantList', lambda self: [
        dict(title=r['title'], attention=r['attention']) for r in detail_records(self._result)
    ], notify=reviewChanged)
    photoQualityHint = Property(str, lambda self: self.photo_quality_hint(), notify=changed)
    selectedIssues = Property('QStringList', lambda self: self._selected_record.get('quality', {}).get('issues', []), notify=changed)
    selectedClip = Property('QVariantMap', lambda self: clip_range(self._result, self._selected_record), notify=changed)
    photoMarkers = Property('QVariantList', lambda self: self.photo_markers(), notify=changed)
    detailMarkers = Property('QVariantList', lambda self: self.detail_markers(), notify=changed)
    generationSummary = Property(str, lambda self: ('视频暂不支持此项' if self._kind == 'video' and not self._result else task_summary(self._result, 'generation')), notify=changed)
    manipulationSummary = Property(str, lambda self: task_summary(self._result, 'manipulation'), notify=changed)
    generationState = Property(str, lambda self: 'unavailable' if self._kind == 'video' else ('working' if self._busy else task_state(self._result, 'generation')), notify=changed)
    manipulationState = Property(str, lambda self: 'working' if self._busy else task_state(self._result, 'manipulation'), notify=changed)
    resultDetails = Property('QVariantList', lambda self: detail_records(self._result), notify=changed)
    resultText = Property(str, lambda self: self.result_text(), notify=changed)
    detailPreviewUrl = Property(QUrl, lambda self: self._detail_url, notify=changed)
    selectedFrameUrl = Property(QUrl, lambda self: self._frame_url, notify=changed)
    selectedDetailText = Property(str, lambda self: self._detail_text, notify=changed)
    heatmapUrl = Property(QUrl, lambda self: self._heatmap_url, notify=changed)
    heatmapStatus = Property(str, lambda self: self._heatmap_status, notify=changed)
    detailBusy = Property(bool, lambda self: self._detail_busy, notify=changed)
    selectedDetailIndex = Property(int, lambda self: self._pending_detail if self._pending_detail is not None else self._selected_detail, notify=changed)

    @Slot()
    def _preview_changed(self):
        preview = self._photo_preview
        if self._kind == 'image' and preview.status and preview.status != '正在定位人脸':
            self._preflight.from_photo(preview.faces, preview.size, preview.status)
        self.changed.emit()

    @Slot()
    def _refresh_review(self):
        # Selections and cached heatmaps must not rebuild the timeline or the face list.
        if self._published_result is not self._result:
            self._published_result = self._result
            if not self._result:
                self._batch_id = ''
                self._review.reset()
            self.reviewChanged.emit()

    def photo_quality_hint(self):
        if self._kind != 'image':
            return ''
        return photo_quality_hint(detail_records(self._result) if self._result else self._photo_preview.faces)

    @Slot(result=bool)
    def canReplay(self):
        if self._busy or not self.selectedClip:
            return False
        try:
            stat = Path(self._url.toLocalFile()).stat()
            if self._result.get('source_signature') == dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns):
                return True
        except OSError:
            pass
        self.showError('原视频已变化或无法读取，请重新选择并检测。')
        return False

    def photo_markers(self):
        if self._kind != 'image':
            return []
        if self._result:
            return face_markers(detail_records(self._result), self._photo_size)
        return face_markers(self._photo_preview.faces, self._photo_preview.size)

    def detail_markers(self):
        if self._selected_detail < 0 or self._frame_url.isEmpty():
            return []
        return face_markers(detail_records(self._result), self._frame_size, self._selected_detail)

    def _reset_detail(self):
        self._selected_record = {}
        for worker in self._preview_workers:
            worker.cancel()
        self._detail_url, self._detail_text, self._preview_token = QUrl(), '', None
        self._frame_url = QUrl()
        self._heatmap_url, self._heatmap_status = QUrl(), '选择人脸后查看模型关注区域'
        self._detail_busy, self._selected_detail, self._pending_detail = False, -1, None

    @Slot()
    def ensureDetail(self):
        if self.selectedDetailIndex < 0 and not self._busy and detail_records(self._result):
            self.selectDetail(0)

    @Slot()
    def cancelDetail(self):
        for worker in self._preview_workers:
            worker.cancel()
        self._preview_token, self._pending_detail = None, None
        self._detail_busy = False
        self._heatmap_status = '热力图计算已取消，可重新选择人脸'
        self.changed.emit()

    @Slot(int)
    def selectDetail(self, index):
        records = detail_records(self._result)
        if self._busy or not 0 <= index < len(records):
            return
        # Keep only the most recent selection, with at most one decoder/model job.
        if self._preview_workers:
            self._reset_detail()
            self._pending_detail = index
            self._detail_busy = True
            self._heatmap_status = '正在切换人脸'
            self.changed.emit()
            return
        signature = self._result.get('source_signature')
        try:
            stat = Path(self._url.toLocalFile()).stat()
            if signature != dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns):
                raise ValueError('原文件已变化，请重新检测后查看人脸。')
        except (OSError, ValueError) as error:
            self.showError(str(error))
            return
        record = records[index]
        self._selected_record = record
        self._detail_text = record['title'] + '\n' + record['text']
        self._detail_url = QUrl()
        self._frame_url = QUrl()
        self._heatmap_url = QUrl()
        self._selected_detail, self._detail_busy = index, True
        self._heatmap_status = '正在计算模型关注区域'
        token = uuid4().hex
        self._preview_token = token
        if self._preview_directory is None:
            self._preview_directory = tempfile.TemporaryDirectory(prefix='faceguard-preview-')
        destination = Path(self._preview_directory.name) / (token + '.png')
        worker = DetailPreviewWorker(self._url.toLocalFile(), record, destination,
                                     explain=True, generation_profile=self._result.get('generation_model_profile', 'stable'),
                                     source_signature=signature)
        self._preview_workers.append(worker)
        def ready(filename, frame_filename):
            if token == self._preview_token:
                self._frame_size = worker.frame_size
                self._detail_url = QUrl.fromLocalFile(filename)
                self._frame_url = QUrl.fromLocalFile(frame_filename)
                self.changed.emit()
        def failed(message):
            if token == self._preview_token:
                self._heatmap_status = '热力图不可用：' + message
                self.showError('人脸预览失败：' + message)
        def heatmap_ready(filename, payload):
            if token == self._preview_token:
                self._heatmap_url = QUrl.fromLocalFile(filename)
                positive = any(value > 0 for row in payload['grid'] for value in row)
                self._heatmap_status = ('颜色表示支持“' + ('整脸生成' if record['task'] == 'generation' else '面部篡改')
                                        + '”判断的关注强度；每张图独立归一化' if positive
                                        else '所选人脸没有可显示的正向关注响应')
                store_detail_heatmap(self._result, record, payload)
                self._record_result(self._result, 'partial' if self._result.get('errors') else 'completed')
                self.changed.emit()
        def heatmap_failed(message):
            if token == self._preview_token:
                self._heatmap_status = '热力图不可用：' + message
                self.changed.emit()
        def finished():
            self._preview_workers.remove(worker)
            worker.deleteLater()
            if token == self._preview_token:
                self._detail_busy = False
                self.changed.emit()
            if self._pending_detail is not None:
                pending, self._pending_detail = self._pending_detail, None
                self.selectDetail(pending)
        worker.ready.connect(ready)
        worker.failed.connect(failed)
        worker.heatmapReady.connect(heatmap_ready)
        worker.heatmapFailed.connect(heatmap_failed)
        worker.finished.connect(finished)
        worker.start()
        self.changed.emit()

    def result_text(self):
        if not self._result:
            return '检测完成后显示逐脸或视频采样结果。'
        from faceguard.inference.result_text import result_lines
        return '\n'.join(result_lines(self._result))

    def check_engine(self):
        old_status = self._engine_status
        self._engine_ready, self._engine_status = resource_status()
        if not self._engine_ready:
            self.showError(self._engine_status)
        else:
            if self._error == old_status:
                self._error = ''
            self.changed.emit()
        return self._engine_ready

    def queue_preview(self, key):
        self._queue_preview = key

    def run_queued(self, row):
        if not self.load_file(row['path'], record_history=False, queued=True):
            reason = self._error
            self._clear_media()
            self.showError(f"无法打开「{row['name']}」{reason}")
            row['info'] = reason
            return False
        self._queue_preview = row['id']
        self._history_id = row['record'] or None
        if self._history_id:
            try:
                if not self.history.get(self._history_id):
                    self._history_id = None
            except (OSError, sqlite3.Error):
                self.showError('无法访问历史记录，请稍后重试。')
                return False
        self._begin_detection()
        return True

    @Slot()
    def startDetection(self):
        if self.busy or self._review.busy or self._report.busy or self._local_data.busy or not self._name or self._closing:
            return
        if self._queue_preview and self._queue.start_preview(self._queue_preview):
            return
        if self.check_engine():
            self._begin_detection()

    def _begin_detection(self):
        self._pause_requested = self._paused = False
        self._batch_id = ''
        self._busy, self._cancelling, self._result, self._error = True, False, {}, ''
        if not self._history_id:
            self._add_history(Path(self._url.toLocalFile()))
        self._reset_detail()
        self._progress = '正在校验并加载本机模型'
        self._worker = DetectionWorker(self._url.toLocalFile(), analyzer=self._analyzer,
                                       source_signature=self._source_signature,
                                       generation_profile=self._generation_models[self._generation_model_index]['id'])
        self._worker.progress.connect(self._on_progress)
        self._worker.suspended.connect(self._on_paused)
        self._worker.completed.connect(self._on_result)
        self._worker.failed.connect(self._on_failure)
        self._worker.cancelled.connect(self._on_cancelled)
        self._worker.finished.connect(self._on_worker_finished)
        self._record_result(None, 'running')
        self.changed.emit()
        self._worker.start()

    @Slot(int)
    def setGenerationModel(self, index):
        if self.busy or self._review.busy or not 0 <= index < len(self._generation_models) or index == self._generation_model_index:
            return
        self._generation_model_index = index
        self.settings.setValue('generationModel', self._generation_models[index]['id'])
        self._analyzer = None
        self._result = {}
        self._reset_detail()
        if self._name and self._kind == 'image' and not self._photo_preview.status:
            self._photo_preview.start(Path(self._url.toLocalFile()))
        self._progress = '生成模型已切换，请重新检测；历史记录保留原结果'
        self.settingsChanged.emit()
        self.changed.emit()

    @Slot()
    def togglePause(self):
        if self.canPause:
            self._pause_requested = not self._pause_requested
            self._paused = False
            self._worker.set_paused(self._pause_requested)
            self.changed.emit()

    @Slot()
    def _on_paused(self):
        if self._pause_requested and not self._cancelling:
            self._paused = True
            self.changed.emit()

    @Slot()
    def cancelDetection(self):
        if self._busy and self._worker and not self._result:
            self._pause_requested = self._paused = False
            self._cancelling = True
            self._progress = '正在取消，等待当前模型或采样步骤结束'
            self._worker.cancel()
            self.changed.emit()

    @Slot(str, int, int)
    def _on_progress(self, stage, done, total):
        if self._cancelling:
            return
        names = {'loading_models': '校验并加载模型', 'reading_image': '读取照片与检测人脸',
                 'reading_video': '读取视频', 'inference': '分析人脸特征',
                 'video_coverage': '视频覆盖采样', 'video_refinement': '视频局部复核采样'}
        self._progress = names.get(stage, stage) + (f' · {done}/{total}' if total else '')
        self.changed.emit()

    def _record_result(self, result, status, new_batch=False):
        if self._history_id:
            try:
                batch = self.history.set_result(self._history_id, result, status,
                                                new_batch=new_batch, batch_id=self._batch_id if result else '')
                if result:
                    self._batch_id = batch
                self.historyChanged.emit()
            except (OSError, sqlite3.Error):
                self._error = '检测状态未能写入历史记录，可手动保存报告。'

    @Slot(dict)
    def _on_result(self, result):
        if self._cancelling:
            self._on_cancelled()
            return
        self._result = result
        self._progress = '检测完成' if not result.get('errors') else '部分检测完成，请查看详情'
        self._record_result(result, 'partial' if result.get('errors') else 'completed', new_batch=True)
        self._queue.resolve('partial' if result.get('errors') else 'completed',
                            result=result, record=self._history_id, batch=self._batch_id)
        self._review.bind(self._url.toLocalFile(), result, self._history_id, self._batch_id, self._photo_size)
        self.changed.emit()
        self.detectionFinished.emit()

    @Slot(str)
    def _on_failure(self, message):
        if self._cancelling:
            self._on_cancelled()
            return
        self._error, self._progress = '检测未完成：' + message, '检测未完成'
        self._record_result(None, 'failed')
        self._queue.resolve('failed', message, record=self._history_id)
        self.changed.emit()

    @Slot()
    def _on_cancelled(self):
        self._result, self._progress = {}, '检测已取消'
        self._record_result(None, 'cancelled')
        self._queue.resolve('cancelled', '可重新加入待检测列表', record=self._history_id)
        self.changed.emit()

    @Slot()
    def _on_worker_finished(self):
        worker = self._worker
        self._analyzer = worker.analyzer
        self._worker, self._busy, self._cancelling = None, False, False
        self._pause_requested = self._paused = False
        worker.deleteLater()
        if self._queue.current:
            self._queue.finished()
        self.changed.emit()

    def export_report(self, filename):
        if not self._result:
            raise ValueError('请先完成检测。')
        if Path(filename).suffix.lower() == '.json':
            write_report(filename, self._result, self.result_text())
            return
        from faceguard.report_export import export_document
        from faceguard.report_model import build_document, edition
        doc, _ = build_document(self._result, self._batch_id)
        export_document(filename, edition(doc))

    @Slot()
    def saveReport(self):
        if not self._result:
            return
        filename, selected_filter = QFileDialog.getSaveFileName(
            None, '保存检测报告', Path(self._name).stem + '-检测报告.pdf',
            'PDF 文档 (*.pdf);;文本文档 (*.txt)')
        if filename:
            try:
                if not Path(filename).suffix:
                    filename += '.txt' if '*.txt' in selected_filter else '.pdf'
                self.export_report(filename)
            except (OSError, ValueError) as error:
                self.showError('报告保存失败：' + str(error))

    @Slot()
    def shutdown(self):
        if self._closing:
            return
        self._closing = True
        self._regression.shutdown()
        self._queue.shutdown()
        self._preflight.shutdown()
        self._report.shutdown()
        self._cases.preview.shutdown()
        self._cases.roundReport.shutdown()
        self._review.shutdown()
        self._live_faces.shutdown()
        self._photo_preview.shutdown()
        self._reset_detail()
        if self._worker:
            self._cancelling = True
            self._worker.cancel()
            self._worker.wait()
            if self._busy and not self._result:
                self._record_result(None, 'cancelled')
        for worker in self._preview_workers:
            worker.wait()
        self._local_data.shutdown()
        if self._preview_directory is not None:
            self._preview_directory.cleanup()
            self._preview_directory = None
        self.savePreferences()

    @Slot(str)
    def chooseFile(self, kind):
        if self.busy or self._review.busy or self._report.busy or self._local_data.busy:
            self.showError('请等待检测完成或取消后再更换文件。')
            return
        types = {'image': ('照片', PHOTOS), 'video': ('视频', VIDEOS), 'media': ('照片或视频', PHOTOS | VIDEOS),
                 'queue': ('照片或视频', PHOTOS | VIDEOS)}
        label, extensions = types[kind]
        filters = label + ' (' + ' '.join('*' + ext for ext in sorted(extensions)) + ')'
        paths, _ = QFileDialog.getOpenFileNames(None, '选择' + label + '（可多选）', '', filters)
        if paths:
            self._import_files(paths, kind=='queue')

    def _import_files(self, paths, queue=False):
        if self._local_data.busy:
            return
        if len(paths)==1 and not queue:
            if paths[0]:
                self.load_file(paths[0])
            else:
                self.showError('请选择本机照片或视频，不支持网络地址。')
        elif paths and not self._review.busy and not self._report.busy:
            self._queue.add_files(paths)
            if self._pet:
                self.togglePet()
            self._queue.openRequested.emit()

    @Slot('QVariantList', bool)
    def dropFiles(self, urls, queue=False):
        local = [value if isinstance(value,QUrl) else QUrl(str(value)) for value in urls]
        self._import_files([url.toLocalFile() if url.isLocalFile() else '' for url in local], queue)

    @Slot(QUrl)
    def dropFile(self, url):
        if url.isLocalFile():
            self.load_file(url.toLocalFile())
        else:
            self.showError('请选择本机照片或视频，不支持网络地址。')

    def _add_history(self, path):
        try:
            self._history_id = self.history.add(path, self._kind, self._metadata)
            self.historyChanged.emit()
        except (OSError, sqlite3.Error):
            self._error = '文件已打开，但历史记录写入失败。'

    def load_file(self, filename, record_history=True, *, queued=False):
        if (self._busy or self._regression.running or (self._queue.running and not queued)
                or self._review.busy or self._report.busy or self._local_data.busy):
            self.showError('请等待检测完成或取消后再更换文件。')
            return False
        path = resolve_data_path(filename)
        try:
            if not path.is_file():
                raise ValueError('文件不存在或无法读取，请重新选择。')
            suffix = path.suffix.lower()
            if suffix not in PHOTOS | VIDEOS:
                raise ValueError('暂不支持此格式，请选择照片或视频。')
            stat = path.stat()
            size = stat.st_size
            if not size:
                raise ValueError('这是一个空文件，请重新选择。')
            metadata = f'{size / 1024 / 1024:.2f} MB  ·  {suffix[1:].upper()}'
            kind = 'image' if suffix in PHOTOS else 'video'
            if kind == 'image':
                reader = QImageReader(str(path))
                reader.setAutoTransform(True)
                if not reader.canRead():
                    raise ValueError('照片无法解码，文件可能损坏或格式不受支持。')
                dimensions = reader.size()
                if dimensions.width() * dimensions.height() > 80_000_000:
                    raise ValueError('照片尺寸过大，请将分辨率缩小到 8000 万像素以内。')
                decoded = reader.read()
                if decoded.isNull():
                    raise ValueError('照片读取失败，请重新选择。')
                dimensions = decoded.size()
                metadata += f'  ·  {dimensions.width()} × {dimensions.height()}'
            url = QUrl.fromLocalFile(str(path.resolve()))
            if url == self._url:
                # Same path can point to replacement bytes after a failed attempt.
                self._url = QUrl()
                self.changed.emit()
            self._source_signature = dict(size=size, mtime_ns=stat.st_mtime_ns)
            self._name, self._url = path.name, url
            self._queue_preview = ''
            self._preflight.clear()
            self._metadata, self._kind, self._error = metadata, kind, ''
            self._result, self._progress, self._history_id = {}, '', None
            self._reset_detail()
            self._photo_size = (dimensions.width(), dimensions.height()) if kind == 'image' else (0, 0)
            if kind == 'image':
                self._photo_preview.start(path)
            else:
                self._photo_preview.clear()
                self._preflight.inspect(str(path))
            if record_history:
                self._add_history(path)
            self.changed.emit()
            if self._pet and not queued:
                self.togglePet()
            if not queued:
                self.mediaOpened.emit()
            return True
        except (OSError, ValueError) as error:
            self.showError(str(error))
            return False

    @Slot(str, result=bool)
    def reopenRecord(self, identifier):
        return self.reopenBatch(identifier, '', '')

    @Slot(str, str, str, result=bool)
    def reopenBatch(self, identifier, batch_id, review_id, *, workspace=False):
        record = self.history.get(identifier, batch_id)
        if record is None:
            self.showError('这条历史记录已不存在。')
            return False
        if not self.load_file(record['file_path'], record_history=False):
            return False
        self._history_id = identifier
        if record.get('result_json'):
            try:
                restored = json.loads(record['result_json'])
                # Validate required fields before publishing the result to any QML bindings.
                detail_records(restored)
                self._result = restored
                signature = self._result.get('source_signature')
                stat = Path(self._url.toLocalFile()).stat()
                if signature != dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns):
                    self._result = {}
                    self._progress = '原文件已变化或缺少版本记录，请重新检测'
                else:
                    self._batch_id = record.get('batch_id', '')
                    self._review.bind(self._url.toLocalFile(), self._result, identifier, self._batch_id,
                                      self._photo_size, record.get('reviews', []), record.get('read_keys', []))
                    self._photo_preview.clear()
                    if self._kind == 'image':
                        faces = next(iter(self._result.get('results', {}).values()), self._result).get('face_results', [])
                        self._preflight.from_photo(faces, self._photo_size, '历史检测' if faces else '未找到人脸')
                    self._progress = '已读取上次检测记录'
            except (TypeError, ValueError, KeyError, IndexError, AttributeError, OSError):
                self._result = {}
                self._error = '历史结果不完整或原文件无法读取，请重新检测。'
        self.changed.emit()
        if batch_id or review_id:
            if not self._result:
                return False
            if workspace:
                return True
            if review_id:
                return self._review.focusNote(review_id)
            return self._review.enter(-1)
        return True

    @Slot(str)
    def deleteRecord(self, identifier):
        if self.busy or self._local_data.busy:
            return
        self.history.delete(identifier)
        self._queue.forget_history(identifier)
        if identifier == self._history_id:
            self._history_id, self._batch_id = None, ''
            self._review.forget()
        self.historyChanged.emit()

    @Slot()
    def clearHistory(self):
        if self.busy or self._local_data.busy:
            return
        self.history.clear()
        self._queue.forget_history()
        self._history_id, self._batch_id = None, ''
        self._review.forget()
        self.historyChanged.emit()

    @Slot(str, str, result=bool)
    def relinkRecord(self, identifier, batch_id):
        if not self._local_data.ready():
            return False
        try:
            row = self.history.get(identifier, batch_id)
            if not row or not batch_id:
                raise ValueError('找不到可重新关联的批次。')
            extensions = PHOTOS if row['kind'] == 'image' else VIDEOS
            name, _ = QFileDialog.getOpenFileName(None, '为本次导入的所有批次选择原件（核对大小与修改时间）',
                                                  '', '原件 (' + ' '.join('*' + e for e in sorted(extensions)) + ')')
            if not name:
                self.showError('')
                return False
            path = relink_source(self.history, identifier, batch_id, name, extensions)
        except ValueError as exc:
            self.showError(str(exc))
            return False
        except (sqlite3.Error, OSError, RuntimeError):
            self.showError('无法关联该文件，请检查原件和本机历史库。')
            return False
        self._queue.relinked(identifier, path)
        if self._history_id == identifier:
            self._clear_media()
            self._report.reset()
        self._error = ''
        self.changed.emit()
        self.historyChanged.emit()
        return True

    def clear_workspace(self):
        self._queue.clear()
        self._regression.clear()
        self._clear_media()
        self._report.reset()
        self._library.reset()
        self.changed.emit()
        cleaned = self._review.clear_previews()
        if self._preview_directory is not None:
            try:
                self._preview_directory.cleanup()
                self._preview_directory = None
            except OSError:
                cleaned = False
        if not cleaned:
            self.showError('部分预览文件暂时被占用，可稍后重新清理。')
        return cleaned

    def replace_history(self, store):
        cleaned = self.clear_workspace()
        self._cases.resetView()
        self.history = self._review.history = self._cases.history = store
        self.historyChanged.emit()
        return cleaned

    @Slot(str)
    def showError(self, message):
        self._error = message
        self.changed.emit()

    @Slot()
    def clearFile(self):
        if self.busy:
            self.showError('请先取消正在进行的检测。')
            return
        self._clear_media()
        self.changed.emit()

    def _clear_media(self):
        self._name, self._url, self._metadata, self._error = '', QUrl(), '', ''
        self._source_signature = None
        self._kind, self._photo_size = 'image', (0,0)
        self._queue_preview = ''
        self._preflight.clear()
        self._result, self._progress, self._history_id = {}, '', None
        self._reset_detail()
        self._photo_preview.clear()

    @Slot(bool)
    def setOnboardingDismissed(self, value):
        if value != self._onboarding_dismissed:
            self._onboarding_dismissed = value
            self.settings.setValue('onboardingDismissed', value)
            self.settingsChanged.emit()

    @Slot()
    def savePreferences(self):
        if self._pet and self.window:
            self.settings.setValue('petX', self.window.x())
            self.settings.setValue('petY', self.window.y())
        self.settings.sync()

    @Slot()
    def toggleReducedMotion(self):
        self._reduced = not self._reduced
        self.settings.setValue('reducedMotion', self._reduced)
        self.settingsChanged.emit()

    @Slot()
    def toggleTopmost(self):
        self._topmost = not self._topmost
        self.settings.setValue('topmost', self._topmost)
        if self.window:
            self.window.setFlag(Qt.WindowType.WindowStaysOnTopHint, self._topmost)
            self.window.show()
        self.settingsChanged.emit()

    @Slot()
    def togglePet(self):
        if not self.window or self._transitioning:
            return
        if self._reduced or not self.window.isVisible():
            self._apply_pet_mode()
            return
        self._transitioning = True
        self.settingsChanged.emit()
        self._animate_opacity(0, 140, self._switch_then_reveal)

    def _animate_opacity(self, target, duration, finished):
        animation = QPropertyAnimation(self.window, b'opacity', self)
        self._fade = animation
        animation.setStartValue(self.window.opacity())
        animation.setEndValue(target)
        animation.setDuration(duration)
        animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        completed = False

        def complete():
            nonlocal completed
            if completed:
                return
            completed = True
            animation.stop()
            self.window.setOpacity(target)
            finished()
            animation.deleteLater()

        animation.finished.connect(complete)
        # Windows may suspend Qt's frame clock while a transparent window is
        # resized/occluded. A wall-clock fallback prevents an invisible app.
        QTimer.singleShot(duration + 100, complete)
        animation.start()

    def _switch_then_reveal(self):
        self._apply_pet_mode()
        self._animate_opacity(1, 180, self._finish_transition)

    def _finish_transition(self):
        self.window.setOpacity(1)
        self._transitioning = False
        self.settingsChanged.emit()

    def _apply_pet_mode(self):
        screen = self.window.screen().availableGeometry()
        if not self._pet:
            self.work_geometry = self.window.geometry()
            self._pet = True
            self.settingsChanged.emit()
            self.window.setMinimumSize(QSize(260, 320))
            self.window.resize(300, 370)
            x = self.settings.value('petX', screen.right() - 325, type=int)
            y = self.settings.value('petY', screen.bottom() - 405, type=int)
            self.window.setPosition(max(screen.left(), min(x, screen.right() - 300)),
                                    max(screen.top(), min(y, screen.bottom() - 370)))
        else:
            self.settings.setValue('petX', self.window.x())
            self.settings.setValue('petY', self.window.y())
            self._pet = False
            self.settingsChanged.emit()
            if self.work_geometry:
                self.window.setGeometry(self.work_geometry)
            self.window.setMinimumSize(QSize(1080, 720))
        self.window.show()

    @Slot()
    def hideWindow(self):
        if self.window:
            if self.tray and self.tray.isVisible():
                self.window.hide()
            else:
                self.window.showMinimized()

    @Slot()
    def showWorkbench(self):
        if self._pet:
            self.togglePet()
        self.window.setProperty('activePage', 'workspace')
        self.window.showNormal()
        self.window.raise_()
        self.window.requestActivate()

    def install_tray(self, application, icon):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(icon, application)
        self.tray.setToolTip('谛听 · 青玉守真')
        menu = QMenu()
        menu.addAction('打开检测工作台', lambda: self.trayRequested.emit('workspace'))
        menu.addAction('桌宠 / 工作台', lambda: self.trayRequested.emit('pet'))
        menu.addAction('选择照片', lambda: self.trayRequested.emit('image'))
        menu.addAction('选择视频', lambda: self.trayRequested.emit('video'))
        menu.addSeparator()
        menu.addAction('退出', lambda: self.trayRequested.emit('quit'))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.trayRequested.emit('workspace')
                                   if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.tray.show()


def main():
    parser = argparse.ArgumentParser(description='谛听 · 青玉守真 — FaceGuard 正式桌面界面')
    parser.add_argument('--pet', action='store_true', help='以透明桌宠模式启动')
    parser.add_argument('--file', type=Path, help='启动时预览本机媒体文件')
    args = parser.parse_args()
    application = QApplication([sys.argv[0]])
    application.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    application.setApplicationName('谛听 · FaceGuard')
    application.setOrganizationName('FaceGuard')
    icon = QIcon(str(UI_DIRECTORY / 'brand.svg'))
    application.setWindowIcon(icon)
    controller = AppController()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty('controller', controller)
    engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY / 'Main.qml')))
    if not engine.rootObjects():
        raise SystemExit('无法加载谛听界面，请检查 Qt Quick 图形运行环境。')
    controller.window = engine.rootObjects()[0]
    application.aboutToQuit.connect(controller.shutdown)
    if controller.topmost:
        controller.window.setFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        controller.window.show()
    controller.install_tray(application, icon)
    if args.file:
        controller.load_file(args.file)
    if args.pet:
        QTimer.singleShot(200, controller.togglePet)
    raise SystemExit(application.exec())
