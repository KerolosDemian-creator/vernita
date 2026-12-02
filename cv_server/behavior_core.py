"""Reusable enhanced behavioural-CV core.

This is the frame-in / state-out version of ``behavioral_analysis.py``.
The desktop HUD script and the WebSocket prototype server both use this
module, so the rules and thresholds stay in one place.

It keeps the upgraded perception stack described in CV_Implementation_Review.md:
  * MediaPipe FaceLandmarker (Tasks API): 478 landmarks + 52 blendshapes
    + 4x4 facial transformation matrix (real head yaw/pitch/roll)
    * blendshape eye-direction gaze, calibrated
    * legacy Pose (complexity 0) for presence / posture / lean
    * optional HSEmotion emotion model on a background thread

``interview_mode=True`` disables the hand behaviours (face touch, neck rubbing,
knuckle cracking): the interview framing is head + neck + shoulders only, so
wrists are out of frame and those rules would produce false positives.

Run the prototype with ``cv_server.py``; see PROTOTYPE_README.md.
"""
#trying to make changes
from __future__ import annotations

import os
import sys
import threading
import time
import urllib.request
from collections import deque

import cv2
import numpy as np
import mediapipe as mp

# ---------------------------------------------------------------------------
# Optional torch / HSEmotion (CV still runs without it: emotion shows "N/A")
# ---------------------------------------------------------------------------
try:
    import torch
except Exception:                                    # pragma: no cover
    torch = None

try:
    from hsemotion.facial_emotions import HSEmotionRecognizer
except Exception:                                    # pragma: no cover
    HSEmotionRecognizer = None


# ---------------------------------------------------------------------------
# Tunable thresholds (kept identical to behavioral_analysis.py where relevant)
# ---------------------------------------------------------------------------
FACE_MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
                  "face_landmarker/float16/1/face_landmarker.task")
FACE_MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "face_landmarker.task")

POSE_MODEL_COMPLEXITY = 0
EMOTION_EVERY_N = 4

# --- Analysis resolution / mirroring
ANALYSIS_MAX_SIDE = 640          # frames are downscaled so the long side is <= this
MIRROR_VIEW = True               # front camera -> mirror like behavioral_analysis.py

# --- Presence: "Full" only when head AND both shoulders are really in the picture
PRESENCE_VIS_MIN = 0.6
PRESENCE_EDGE_MARGIN = 0.03
PRESENCE_MIN_SHOULDER_RATIO = 1.5
PRESENCE_MIN_NECK_RATIO = 0.20
PRESENCE_GRACE = 0.7

# --- Calibration: record the relaxed "looking at the screen" pose
CALIB_DELAY = 2.0
CALIB_DURATION = 3.0

# --- Gaze (iris fallback; blendshape values are calibrated)
GAZE_H_LEFT = 0.30
GAZE_H_RIGHT = 0.70
GAZE_V_UP = 0.15
GAZE_V_DOWN = 0.85
GAZE_HOLD = 0.5
GAZE_BS_H_MAX = 0.40
GAZE_BS_UP_MAX = 0.40
GAZE_BS_DOWN_MAX = 0.50

# --- Head pose (relative to the calibrated pose)
HEAD_YAW_MAX = 25.0
HEAD_ROLL_MAX = 15.0
HEAD_PITCH_UP_MAX = 15.0
HEAD_PITCH_DOWN_MAX = 20.0
HEAD_HOLD = 0.5

# --- Body lean
LEAN_ANGLE_MAX = 10.0
LEAN_OFFSET_MAX = 0.30
LEAN_HOLD = 0.5

# --- Posture (relative to calibrated shoulder width / nose-to-shoulder height)
POSTURE_LEAN_BACK_RATIO = 0.75    # shoulder width below this x baseline -> leaning back
POSTURE_SLOUCH_RATIO = 0.75       # nose-to-shoulder height below this x baseline -> slouch

# --- Mouth
MOUTH_YAWN_MAR = 0.55
MOUTH_HOLD = 0.6

# --- Hand behaviours (only used when interview_mode=False)
HAND_VIS_MIN = 0.4
FACE_CACHE_SECONDS = 1.0
FACE_TOUCH_HOLD = 1.0
FACE_TOUCH_MARGIN = 0.05
HAND_MAX_FACE_RATIO = 1.1
NECK_HALF_WIDTH = 0.6
NECK_HOLD = 1.2
NECK_WINDOW = 1.5
NECK_MIN_EXTENT = 0.12
NECK_MIN_PATH_RATIO = 2.0
KNUCKLE_CENTER_MAX = 0.35
KNUCKLE_WRIST_MAX = 0.60
KNUCKLE_HOLD = 1.2
KNUCKLE_SWING = 0.10
KNUCKLE_EVENTS_NEEDED = 2
KNUCKLE_WINDOW = 4.0

# --- Emotion freshness
EMOTION_MAX_AGE = 1.5

# --- Blink / EAR
EAR_BLINK = 0.20

mp_pose = mp.solutions.pose


# ---------------------------------------------------------------------------
# Small maths helpers
# ---------------------------------------------------------------------------
def euclidean_dist(p1, p2):
    return np.linalg.norm(np.array(p1) - np.array(p2))


def get_ear(landmarks, eye_idx):
    pts = [landmarks[i] for i in eye_idx]
    v1 = euclidean_dist(pts[1], pts[5])
    v2 = euclidean_dist(pts[2], pts[4])
    h = euclidean_dist(pts[0], pts[3])
    return (v1 + v2) / (2.0 * (h + 1e-6))


