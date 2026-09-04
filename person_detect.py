"""person_detect.py — commercially-licensable person detection.

FIRST-PARTY MODULE. Written from scratch for the commercial beta; not derived
from upstream OpenShorts code.

WHY THIS EXISTS
---------------
The upstream pipeline used Ultralytics YOLOv8 as the fallback when MediaPipe
face detection found nothing. Ultralytics ships under **AGPL-3.0**, which is
incompatible with distributing a closed commercial service, and the pretrained
`yolov8n.pt` weights carry the same terms. Both are removed from this build.

This module provides the same capability with MediaPipe Pose (Apache-2.0), so
the framing engine keeps a person-detection fallback without the copyleft
obligation.

CONTRACT
--------
`detect_person(frame)` is a drop-in for the removed `detect_person_yolo`:
returns ``[x, y, w, h]`` in ORIGINAL frame coordinates bounding the subject's
head-and-shoulders region (what the framing code wants when it cannot see a
face), or ``None``.

LICENSING NOTE
--------------
MediaPipe's Python package is Apache-2.0. Its bundled solution *models* are
distributed by Google under their own terms and must be confirmed separately
before commercial launch — see THIRD_PARTY_NOTICES.md.
"""

import os
import threading

import cv2
import mediapipe as mp

# Pose landmark indices that make up head + shoulders. 0-10 are the face
# (nose, eyes, ears, mouth corners); 11/12 are the shoulders. Together they
# approximate the "upper body" crop the framing engine used to take as the top
# 40% of a YOLO person box — but anchored on real anatomy instead of a ratio.
_UPPER_BODY_LANDMARKS = tuple(range(0, 13))

# Landmark confidence below which a point is ignored.
_MIN_LANDMARK_VISIBILITY = float(os.environ.get("POSE_MIN_VISIBILITY", "0.4"))

# Inference is not thread-safe; the pipeline calls this from worker threads.
_POSE_LOCK = threading.Lock()
_pose = None


def _get_pose():
    """Lazy singleton. Constructing MediaPipe Pose is expensive and the framing
    engine only needs it when face detection has already failed."""
    global _pose
    if _pose is None:
        _pose = mp.solutions.pose.Pose(
            static_image_mode=True,          # frames are sampled, not a stream
            model_complexity=0,              # fastest variant; we only need a bbox
            enable_segmentation=False,
            min_detection_confidence=float(
                os.environ.get("POSE_MIN_CONFIDENCE", "0.5")),
        )
    return _pose


def detect_person(frame, detection_frame_fn=None):
    """Head-and-shoulders box for the most visible person, or None.

    ``detection_frame_fn`` lets the caller reuse its own downscaling helper so
    inference cost matches the rest of the pipeline; it must return
    ``(small_frame, scale)`` where multiplying by ``scale`` maps back to the
    original frame. Without it we run on the frame as given.
    """
    if frame is None or getattr(frame, "size", 0) == 0:
        return None

    if detection_frame_fn is not None:
        small, scale = detection_frame_fn(frame)
    else:
        small, scale = frame, 1.0

    try:
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
    except cv2.error:
        return None

    with _POSE_LOCK:
        result = _get_pose().process(rgb)

    landmarks = getattr(result, "pose_landmarks", None)
    if not landmarks:
        return None

    sh, sw = small.shape[:2]
    xs, ys = [], []
    for idx in _UPPER_BODY_LANDMARKS:
        try:
            lm = landmarks.landmark[idx]
        except (IndexError, AttributeError):
            continue
        if getattr(lm, "visibility", 1.0) < _MIN_LANDMARK_VISIBILITY:
            continue
        # MediaPipe returns normalised coords that can fall slightly outside
        # the frame when a limb is cut off; clamp before scaling up.
        xs.append(min(max(lm.x, 0.0), 1.0) * sw)
        ys.append(min(max(lm.y, 0.0), 1.0) * sh)

    if len(xs) < 2:
        return None

    x1, x2 = min(xs), max(xs)
    y1, y2 = min(ys), max(ys)

    # Landmarks sit ON the face/shoulders, so the raw hull is tighter than a
    # detector box. Pad outward for headroom, and keep a floor on the size so a
    # profile view (few visible points) still yields a usable crop target.
    pad_x = max((x2 - x1) * 0.35, sw * 0.04)
    pad_y_top = max((y2 - y1) * 0.55, sh * 0.05)
    pad_y_bottom = max((y2 - y1) * 0.15, sh * 0.02)

    x1 = max(0.0, x1 - pad_x)
    x2 = min(float(sw), x2 + pad_x)
    y1 = max(0.0, y1 - pad_y_top)
    y2 = min(float(sh), y2 + pad_y_bottom)

    w = x2 - x1
    h = y2 - y1
    if w <= 1 or h <= 1:
        return None

    return [int(x1 * scale), int(y1 * scale), int(w * scale), int(h * scale)]


def close():
    """Release the MediaPipe graph (worker shutdown)."""
    global _pose
    with _POSE_LOCK:
        if _pose is not None:
            try:
                _pose.close()
            finally:
                _pose = None
