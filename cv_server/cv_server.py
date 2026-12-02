"""Real-time CV prototype bridge: phone frames in, BehaviourState out.

    python cv_server.py                 # phone streams JPEG frames over WebSocket
    python cv_server.py --camera 0      # desktop webcam, still serves Flutter clients
    python cv_server.py --no-emotion    # skip torch/HSEmotion

Phone (Flutter) connects to ws://<PC>:8765 and sends:
  * binary messages = JPEG frames (640x480-ish, ~8-12 fps)
  * text JSON control:
      {"type":"start","sessionId":"...","question":"..."}
      {"type":"stop"}
      {"type":"turn","value":"LISTENING|THINKING|SPEAKING"}
      {"type":"question","text":"..."}
      {"type":"camera","rotation":0|90|180|270}
      {"type":"recalibrate"}

Server sends:
  * {"type":"state", ...}     at up to 10 Hz
  * {"type":"report", ...}    after "stop"
  * {"type":"ack", ...} / {"type":"hello", ...}

Everything is printed live in the VS Code terminal and the session report is
also written to ./reports/<sessionId>.json.

Production note: this Python process is a prototype. Ship the same
BehaviourState contract from on-device Kotlin + MediaPipe Tasks + TFLite/ONNX.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
from collections import Counter, deque

import cv2
import numpy as np

try:
    import websockets
except Exception as exc:                             # pragma: no cover
    print("Missing dependency: websockets\n  pip install websockets==13.1\n", exc)
    sys.exit(1)

from behavior_core import BehaviorEngine

ROOT = os.path.dirname(os.path.abspath(__file__))
REPORT_DIR = os.path.join(ROOT, "reports")

STATE_SEND_HZ = 10.0
TERMINAL_HZ = 4.0
TIMELINE_EVERY_S = 2.0
TARGET_FPS = 12.0


# ---------------------------------------------------------------------------
# ANSI terminal helpers
# ---------------------------------------------------------------------------
class C:
    RESET = "\x1b[0m"
    BOLD = "\x1b[1m"
    DIM = "\x1b[2m"
    RED = "\x1b[31m"
    GREEN = "\x1b[32m"
    YELLOW = "\x1b[33m"
    BLUE = "\x1b[34m"
    MAGENTA = "\x1b[35m"
    CYAN = "\x1b[36m"
    WHITE = "\x1b[37m"


def color_for(value: str) -> str:
    v = str(value).upper()
    if any(k in v for k in ("ALERT", "NO FACE", "HEAD ONLY", "DISTRACT", "YAWN",
                            "TURTLE", "LEAN BACK", "CROSSED", "TOUCH", "NECK",
                            "KNUCKLE", "COVERED")):
        return C.RED
    if any(k in v for k in ("FULL", "SCREEN", "NORMAL", "CENTERED", "FACING",
                            "UPRIGHT", "LEVEL", "LOOKING AT", "NONE", "N/A")):
        return C.GREEN
    return C.YELLOW


def bar(fraction: float, width: int = 18) -> str:
    fraction = max(0.0, min(1.0, fraction))
    filled = int(round(fraction * width))
    return "[" + "#" * filled + "." * (width - filled) + "]"


# ---------------------------------------------------------------------------
# Session aggregation -> report JSON
# ---------------------------------------------------------------------------
class SessionRecorder:
    def __init__(self, session_id: str, question: str | None = None):
        self.session_id = session_id or time.strftime("session_%Y%m%d_%H%M%S")
        self.started_at = time.time()
        self.started_mono = time.monotonic()
        self.questions = []
        if question:
            self.questions.append({"t": int(time.time() * 1000), "text": question})
        self.frames = 0
        self.presence = Counter()
        self.gaze = Counter()
        self.posture = Counter()
        self.lean = Counter()
        self.head_turn = Counter()
        self.head_tilt = Counter()
        self.head_pitch = Counter()
        self.mouth = Counter()
        self.hand = Counter()
        self.emotion = Counter()
        self.turn = Counter()
        self.sum_yaw = self.sum_pitch = self.sum_roll = 0.0
        self.n_angles = 0
        self.fps_sum = 0.0
        self.fps_n = 0
        self.timeline = []
        self.events = []
        self._last_timeline = 0.0
        self._prev = {}
        self._question = question

    def add(self, state: dict):
        self.frames += 1
        self.presence[state["presence"]] += 1
        self.gaze[state["gaze"]] += 1
        self.posture[state["posture"]] += 1
        self.lean[state["lean"]] += 1
        head = state.get("head") or {}
        self.head_turn[head.get("turn", "NONE")] += 1
        self.head_tilt[head.get("tilt", "NONE")] += 1
        self.head_pitch[head.get("pitchState", "LEVEL")] += 1
        self.mouth[state["mouth"]] += 1
        self.hand[state.get("handCode", "NONE")] += 1
        self.turn[state.get("turn", "LISTENING")] += 1
        emo = (state.get("emotion") or {}).get("label") or "N/A"
        if emo != "N/A":
            self.emotion[emo] += 1
        for key, total in (("yaw", "sum_yaw"), ("pitch", "sum_pitch"), ("roll", "sum_roll")):
            val = head.get(key)
            if val is not None:
                setattr(self, total, getattr(self, total) + float(val))
                if key == "yaw":
                    self.n_angles += 1
        if state.get("fps"):
            self.fps_sum += float(state["fps"])
            self.fps_n += 1

        # discrete event log (state transitions only)
        for key, label in (("presence", "Presence"), ("gaze", "Gaze"),
                           ("posture", "Posture"), ("lean", "Lean"),
                           ("mouth", "Mouth")):
            cur = state.get(key)
            if key == "presence":
                cur = state.get("presenceText")
            if self._prev.get(key) != cur:
                self._prev[key] = cur
                if cur not in (None, "FULL", "SCREEN", "NORMAL", "NONE", "CENTERED"):
                    self.events.append({"t": int(time.time() * 1000),
                                        "kind": label, "value": cur})

        now = time.monotonic()
        if now - self._last_timeline >= TIMELINE_EVERY_S:
            self._last_timeline = now
            self.timeline.append({
                "t": int(time.time() * 1000),
                "presence": state["presence"],
                "gaze": state["gaze"],
                "posture": state["posture"],
                "lean": state["lean"],
                "head": head,
                "mouth": state["mouth"],
                "emotion": emo,
                "turn": state.get("turn"),
            })

    def set_question(self, text: str, now_wall: float | None = None):
        if not text:
            return
        self.questions.append({"t": int((now_wall or time.time()) * 1000), "text": text})
        self._question = text

    def build_report(self) -> dict:
        duration = max(0.001, time.monotonic() - self.started_mono)
        total = max(1, self.frames)

        def pct(counter, key):
            return round(100.0 * counter.get(key, 0) / total, 1)

        dominant_emotion = self.emotion.most_common(1)
        report = {
            "sessionId": self.session_id,
            "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.started_at)),
            "endedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "durationSeconds": round(duration, 1),
            "framesAnalysed": self.frames,
            "avgFps": round(self.fps_sum / self.fps_n, 1) if self.fps_n else None,
            "questions": self.questions,
            "summary": {
                "presenceFullPct": pct(self.presence, "FULL"),
                "noFacePct": pct(self.presence, "NO_FACE"),
                "headOnlyPct": pct(self.presence, "HEAD_ONLY"),
                "lookingAtScreenPct": pct(self.gaze, "SCREEN"),
                "distractedPct": round(100.0 - pct(self.gaze, "SCREEN"), 1),
                "normalPosturePct": pct(self.posture, "NORMAL"),
                "slouchPct": pct(self.posture, "TURTLE"),
                "leanBackPct": pct(self.posture, "LEAN_BACK"),
                "yawnPct": pct(self.mouth, "YAWNING"),
                "dominantEmotion": dominant_emotion[0][0] if dominant_emotion else "N/A",
            },
            "counts": {
                "presence": dict(self.presence),
                "gaze": dict(self.gaze),
                "posture": dict(self.posture),
                "lean": dict(self.lean),
                "headTurn": dict(self.head_turn),
                "headTilt": dict(self.head_tilt),
                "headPitch": dict(self.head_pitch),
                "mouth": dict(self.mouth),
                "hand": dict(self.hand),
                "emotion": dict(self.emotion),
                "turn": dict(self.turn),
            },
            "averages": {
                "yaw": round(self.sum_yaw / self.n_angles, 1) if self.n_angles else None,
                "pitch": round(self.sum_pitch / self.n_angles, 1) if self.n_angles else None,
                "roll": round(self.sum_roll / self.n_angles, 1) if self.n_angles else None,
            },
            "events": self.events[-200:],
            "timeline": self.timeline[-300:],
        }
        return report


# ---------------------------------------------------------------------------
# Shared runtime state
# ---------------------------------------------------------------------------
class Runtime:
    def __init__(self, engine: BehaviorEngine, rotation: int = 0):
        self.engine = engine
        self.rotation = rotation
        self.clients = set()
        self.latest_frame = None
        self.frame_lock = threading.Lock()
        self.turn = "LISTENING"
        self.question = None
        self.session: SessionRecorder | None = None
        self.last_broadcast = 0.0
        self.last_terminal = 0.0
        self.recent_events = deque(maxlen=6)
        self.started_mono = time.monotonic()
        self.last_state = None
        self._seen_events = set()
        self.websocket_path = "/"

    def push_frame(self, data):
        with self.frame_lock:
            self.latest_frame = data

    def take_frame(self):
        with self.frame_lock:
            frame, self.latest_frame = self.latest_frame, None
        return frame

    def start_session(self, session_id=None, question=None):
        self.session = SessionRecorder(session_id or "", question)
        self.question = question
        self.recent_events.clear()
        self._seen_events.clear()
        self.engine.recalibrate()
        return self.session

    def stop_session(self):
        session, self.session = self.session, None
        return session


RUNTIME: Runtime | None = None


def decode_frame(payload, rotation: int):
    if isinstance(payload, np.ndarray):
        frame = payload
    else:
        arr = np.frombuffer(payload, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return None
    if rotation == 90:
        frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
    elif rotation == 180:
        frame = cv2.rotate(frame, cv2.ROTATE_180)
    elif rotation == 270:
        frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return frame


def print_panel(state, clients, session, recent_events, fps):
    if state is None:
        return
    head = state.get("head") or {}
    emo = state.get("emotion") or {}
    presence = state.get("presenceText", "-")
    lines = []
    lines.append(f"{C.BOLD}{C.CYAN}GP Multi-Modal Behavioural CV  |  Python prototype{C.RESET}")
    lines.append(f"{C.DIM}ws://0.0.0.0:8765   clients: {len(clients)}   "
                 f"frames: {session.frames if session else 0}   "
                 f"analysis FPS: {fps or 0:.1f}   "
                 f"interviewMode: {'on' if state.get('interviewMode') else 'off'}{C.RESET}")
    lines.append("")
    if state.get("calibrating"):
        phase = state.get("calibPhase")
        if phase == "wait":
            lines.append(f"{C.YELLOW}{C.BOLD}  CALIBRATION: get ready, look straight at the screen...{C.RESET}")
        else:
            lines.append(f"{C.YELLOW}{C.BOLD}  CALIBRATION: hold still, recording baseline...{C.RESET}")
        lines.append("")
    rows = [
        ("Presence", presence, state.get("presence")),
        ("Posture", state.get("postureText"), state.get("posture")),
        ("Body lean", state.get("leanText"), state.get("lean")),
        ("Gaze", f"{state.get('gazeText')}  [{state.get('gazeValue') or '-'}]", state.get("gaze")),
        ("Head turn", f"{state.get('headTurnText')}  [{head.get('yaw')} deg]", head.get("turn")),
        ("Head tilt", f"{state.get('headTiltText')}  [{head.get('roll')} deg]", head.get("tilt")),
        ("Head pitch", f"{state.get('headPitchText')}  [{head.get('pitch')} deg]", head.get("pitchState")),
        ("Mouth", state.get("mouthText"), state.get("mouth")),
        ("Hand behaviour", state.get("hand"), state.get("handCode")),
        ("Emotion", f"{emo.get('label', 'N/A')}  (age {emo.get('ageMs') or '-'} ms)", emo.get("label")),
        ("ASR turn", state.get("turn"), state.get("turn")),
    ]
    for label, value, code in rows:
        col = color_for(f"{code} {value}")
        lines.append(f"  {label:<16} {col}{str(value):<44}{C.RESET}")
    lines.append("")
    if state.get("question"):
        lines.append(f"  {C.BOLD}Question:{C.RESET} {state.get('question')}")
    if recent_events:
        lines.append("")
        lines.append(f"  {C.DIM}recent events{C.RESET}")
        for ev in list(recent_events)[-4:]:
            lines.append(f"    {C.DIM}{ev}{C.RESET}")
    sys.stdout.write("\x1b[2J\x1b[H" + "\n".join(lines) + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------------------
# Analysis loop
# ---------------------------------------------------------------------------
async def analysis_loop(loop, executor):
    global RUNTIME
    rt = RUNTIME
    assert rt is not None
    last_process = 0.0
    while True:
        await asyncio.sleep(0.005)
        payload = rt.take_frame()
        if payload is None:
            continue
        now = time.monotonic()
        min_dt = 1.0 / max(1.0, TARGET_FPS)
        if now - last_process < min_dt:
            continue
        last_process = now

        frame = decode_frame(payload, rt.rotation)
        if frame is None:
            continue

        try:
            state = await loop.run_in_executor(
                executor, lambda: rt.engine.process(frame, turn=rt.turn, question=rt.question))
        except Exception as exc:
            print(f"Analysis error: {exc}", flush=True)
            continue

        if rt.session is not None:
            rt.session.add(state)

        for key, label in (("presenceText", "Presence"), ("gazeText", "Gaze"),
                           ("postureText", "Posture"), ("leanText", "Lean"),
                           ("mouthText", "Mouth")):
            value = state.get(key)
            if value and not any(x in value for x in ("Full", "Looking at Screen", "Normal",
                                                      "Centered", "None")):
                key2 = (label, value)
                if key2 not in rt._seen_events:
                    rt._seen_events.add(key2)
                    rt.recent_events.append(
                        f"{time.strftime('%H:%M:%S')}  {label}: {value}")
                    if len(rt._seen_events) > 100:
                        rt._seen_events.clear()

        rt.last_state = state
        now = time.monotonic()
        if now - rt.last_broadcast >= 1.0 / STATE_SEND_HZ:
            rt.last_broadcast = now
            await broadcast(json.dumps(state, separators=(",", ":")))
        if now - rt.last_terminal >= 1.0 / TERMINAL_HZ:
            rt.last_terminal = now
            print_panel(state, rt.clients, rt.session, rt.recent_events, state.get("fps"))


async def broadcast(text):
    rt = RUNTIME
    assert rt is not None
    if not rt.clients:
        return
    dead = []
    for ws in list(rt.clients):
        try:
            await ws.send(text)
        except Exception:
            dead.append(ws)
    for ws in dead:
        rt.clients.discard(ws)


def save_report(report: dict) -> str:
    os.makedirs(REPORT_DIR, exist_ok=True)
    sid = report["sessionId"].replace("/", "_").replace("\\", "_")
    path = os.path.join(REPORT_DIR, f"{sid}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)
    latest = os.path.join(REPORT_DIR, "latest_report.json")
    with open(latest, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)
    return path


def print_report_summary(report: dict, path: str):
    s = report.get("summary", {})
    print("\n" + "=" * 72)
    print(f"{C.BOLD}{C.GREEN}SESSION REPORT  {report['sessionId']}{C.RESET}")
    print(f"  duration        {report['durationSeconds']} s   "
          f"frames {report['framesAnalysed']}   fps {report['avgFps']}")
    print(f"  full presence   {s.get('presenceFullPct')} %")
    print(f"  looking screen  {s.get('lookingAtScreenPct')} %   "
          f"distracted {s.get('distractedPct')} %")
    print(f"  normal posture  {s.get('normalPosturePct')} %   "
          f"slouch {s.get('slouchPct')} %   lean-back {s.get('leanBackPct')} %")
    print(f"  dominant emotion {s.get('dominantEmotion')}")
    print(f"  saved to        {path}")
    print("=" * 72 + "\n")


# ---------------------------------------------------------------------------
# WebSocket handler
# ---------------------------------------------------------------------------
async def handler(ws, path=None):
    rt = RUNTIME
    assert rt is not None
    rt.clients.add(ws)
    try:
        await ws.send(json.dumps({
            "type": "hello",
            "server": "cv_server",
            "version": 1,
            "rotation": rt.rotation,
            "interviewMode": rt.engine.interview_mode,
            "emotionEnabled": rt.engine.emotion_worker is not None,
        }))
        async for message in ws:
            if isinstance(message, (bytes, bytearray)):
                rt.push_frame(bytes(message))
                continue
            try:
                msg = json.loads(message)
            except Exception:
                continue
            mtype = msg.get("type")
            if mtype == "start":
                sid = msg.get("sessionId")
                question = msg.get("question")
                session = rt.start_session(sid, question)
                await ws.send(json.dumps({
                    "type": "ack", "action": "start",
                    "sessionId": session.session_id,
                }))
                print(f"\n[server] session started: {session.session_id}", flush=True)
            elif mtype == "stop":
                session = rt.stop_session()
                if session is None:
                    await ws.send(json.dumps({"type": "error", "message": "no active session"}))
                    continue
                report = session.build_report()
                path = save_report(report)
                print_report_summary(report, path)
                await broadcast(json.dumps({"type": "report", "report": report},
                                           separators=(",", ":")))
            elif mtype == "turn":
                value = str(msg.get("value", "LISTENING")).upper()
                if value in ("LISTENING", "THINKING", "SPEAKING"):
                    rt.turn = value
            elif mtype == "question":
                text = str(msg.get("text", "")).strip()
                rt.question = text or None
                if rt.session is not None and text:
                    rt.session.set_question(text)
            elif mtype == "camera":
                try:
                    rt.rotation = int(msg.get("rotation", 0)) % 360
                except Exception:
                    pass
            elif mtype == "recalibrate":
                rt.engine.recalibrate()
            elif mtype == "ping":
                await ws.send(json.dumps({"type": "pong", "t": int(time.time() * 1000)}))
    except Exception:
        pass
    finally:
        rt.clients.discard(ws)


# ---------------------------------------------------------------------------
# Optional desktop webcam source
# ---------------------------------------------------------------------------
def start_webcam(camera_index: int, rt: Runtime):
    cap = cv2.VideoCapture(camera_index, cv2.CAP_ANY)
    if not cap.isOpened():
        print(f"ERROR: could not open webcam {camera_index}")
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    cap.set(cv2.CAP_PROP_FPS, 30)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    def run():
        while True:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            rt.push_frame(frame)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return cap


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
async def main_async(args):
    global RUNTIME
    engine = BehaviorEngine(interview_mode=not args.hands, use_emotion=not args.no_emotion)
    RUNTIME = Runtime(engine, rotation=args.rotation)
    os.makedirs(REPORT_DIR, exist_ok=True)

    cap = None
    if args.camera is not None:
        cap = start_webcam(args.camera, RUNTIME)
        if cap is None:
            engine.close()
            return
        sid = args.session or time.strftime("webcam_%Y%m%d_%H%M%S")
        RUNTIME.start_session(sid)
        print(f"[server] webcam session started: {sid}")

    loop = asyncio.get_running_loop()
    from concurrent.futures import ThreadPoolExecutor
    executor = ThreadPoolExecutor(max_workers=1)
    tasks = [asyncio.create_task(analysis_loop(loop, executor))]
    try:
        async with websockets.serve(handler, args.host, args.port, max_size=8 * 1024 * 1024):
            print(f"\n{C.BOLD}{C.GREEN}CV server ready{C.RESET}")
            print(f"  WebSocket : ws://{args.host}:{args.port}")
            print(f"  Phone     : adb reverse tcp:{args.port} tcp:{args.port}  -> ws://127.0.0.1:{args.port}")
            print(f"  Reports   : {REPORT_DIR}")
            print(f"  Mode      : {'webcam ' + str(args.camera) if args.camera is not None else 'phone stream'}"
                  f"   emotion={'on' if not args.no_emotion else 'off'}"
                  f"   hands={'on' if args.hands else 'off (interview framing)'}")
            print("  Press Ctrl+C to stop.\n")
            await asyncio.Future()
    finally:
        for t in tasks:
            t.cancel()
        if cap is not None:
            cap.release()
        engine.close()


def main():
    parser = argparse.ArgumentParser(description="Behavioural CV WebSocket prototype")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--camera", type=int, default=None,
                        help="also read a local webcam and analyse it (desktop testing)")
    parser.add_argument("--session", default=None)
    parser.add_argument("--rotation", type=int, default=0, choices=[0, 90, 180, 270],
                        help="rotate incoming phone JPEGs (try 90/270 for portrait front cameras)")
    parser.add_argument("--no-emotion", action="store_true")
    parser.add_argument("--hands", action="store_true",
                        help="enable hand behaviours (needs arms in frame; off in interview mode)")
    args = parser.parse_args()
    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        print("\n[server] stopped")


if __name__ == "__main__":
    main()