def get_mar(landmarks, mouth_idx):
    pts = [landmarks[i] for i in mouth_idx]
    v = euclidean_dist(pts[0], pts[1])
    h = euclidean_dist(pts[2], pts[3])
    return v / (h + 1e-6)


def get_horizontal_ratio(pts, iris_idx, corner_a_idx, corner_b_idx):
    iris_x = pts[iris_idx][0]
    xa = pts[corner_a_idx][0]
    xb = pts[corner_b_idx][0]
    lo, hi = min(xa, xb), max(xa, xb)
    return (iris_x - lo) / (hi - lo + 1e-6)


def get_vertical_ratio(pts, iris_idx, top_idx, bottom_idx):
    iris_y = pts[iris_idx][1]
    top_y = pts[top_idx][1]
    bot_y = pts[bottom_idx][1]
    return (iris_y - top_y) / (abs(bot_y - top_y) + 1e-6)


def ema(prev, new, alpha=0.3):
    return new if prev is None else alpha * new + (1.0 - alpha) * prev


class StableLabel:
    """Only reports a label after it has been continuously present for `hold` seconds."""

    def __init__(self, hold):
        self.hold = hold
        self.raw = None
        self.since = 0.0

    def update(self, raw, now):
        if raw != self.raw:
            self.raw = raw
            self.since = now
        if raw is not None and (now - self.since) >= self.hold:
            return raw
        return None


class Calibrator:
    """Records the user's relaxed pose (median of samples)."""

    def __init__(self, delay=CALIB_DELAY, duration=CALIB_DURATION):
        self.delay = delay
        self.duration = duration
        self.start_t = None
        self.samples = {}
        self.base = {}

    def start(self, now):
        self.start_t = now
        self.samples = {}

    def phase(self, now):
        if self.start_t is None:
            return None
        t = now - self.start_t
        if t < self.delay:
            return "wait"
        if t < self.delay + self.duration:
            return "sample"
        for key, vals in self.samples.items():
            if len(vals) >= 10:
                self.base[key] = float(np.median(vals))
        self.start_t = None
        return None

    def add(self, **vals):
        for key, v in vals.items():
            if v is not None:
                self.samples.setdefault(key, []).append(float(v))

    def get(self, key, default=None):
        return self.base.get(key, default)


class SignGuard:
    """Auto-flips a new angle source if it moves opposite to the trusted one."""

    def __init__(self, name, alpha=0.02, min_std=2.0, min_corr=0.5, min_samples=60):
        self.name, self.alpha, self.min_std, self.min_corr, self.min_samples = (
            name, alpha, min_std, min_corr, min_samples)
        self.sign = 1.0
        self.n = 0
        self.ma = self.mb = self.va = self.vb = self.cov = 0.0

    def update(self, new_val, ref_val):
        self.n += 1
        a = self.alpha if self.n > 1 else 1.0
        da, db = new_val - self.ma, ref_val - self.mb
        self.ma += a * da
        self.mb += a * db
        self.va = (1 - a) * (self.va + a * da * da)
        self.vb = (1 - a) * (self.vb + a * db * db)
        self.cov = (1 - a) * (self.cov + a * da * db)
        if self.n >= self.min_samples and self.va > 0 and self.vb > 0:
            sa, sb = self.va ** 0.5, self.vb ** 0.5
            corr = self.cov / (sa * sb)
            if sa > self.min_std and sb > self.min_std and abs(corr) > self.min_corr:
                new_sign = 1.0 if corr > 0 else -1.0
                if new_sign != self.sign:
                    self.sign = new_sign
                    print(f"[FaceLandmarker] {self.name}: direction auto-corrected "
                          f"(sign {new_sign:+.0f})", flush=True)

    def apply(self, v):
        return v * self.sign


# ---------------------------------------------------------------------------
# FaceLandmarker wrapper (Tasks API) with legacy FaceMesh fallback
# ---------------------------------------------------------------------------
def matrix_to_head_angles(m):
    try:
        m = np.asarray(m, dtype=float).reshape(4, 4)
    except (TypeError, ValueError):
        return None
    if not np.all(np.isfinite(m)):
        return None
    if np.abs(m[3, :3]).sum() > np.abs(m[:3, 3]).sum() + 1e-9:
        m = m.T
    rot = m[:3, :3]
    norms = np.linalg.norm(rot, axis=0)
    if np.any(norms < 1e-6):
        return None
    rot = rot / norms
    fwd, up = rot[:, 2], rot[:, 1]
    yaw = np.degrees(np.arctan2(fwd[0], abs(fwd[2])))
    pitch = -np.degrees(np.arctan2(fwd[1], np.hypot(fwd[0], fwd[2])))
    roll = np.degrees(np.arctan2(up[0], abs(up[1])))
    return float(yaw), float(pitch), float(roll)


def blendshape_gaze(bs):
    try:
        right_look = (bs['eyeLookOutLeft'] + bs['eyeLookInRight']) / 2.0
        left_look = (bs['eyeLookInLeft'] + bs['eyeLookOutRight']) / 2.0
        up = (bs['eyeLookUpLeft'] + bs['eyeLookUpRight']) / 2.0
        down = (bs['eyeLookDownLeft'] + bs['eyeLookDownRight']) / 2.0
    except (KeyError, TypeError):
        return None
    return right_look - left_look, up - down


def ensure_face_model(path=FACE_MODEL_PATH):
    if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
        return path
    print(f"Downloading FaceLandmarker model (~4 MB) to {path} ...", flush=True)
    tmp = path + ".part"
    try:
        urllib.request.urlretrieve(FACE_MODEL_URL, tmp)
        os.replace(tmp, path)
        return path
    except Exception as exc:
        print(f"Could not download FaceLandmarker model ({exc}).", flush=True)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


