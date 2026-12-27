"""Descriptive input checks on the visible YuNet box, independent of classification."""
import math

import cv2
import numpy as np


def assess_face_quality(frame, detected_bbox):
    """Measure an original-pixel (x, y, width, height) box in an 8-bit BGR frame.

    These conservative heuristics are suggestions for choosing a clearer source.
    The Laplacian measures local detail and cannot distinguish blur, compression,
    noise or naturally smooth regions.
    """
    height, width = frame.shape[:2]
    x, y, w, h = map(float, detected_bbox)
    if w <= 0 or h <= 0 or not all(map(math.isfinite, (x, y, w, h))):
        return dict(issues=[], metrics={}, summary='')

    short_side = min(w, h)
    margin = min(x / w, y / h, (width - x - w) / w, (height - y - h) / h)
    metrics = dict(short_side_px=short_side, edge_margin_ratio=margin)
    issues = []
    if short_side < 64:
        issues.append('人脸偏小，建议换用分辨率更高的原片')
    if margin < .05:
        issues.append('人脸靠近画面边缘，建议选用有留白的原片')

    # Keep the classifier's padded square crop entirely separate. Only inspect
    # pixels actually present in the detected box, even if it crosses an edge.
    left, top = max(0, math.floor(x)), max(0, math.floor(y))
    right, bottom = min(width, math.ceil(x + w)), min(height, math.ceil(y + h))
    if left < right and top < bottom:
        sample = cv2.resize(frame[top:bottom, left:right], (96, 96), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
        dark = float(np.mean(gray <= 32))
        bright = float(np.mean(gray >= 224))
        detail = float(cv2.Laplacian(gray, cv2.CV_32F).var())
        metrics.update(dark_fraction=dark, bright_fraction=bright, laplacian_variance_96=detail)
        # Avoid repeating a low-detail warning for a tiny or poorly exposed box.
        if dark >= .75:
            issues.append('人脸区域偏暗，建议选用光线充足的原片')
        elif bright >= .75:
            issues.append('人脸区域过亮，建议选用曝光均匀的原片')
        elif min(right - left, bottom - top) >= 64 and short_side >= 64 and detail < 20:
            issues.append('人脸细节偏少，建议换用更清晰的原片')
    return dict(issues=issues, metrics=metrics, summary=issues[0] if issues else '')
