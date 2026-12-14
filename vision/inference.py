"""Experimental attachment review. The caller serializes OpenCV inference."""
from functools import lru_cache
from statistics import median
import math
import time

import cv2
import numpy as np

from .features import HERE, backbone, features


@lru_cache(maxsize=1)
def model():
    with np.load(HERE / 'flame.npz', allow_pickle=False) as weights:
        return backbone(), dict(weights)


def predict(frame):
    net, weights = model()
    vector = features(net, frame)
    if float(vector @ weights['detection'] + weights['bias']) < 0:
        return None
    return min(1., math.exp(float(vector @ weights['extent'] + weights['offset'])))


def summarize(samples):
    positives = [v for v in samples if v is not None]
    # Avoid treating a single bright frame in a clip as a sustained signal.
    flagged = len(positives) >= max(1, math.ceil(len(samples) / 2))
    result = {'flagged': flagged, 'samples': len(samples), 'size': None, 'trend': None,
              'frame_outlook': None}
    if not flagged:
        return result
    area = median(positives)
    result['size'] = ('Small', 'Medium', 'Large')[np.digitize(area, [0.01, 0.1])]
    if len(samples) >= 5 and None not in samples[:2] + samples[-2:]:
        ratio = median(samples[-2:]) / max(median(samples[:2]), 1e-8)
        result['trend'] = 'Larger' if ratio >= 2 else 'Smaller' if ratio <= 0.5 else 'No clear change'
        # Only extrapolate a consistent change in image coverage for one sampling interval.
        # Camera motion alone can cause this. Never use it as a spread or staffing estimate.
        if None not in samples:
            changes = np.diff(samples)
            if ratio >= 2 and np.all(changes > 0):
                result['frame_outlook'] = 'May appear larger'
            elif ratio <= 0.5 and np.all(changes < 0):
                result['frame_outlook'] = 'May appear smaller'
    return result


def analyze(path, kind):
    if kind == 'image':
        frame = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        return summarize([predict(frame)])
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        # Unknown-length browser recordings cannot always be sought reliably.
        known = 5 <= count <= 1_000_000
        frames = np.linspace(0, count - 1, 5, dtype=int) if known else range(0, 41, 10)
        samples = []
        start = time.monotonic()
        for index in frames:
            if time.monotonic() - start > 4:
                break
            if index and known and not capture.set(cv2.CAP_PROP_POS_FRAMES, int(index)):
                break
            if index and not known and not all(capture.grab() for _ in range(9)):
                break
            ok, frame = capture.read()
            if not ok or frame is None or frame.shape[0] * frame.shape[1] > 4096 * 2160:
                break
            samples.append(predict(frame))
        if not samples:
            return None
        result = summarize(samples)
        result['partial'] = not known or len(samples) < 5
        return result
    finally:
        capture.release()