class FaceTracker:
    def __init__(self):
        self.mode = "legacy"
        self._last_ts = 0
        path = ensure_face_model()
        if path:
            try:
                from mediapipe.tasks import python as mp_tasks
                from mediapipe.tasks.python import vision
                with open(path, "rb") as fh:
                    data = fh.read()
                options = vision.FaceLandmarkerOptions(
                    base_options=mp_tasks.BaseOptions(model_asset_buffer=data),
                    running_mode=vision.RunningMode.VIDEO,
                    num_faces=1,
                    min_face_detection_confidence=0.5,
                    min_face_presence_confidence=0.5,
                    min_tracking_confidence=0.5,
                    output_face_blendshapes=True,
                    output_facial_transformation_matrixes=True)
                self._landmarker = vision.FaceLandmarker.create_from_options(options)
                self.mode = "landmarker"
            except Exception as exc:
                print(f"FaceLandmarker could not start ({exc}); using Face Mesh.", flush=True)
        if self.mode == "legacy":
            self._mesh = mp.solutions.face_mesh.FaceMesh(
                max_num_faces=1, refine_landmarks=True,
                min_detection_confidence=0.5, min_tracking_confidence=0.5)
        print(f"Face engine: {self.mode}", flush=True)

    def process(self, rgb):
        if self.mode == "landmarker":
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            self._last_ts = max(self._last_ts + 1, int(time.perf_counter() * 1000))
            res = self._landmarker.detect_for_video(image, self._last_ts)
            if not res.face_landmarks:
                return None, None, None
            matrix = (np.array(res.facial_transformation_matrixes[0])
                      if res.facial_transformation_matrixes else None)
            blend = ({c.category_name: c.score for c in res.face_blendshapes[0]}
                     if res.face_blendshapes else None)
            return res.face_landmarks[0], matrix, blend
        rgb.flags.writeable = False
        try:
            res = self._mesh.process(rgb)
        finally:
            rgb.flags.writeable = True
        lms = res.multi_face_landmarks[0].landmark if res.multi_face_landmarks else None
        return lms, None, None

    def close(self):
        try:
            (self._landmarker if self.mode == "landmarker" else self._mesh).close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Emotion worker (never blocks the video loop)
# ---------------------------------------------------------------------------
class EmotionWorker(threading.Thread):
    def __init__(self, model, device):
        super().__init__(daemon=True)
        self.model = model
        self.device = device
        self.label = None
        self.scores = None
        self.last_time = 0.0
        self.last_ms = 0.0
        self._crop = None
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._running = True

    def submit(self, crop):
        with self._lock:
            self._crop = crop
        self._event.set()

    def snapshot(self):
        age = time.monotonic() - self.last_time if self.label else None
        if age is not None and age <= EMOTION_MAX_AGE:
            return self.label, round(age * 1000.0, 1)
        return None, None

    def stop(self):
        self._running = False
        self._event.set()

    def run(self):
        while self._running:
            self._event.wait(timeout=0.5)
            with self._lock:
                crop, self._crop = self._crop, None
                self._event.clear()
            if crop is None or not self._running:
                continue
            try:
                t0 = time.perf_counter()
                with torch.inference_mode():
                    label, scores = self.model.predict_emotions(crop, logits=False)
                self.label = str(label).upper()
                self.scores = scores
                self.last_time = time.monotonic()
                self.last_ms = (time.perf_counter() - t0) * 1000.0
            except Exception as exc:                     # bad crop must not kill the thread
                print(f"Emotion inference error: {exc}", flush=True)


# ---------------------------------------------------------------------------
# Hand-behaviour helpers (used only when interview_mode=False)
# ---------------------------------------------------------------------------
def get_hand(pose, ids, w, h):
    wrist_i, pinky_i, index_i, thumb_i = ids
    wr = pose[wrist_i]
    if wr.visibility <= HAND_VIS_MIN:
        return None
    wrist = np.array([wr.x * w, wr.y * h])
    tips = [np.array([pose[i].x * w, pose[i].y * h])
            for i in (index_i, pinky_i, thumb_i) if pose[i].visibility > HAND_VIS_MIN]
    if tips:
        center = np.mean(tips + [wrist], axis=0)
        size = float(np.linalg.norm(np.mean(tips, axis=0) - wrist))
        contacts = tips + [center]
    else:
        center, size, contacts = wrist.copy(), 0.0, [wrist]
    return {'wrist': wrist, 'center': center, 'size': size, 'contacts': contacts}


def touching_face(hand, poly, face_w):
    if hand['size'] > HAND_MAX_FACE_RATIO * face_w:
        return None
    contour = poly.reshape(-1, 1, 2).astype(np.float32)
    for p in hand['contacts']:
        if cv2.pointPolygonTest(contour, (float(p[0]), float(p[1])), True) >= -FACE_TOUCH_MARGIN * face_w:
            return p
    return None


def face_region(point, anchors):
    return min(anchors, key=lambda a: float(np.linalg.norm(point - a[1])))[0]


def in_neck_zone(hand, face_geo, shoulder_mid_y):
    chin_x, chin_y = face_geo['chin']
    face_w, face_h = face_geo['w'], face_geo['h']
    x0, x1 = chin_x - NECK_HALF_WIDTH * face_w, chin_x + NECK_HALF_WIDTH * face_w
    y0, y1 = chin_y + 0.08 * face_h, shoulder_mid_y
    if y1 - y0 < 0.15 * face_h:
        return False
    return any(x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for p in hand['contacts'])


