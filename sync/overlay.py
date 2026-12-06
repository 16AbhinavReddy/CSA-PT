"""
Timestamp overlay for displayed tiles (clientconfig.json: "ShowTimestamps": true).

RTSP tiles : capture time (from the camera/server RTCP clock) and age at display time
             ("cap 12:34:56.789  age 42 ms"); "arr" instead of "cap" until the first RTCP SR.
File tiles : position in the video ("t 12.345 s"), read from the existing reader state
             (no change to the file readers).
"""

import time
from datetime import datetime

import cv2

FONT = cv2.FONT_HERSHEY_SIMPLEX
LINE = cv2.LINE_AA


def _clock(ts, fmt):
    s = datetime.fromtimestamp(ts).strftime(fmt)
    return s[:-3] if fmt.endswith("%f") else s          # microseconds -> milliseconds


def tile_text(reader, tile_idx, cfg, fps):
    fmt = cfg.get("TimestampFormat", "%H:%M:%S.%f")
    info_fn = getattr(reader, "frame_info", None)
    if info_fn is not None:                              # RTSP reader
        info = info_fn(tile_idx)
        if not info:
            return None
        if info["capture"] is not None:
            age = (time.time() - info["capture"]) * 1000
            text = f"cap {_clock(info['capture'], fmt)}  age {age:.0f} ms"
        else:
            text = f"arr {_clock(info['arrival'], fmt)}  (no RTCP)"
        return text + ("  LATE" if info.get("late") else "")
    pts = getattr(reader, "resume_pts", None)            # PyAV file reader
    if pts is not None and tile_idx < len(pts):
        return f"t {float(pts[tile_idx]):.3f} s"
    frames = getattr(reader, "resume_frame", None)       # OpenCV file reader
    if frames is not None and tile_idx < len(frames) and fps:
        return f"t {frames[tile_idx] / fps:.3f} s"
    return None


def draw(frame, text, y=60, scale=0.6):
    if not text:
        return
    cv2.putText(frame, text, (10, y), FONT, scale, (0, 0, 0), 4, LINE)      # outline
    cv2.putText(frame, text, (10, y), FONT, scale, (255, 255, 0), 1, LINE)