def is_back_and_forth(hist, face_w):
    if len(hist) < 8:
        return False
    xy = np.array([[x, y] for _, x, y in hist])
    extent = float(np.hypot(*(xy.max(axis=0) - xy.min(axis=0)))) / face_w
    path = float(np.sum(np.linalg.norm(np.diff(xy, axis=0), axis=1))) / face_w
    return extent >= NECK_MIN_EXTENT and path >= NECK_MIN_PATH_RATIO * extent


class KnuckleDetector:
    def __init__(self):
        self.recent = deque()
        self.events = deque()
        self.smooth_d = None
        self.last_event = 0.0

    def update(self, together, wrist_d, now):
        while self.events and now - self.events[0] > KNUCKLE_WINDOW:
            self.events.popleft()
        if not together:
            self.recent.clear()
            self.smooth_d = None
            return None
        self.smooth_d = ema(self.smooth_d, wrist_d, 0.5)
        self.recent.append((now, self.smooth_d))
        while self.recent and now - self.recent[0][0] > 0.3:
            self.recent.popleft()
        vals = [v for _, v in self.recent]
        if max(vals) - min(vals) > KNUCKLE_SWING and now - self.last_event > 0.5:
            self.events.append(now)
            self.last_event = now
        return 'Knuckle Cracking' if len(self.events) >= KNUCKLE_EVENTS_NEEDED else 'Hands Clasped'


# ---------------------------------------------------------------------------
# Landmark indices
# ---------------------------------------------------------------------------
LEFT_EYE_IDX = [362, 385, 387, 263, 373, 380]
RIGHT_EYE_IDX = [33, 160, 158, 133, 153, 144]
MOUTH_IDX = [13, 14, 78, 308]
L_IRIS, L_CORNERS, L_LID = 473, (362, 263), (386, 374)
R_IRIS, R_CORNERS, R_LID = 468, (133, 33), (159, 145)
CHEEK_L, CHEEK_R = 234, 454
EYE_OUTER_L, EYE_OUTER_R = 33, 263
FOREHEAD, CHIN = 10, 152
FACE_OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377,
             152, 148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]
FACE_ANCHORS = [('forehead', 10), ('eyes', 168), ('nose', 4), ('mouth', 13), ('chin', 152),
                ('cheek', 234), ('cheek', 454)]


# ---------------------------------------------------------------------------
# BehaviourEngine
# ---------------------------------------------------------------------------
class BehaviorEngine:
    """Frame in -> BehaviourState dict out. One instance per process is enough."""

    def __init__(self, interview_mode=True, use_emotion=True, show_face_engine=True):
        self.interview_mode = interview_mode
        self.device = 'cuda' if (torch is not None and torch.cuda.is_available()) else 'cpu'
        self.face_tracker = FaceTracker()
        self.pose_model = mp_pose.Pose(
            model_complexity=POSE_MODEL_COMPLEXITY,
            smooth_landmarks=True,
            min_detection_confidence=0.5,
            min_tracking_confidence=0.5)

        self.emotion_worker = None
        if use_emotion and HSEmotionRecognizer is not None:
            try:
                model = HSEmotionRecognizer(model_name='enet_b0_8_best_afew', device=self.device)
                self.emotion_worker = EmotionWorker(model, self.device)
                self.emotion_worker.start()
                print(f"Emotion model: HSEmotion (enet_b0_8_best_afew) on {self.device}", flush=True)
            except Exception as exc:
                print(f"Emotion model unavailable ({exc}); emotion will show N/A.", flush=True)
        elif use_emotion:
            print("Emotion model unavailable (torch/hsemotion not installed); "
                  "emotion will show N/A.", flush=True)

        # Smoothing / debouncing
        self.smooth_gaze_h = self.smooth_gaze_v = None
        self.smooth_bs_h = self.smooth_bs_v = None
        self.smooth_yaw = self.smooth_roll = self.smooth_pitch = None
        self.yaw_guard = SignGuard("yaw")
        self.pitch_guard = SignGuard("pitch")
        self.roll_guard = SignGuard("roll")
        self.gaze_h_guard = SignGuard("gaze left/right", min_std=0.03)
        self.gaze_v_guard = SignGuard("gaze up/down", min_std=0.03)

        self.stable_gaze_h = StableLabel(GAZE_HOLD)
        self.stable_gaze_v = StableLabel(GAZE_HOLD)
        self.stable_yaw = StableLabel(HEAD_HOLD)
        self.stable_roll = StableLabel(HEAD_HOLD)
        self.stable_pitch = StableLabel(HEAD_HOLD)
        self.stable_lean = StableLabel(LEAN_HOLD)
        self.stable_mouth = StableLabel(MOUTH_HOLD)
        self.stable_touch = StableLabel(FACE_TOUCH_HOLD)
        self.stable_neck = StableLabel(NECK_HOLD)
        self.stable_knuckle = StableLabel(KNUCKLE_HOLD)

        self.last_face_geo = None
        self.smooth_hand = {'L': None, 'R': None}
        self.neck_hist = {'L': deque(), 'R': deque()}
        self.knuckle = KnuckleDetector()

        self.calibrator = Calibrator()
        self.calibrator.start(time.monotonic())
        self.frame_count = 0
        self.fps = None
        self.prev_t = None
        self.last_full_presence_time = 0.0
        self.last_state = None

    # ------------------------------------------------------------------
    def recalibrate(self):
        self.calibrator.start(time.monotonic())

    def close(self):
        try:
            self.face_tracker.close()
        except Exception:
            pass
        try:
            self.pose_model.close()
        except Exception:
            pass
        if self.emotion_worker is not None:
            self.emotion_worker.stop()

    # ------------------------------------------------------------------
    def process(self, frame_bgr, now=None, turn="LISTENING", question=None):
        if now is None:
            now = time.monotonic()
        if self.prev_t is None:
            dt = 0.0
        else:
            dt = now - self.prev_t
        self.prev_t = now
        if dt > 0:
            self.fps = ema(self.fps, 1.0 / dt, 0.1)

        if MIRROR_VIEW:
            frame_bgr = cv2.flip(frame_bgr, 1)

        h, w = frame_bgr.shape[:2]
        longest = max(h, w)
        if longest > ANALYSIS_MAX_SIDE:
            scale = ANALYSIS_MAX_SIDE / float(longest)
            frame_bgr = cv2.resize(frame_bgr, (int(w * scale), int(h * scale)),
                                   interpolation=cv2.INTER_AREA)
            h, w = frame_bgr.shape[:2]

        self.frame_count += 1
        rgb = np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))

        face_lms, face_matrix, face_blend = self.face_tracker.process(rgb)
        rgb.flags.writeable = False
        pose_results = self.pose_model.process(rgb)
        rgb.flags.writeable = True

        calib_phase = self.calibrator.phase(now)
        calibrating = calib_phase is not None

        presence_status = "ALERT: No Face Detected"
        posture_status = "Normal"
        raw_gaze_h = raw_gaze_v = None
        raw_yaw = raw_roll = raw_pitch = raw_lean = raw_mouth = None
        yaw_rel = roll_rel = pitch_rel = None
        gaze_num = None
        raw_touch = raw_neck = raw_knuckle = None
        touch_region = None
        presence_full = False
        pose_lms = None

        # ---------------- Presence & posture ----------------
        face_ok = face_lms is not None
        if face_ok:
            presence_status = "ALERT: Head Only - No Upper Body"
            if pose_results.pose_landmarks is not None:
                pose_lms = pose_results.pose_landmarks.landmark
                PL = mp_pose.PoseLandmark
                p_nose, p_ls, p_rs = pose_lms[PL.NOSE], pose_lms[PL.LEFT_SHOULDER], pose_lms[PL.RIGHT_SHOULDER]
                vis_ok = all(p.visibility > PRESENCE_VIS_MIN for p in (p_nose, p_ls, p_rs))
                shoulders_in_frame = all(
                    0.0 <= p.x <= 1.0 and 0.0 <= p.y <= (1.0 - PRESENCE_EDGE_MARGIN)
                    for p in (p_ls, p_rs))
                face_w = abs(face_lms[CHEEK_R].x - face_lms[CHEEK_L].x) * w
                face_h = abs(face_lms[CHIN].y - face_lms[FOREHEAD].y) * h
                shoulder_w = abs(p_ls.x - p_rs.x) * w
                shoulder_y = (p_ls.y + p_rs.y) / 2.0 * h
                chin_y = face_lms[CHIN].y * h
                proportions_ok = (
                    shoulder_w >= PRESENCE_MIN_SHOULDER_RATIO * face_w and
                    (shoulder_y - chin_y) >= PRESENCE_MIN_NECK_RATIO * face_h)
                presence_full = vis_ok and shoulders_in_frame and proportions_ok

        if presence_full:
            self.last_full_presence_time = now
            presence_status = "Full (Head + Upper Body)"
        elif face_ok and (now - self.last_full_presence_time) < PRESENCE_GRACE:
            presence_status = "Full (Head + Upper Body)"

        if presence_full:
            PL = mp_pose.PoseLandmark
            left_shoulder = np.array([pose_lms[PL.LEFT_SHOULDER].x * w, pose_lms[PL.LEFT_SHOULDER].y * h])
            right_shoulder = np.array([pose_lms[PL.RIGHT_SHOULDER].x * w, pose_lms[PL.RIGHT_SHOULDER].y * h])
            nose = np.array([pose_lms[PL.NOSE].x * w, pose_lms[PL.NOSE].y * h])
            shoulder_dist = float(np.linalg.norm(left_shoulder - right_shoulder))
            mid_shoulder = (left_shoulder + right_shoulder) / 2.0
            nose_to_shoulder = float(mid_shoulder[1] - nose[1])

            # posture vs. the calibrated baseline (fallback to absolute old rules)
            base_sw = self.calibrator.get('shoulder_w')
            base_ns = self.calibrator.get('nose_shoulder')
            if base_sw and shoulder_dist < POSTURE_LEAN_BACK_RATIO * base_sw:
                posture_status = "Leaning Far Back"
            elif base_ns and nose_to_shoulder < POSTURE_SLOUCH_RATIO * base_ns:
                posture_status = "Turtle Posture (Slouch)"
            elif not base_sw and shoulder_dist < (w * 0.18):
                posture_status = "Leaning Far Back"
            elif not base_ns and nose_to_shoulder < (shoulder_dist * 0.45):
                posture_status = "Turtle Posture (Slouch)"

            # crossed arms needs wrists/elbows; skip in interview framing
            if not self.interview_mode:
                left_wrist = np.array([pose_lms[PL.LEFT_WRIST].x * w, pose_lms[PL.LEFT_WRIST].y * h])
                right_wrist = np.array([pose_lms[PL.RIGHT_WRIST].x * w, pose_lms[PL.RIGHT_WRIST].y * h])
                left_elbow = np.array([pose_lms[PL.LEFT_ELBOW].x * w, pose_lms[PL.LEFT_ELBOW].y * h])
                right_elbow = np.array([pose_lms[PL.RIGHT_ELBOW].x * w, pose_lms[PL.RIGHT_ELBOW].y * h])
                if (np.linalg.norm(left_wrist - right_elbow) < shoulder_dist * 0.45 and
                        np.linalg.norm(right_wrist - left_elbow) < shoulder_dist * 0.45):
                    posture_status = "Crossed Arms"

            sh_a, sh_b = sorted([left_shoulder, right_shoulder], key=lambda p: p[0])
            shoulder_angle = float(np.degrees(np.arctan2(sh_b[1] - sh_a[1], sh_b[0] - sh_a[0])))
            nose_offset = float((nose[0] - mid_shoulder[0]) / (shoulder_dist + 1e-6))
            if shoulder_angle > LEAN_ANGLE_MAX or nose_offset > LEAN_OFFSET_MAX:
                raw_lean = "Right"
            elif shoulder_angle < -LEAN_ANGLE_MAX or nose_offset < -LEAN_OFFSET_MAX:
                raw_lean = "Left"

            if calib_phase == "sample":
                self.calibrator.add(shoulder_w=shoulder_dist, nose_shoulder=nose_to_shoulder)

        # ---------------- Hands (optional) ----------------
        face_geo = None
        if face_lms is not None:
            face_geo = {
                'poly': np.array([[face_lms[i].x * w, face_lms[i].y * h] for i in FACE_OVAL], dtype=np.float32),
                'w': abs(face_lms[CHEEK_R].x - face_lms[CHEEK_L].x) * w + 1e-6,
                'h': abs(face_lms[CHIN].y - face_lms[FOREHEAD].y) * h + 1e-6,
                'chin': (face_lms[CHIN].x * w, face_lms[CHIN].y * h),
                'anchors': [(name, np.array([face_lms[i].x * w, face_lms[i].y * h]))
                            for name, i in FACE_ANCHORS],
                'time': now,
            }
            self.last_face_geo = face_geo
        elif self.last_face_geo is not None and (now - self.last_face_geo['time']) < FACE_CACHE_SECONDS:
            face_geo = self.last_face_geo

        if not self.interview_mode and face_geo is not None and pose_lms is not None:
            PL = mp_pose.PoseLandmark
            p_ls, p_rs = pose_lms[PL.LEFT_SHOULDER], pose_lms[PL.RIGHT_SHOULDER]
            if p_ls.visibility > 0.5 and p_rs.visibility > 0.5:
                sh_w = abs(p_ls.x - p_rs.x) * w + 1e-6
                shoulder_mid_y = (p_ls.y + p_rs.y) / 2.0 * h
                hands = {
                    'L': get_hand(pose_lms, (PL.LEFT_WRIST, PL.LEFT_PINKY, PL.LEFT_INDEX, PL.LEFT_THUMB), w, h),
                    'R': get_hand(pose_lms, (PL.RIGHT_WRIST, PL.RIGHT_PINKY, PL.RIGHT_INDEX, PL.RIGHT_THUMB), w, h),
                }
                hl, hr = hands['L'], hands['R']
                together, wrist_d = False, 0.0
                if hl is not None and hr is not None:
                    wrist_d = float(np.linalg.norm(hl['wrist'] - hr['wrist'])) / sh_w
                    center_d = float(np.linalg.norm(hl['center'] - hr['center'])) / sh_w
                    below_chin = min(hl['center'][1], hr['center'][1]) > face_geo['chin'][1] + 0.2 * face_geo['h']
                    together = center_d < KNUCKLE_CENTER_MAX and wrist_d < KNUCKLE_WRIST_MAX and below_chin
                raw_knuckle = self.knuckle.update(together, wrist_d, now)
                for side, hand in hands.items():
                    if hand is None:
                        self.neck_hist[side].clear()
                        self.smooth_hand[side] = None
                        continue
                    self.smooth_hand[side] = (hand['center'] if self.smooth_hand[side] is None
                                              else 0.4 * hand['center'] + 0.6 * self.smooth_hand[side])
                    contact = touching_face(hand, face_geo['poly'], face_geo['w'])
                    if contact is not None:
                        raw_touch = "Touching Face"
                        touch_region = face_region(contact, face_geo['anchors'])
                        self.neck_hist[side].clear()
                    elif not together and in_neck_zone(hand, face_geo, shoulder_mid_y):
                        hist = self.neck_hist[side]
                        hist.append((now, float(self.smooth_hand[side][0]), float(self.smooth_hand[side][1])))
                        while hist and now - hist[0][0] > NECK_WINDOW:
                            hist.popleft()
                        if is_back_and_forth(hist, face_geo['w']):
                            raw_neck = "Neck Rubbing"
                        elif raw_neck is None:
                            raw_neck = "Hand on Neck"
                    else:
                        self.neck_hist[side].clear()
        else:
            self.knuckle.update(False, 0.0, now)
            for side in ('L', 'R'):
                self.neck_hist[side].clear()
                self.smooth_hand[side] = None

        hand_covering_face = raw_touch is not None
        if face_lms is None and hand_covering_face:
            presence_status = "Face Covered by Hand"

        # ---------------- Eyes / gaze / head / mouth / emotion ----------------
        if face_lms is not None:
            pts = [(p.x * w, p.y * h) for p in face_lms]

            l_ear = get_ear(pts, LEFT_EYE_IDX)
            r_ear = get_ear(pts, RIGHT_EYE_IDX)
            avg_ear = (l_ear + r_ear) / 2.0
            eyes_open = avg_ear >= EAR_BLINK

            iris_h = iris_v = None
            if eyes_open:
                l_h = get_horizontal_ratio(pts, L_IRIS, *L_CORNERS)
                r_h = get_horizontal_ratio(pts, R_IRIS, *R_CORNERS)
                l_v = get_vertical_ratio(pts, L_IRIS, *L_LID)
                r_v = get_vertical_ratio(pts, R_IRIS, *R_LID)
                iris_h, iris_v = (l_h + r_h) / 2.0, (l_v + r_v) / 2.0
                self.smooth_gaze_h = ema(self.smooth_gaze_h, iris_h)
                self.smooth_gaze_v = ema(self.smooth_gaze_v, iris_v)

                bs_gaze = blendshape_gaze(face_blend) if face_blend else None
                if bs_gaze is not None:
                    bs_h, bs_v = bs_gaze
                    self.gaze_h_guard.update(bs_h, (iris_h - 0.5))
                    self.gaze_v_guard.update(bs_v, (0.5 - iris_v))
                    self.smooth_bs_h = ema(self.smooth_bs_h, self.gaze_h_guard.apply(bs_h))
                    self.smooth_bs_v = ema(self.smooth_bs_v, self.gaze_v_guard.apply(bs_v))

            if self.smooth_bs_h is not None:
                gz_h = self.smooth_bs_h - self.calibrator.get('gaze_h', 0.0)
                gz_v = self.smooth_bs_v - self.calibrator.get('gaze_v', 0.0)
                gaze_num = f"{gz_h:+.2f} {gz_v:+.2f}"
                if gz_h > GAZE_BS_H_MAX:
                    raw_gaze_h = "Right"
                elif gz_h < -GAZE_BS_H_MAX:
                    raw_gaze_h = "Left"
                if gz_v > GAZE_BS_UP_MAX:
                    raw_gaze_v = "Up"
                elif gz_v < -GAZE_BS_DOWN_MAX:
                    raw_gaze_v = "Down"
            elif self.smooth_gaze_h is not None:
                gaze_num = f"{self.smooth_gaze_h:.2f}"
                if self.smooth_gaze_h < GAZE_H_LEFT:
                    raw_gaze_h = "Left"
                elif self.smooth_gaze_h > GAZE_H_RIGHT:
                    raw_gaze_h = "Right"
                if self.smooth_gaze_v < GAZE_V_UP:
                    raw_gaze_v = "Up"
                elif self.smooth_gaze_v > GAZE_V_DOWN:
                    raw_gaze_v = "Down"

            dx = (face_lms[CHEEK_R].x - face_lms[CHEEK_L].x) * w
            dz = (face_lms[CHEEK_R].z - face_lms[CHEEK_L].z) * w
            old_yaw = float(np.degrees(np.arctan2(dz, dx)))
            ex = pts[EYE_OUTER_R][0] - pts[EYE_OUTER_L][0]
            ey = pts[EYE_OUTER_R][1] - pts[EYE_OUTER_L][1]
            old_roll = float(np.degrees(np.arctan2(ey, ex)))
            py = pts[CHIN][1] - pts[FOREHEAD][1]
            pz = (face_lms[CHIN].z - face_lms[FOREHEAD].z) * w
            old_pitch = float(np.degrees(np.arctan2(pz, py)))

            head_angles = matrix_to_head_angles(face_matrix) if face_matrix is not None else None
            if head_angles is not None:
                m_yaw, m_pitch, m_roll = head_angles
                self.yaw_guard.update(m_yaw, old_yaw)
                self.pitch_guard.update(m_pitch, old_pitch)
                self.roll_guard.update(m_roll, old_roll)
                new_yaw = self.yaw_guard.apply(m_yaw)
                new_pitch = self.pitch_guard.apply(m_pitch)
                new_roll = self.roll_guard.apply(m_roll)
            else:
                new_yaw, new_pitch, new_roll = old_yaw, old_pitch, old_roll
            self.smooth_yaw = ema(self.smooth_yaw, new_yaw)
            self.smooth_roll = ema(self.smooth_roll, new_roll)
            self.smooth_pitch = ema(self.smooth_pitch, new_pitch)

            if calib_phase == "sample":
                self.calibrator.add(yaw=self.smooth_yaw, roll=self.smooth_roll, pitch=self.smooth_pitch)
                if self.smooth_bs_h is not None:
                    self.calibrator.add(gaze_h=self.smooth_bs_h, gaze_v=self.smooth_bs_v)

            yaw_rel = self.smooth_yaw - self.calibrator.get('yaw', 0.0)
            roll_rel = self.smooth_roll - self.calibrator.get('roll', 0.0)
            pitch_rel = self.smooth_pitch - self.calibrator.get('pitch', 0.0)

            if yaw_rel > HEAD_YAW_MAX:
                raw_yaw = "Right"
            elif yaw_rel < -HEAD_YAW_MAX:
                raw_yaw = "Left"
            if roll_rel > HEAD_ROLL_MAX:
                raw_roll = "Right"
            elif roll_rel < -HEAD_ROLL_MAX:
                raw_roll = "Left"
            if pitch_rel < -HEAD_PITCH_UP_MAX:
                raw_pitch = "Up"
            elif pitch_rel > HEAD_PITCH_DOWN_MAX:
                raw_pitch = "Down"

            mar = get_mar(pts, MOUTH_IDX)
            if mar > MOUTH_YAWN_MAR and not hand_covering_face:
                raw_mouth = "Yawning"

            if (self.emotion_worker is not None and self.frame_count % EMOTION_EVERY_N == 0
                    and not hand_covering_face and not calibrating):
                xs = [int(p[0]) for p in pts]
                ys = [int(p[1]) for p in pts]
                fx0, fx1 = max(0, min(xs)), min(w, max(xs))
                fy0, fy1 = max(0, min(ys)), min(h, max(ys))
                bw, bh = fx1 - fx0, fy1 - fy0
                if bw > 20 and bh > 20:
                    # square crop with ~18% margin (HSEmotion is trained on detector-style crops)
                    side = int(max(bw, bh) * 1.18)
                    cx, cy = (fx0 + fx1) // 2, (fy0 + fy1) // 2
                    x0 = max(0, cx - side // 2)
                    y0 = max(0, cy - side // 2)
                    x1 = min(w, x0 + side)
                    y1 = min(h, y0 + side)
                    crop = frame_bgr[y0:y1, x0:x1]
                    if crop.size > 0:
                        self.emotion_worker.submit(crop.copy())
        else:
            self.smooth_gaze_h = self.smooth_gaze_v = None
            self.smooth_bs_h = self.smooth_bs_v = None
            self.smooth_yaw = self.smooth_roll = self.smooth_pitch = None

        # ---------------- Debounce ----------------
        if calibrating:
            raw_gaze_h = raw_gaze_v = raw_yaw = raw_roll = raw_pitch = None
            raw_lean = raw_mouth = None
            raw_touch = raw_neck = raw_knuckle = None

        gaze_h_label = self.stable_gaze_h.update(raw_gaze_h, now)
        gaze_v_label = self.stable_gaze_v.update(raw_gaze_v, now)
        yaw_label = self.stable_yaw.update(raw_yaw, now)
        roll_label = self.stable_roll.update(raw_roll, now)
        pitch_label = self.stable_pitch.update(raw_pitch, now)
        lean_label = self.stable_lean.update(raw_lean, now)
        mouth_label = self.stable_mouth.update(raw_mouth, now)
        touch_label = self.stable_touch.update(raw_touch, now)
        neck_label = self.stable_neck.update(raw_neck, now)
        knuckle_label = self.stable_knuckle.update(raw_knuckle, now)

        if gaze_h_label:
            gaze_status = f"Distracted (Looking {gaze_h_label})"
            gaze_code = gaze_h_label.upper()
        elif gaze_v_label:
            gaze_status = f"Distracted (Looking {gaze_v_label})"
            gaze_code = gaze_v_label.upper()
        else:
            gaze_status = "Looking at Screen"
            gaze_code = "SCREEN"

        head_turn_status = f"Head Turned {yaw_label}" if yaw_label else "Facing Screen"
        head_tilt_status = f"Head Tilted {roll_label}" if roll_label else "Upright"
        lean_status = f"Leaning {lean_label}" if lean_label else "Centered"
        pitch_status = {"Up": "Head Raised (Looking Up)",
                        "Down": "Head Lowered"}.get(pitch_label, "Level")
        mouth_status = mouth_label if mouth_label else "Normal"

        if touch_label:
            hand_status = f"Touching Face ({touch_region})" if touch_region else "Touching Face"
        elif neck_label:
            hand_status = neck_label
        elif knuckle_label:
            hand_status = knuckle_label
        else:
            hand_status = "None"

        emotion_label, emotion_age_ms = (self.emotion_worker.snapshot()
                                         if self.emotion_worker is not None else (None, None))

        posture_code = {
            "Normal": "NORMAL",
            "Turtle Posture (Slouch)": "TURTLE",
            "Leaning Far Back": "LEAN_BACK",
            "Crossed Arms": "CROSSED_ARMS",
        }.get(posture_status, "NORMAL")

        presence_code = ("FULL" if presence_status.startswith("Full")
                         else "FACE_COVERED" if "Covered" in presence_status
                         else "HEAD_ONLY" if "Head Only" in presence_status
                         else "NO_FACE")

        state = {
            "type": "state",
            "t": int(time.time() * 1000),
            "frame": self.frame_count,
            "fps": round(self.fps, 1) if self.fps else None,
            "presence": presence_code,
            "presenceText": presence_status,
            "posture": posture_code,
            "postureText": posture_status,
            "lean": (lean_label or "NONE").upper(),
            "leanText": lean_status,
            "gaze": gaze_code,
            "gazeText": gaze_status,
            "gazeValue": gaze_num,
            "head": {
                "yaw": None if yaw_rel is None else round(float(yaw_rel), 1),
                "pitch": None if pitch_rel is None else round(float(pitch_rel), 1),
                "roll": None if roll_rel is None else round(float(roll_rel), 1),
                "turn": (yaw_label or "NONE").upper(),
                "tilt": (roll_label or "NONE").upper(),
                "pitchState": {"Up": "UP", "Down": "DOWN"}.get(pitch_label, "LEVEL"),
            },
            "headTurnText": head_turn_status,
            "headTiltText": head_tilt_status,
            "headPitchText": pitch_status,
            "mouth": (mouth_label or "NORMAL").upper(),
            "mouthText": mouth_status,
            "hand": hand_status,
            "handCode": ("FACE_TOUCH" if touch_label else "NECK" if neck_label
                         else "KNUCKLE" if knuckle_label else "NONE"),
            "emotion": {
                "label": emotion_label or "N/A",
                "ageMs": emotion_age_ms,
            },
            "turn": turn,
            "question": question,
            "calibrating": calibrating,
            "calibPhase": calib_phase,
            "interviewMode": self.interview_mode,
            "emotionEnabled": self.emotion_worker is not None,
        }
        self.last_state = state
        return state
