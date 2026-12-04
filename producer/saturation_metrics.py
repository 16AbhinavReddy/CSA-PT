import csv
import math
import os
import statistics
import time
from datetime import datetime
from pathlib import Path


class SaturationMetricsWriter:
    """Write one compact tracking-performance row per stable POI-count window."""

    FIELDNAMES = [
        "timestamp_local",
        "window_seconds",
        "poi_count",
        "active_camera_count",
        "backend_camera_count",
        "loop_count",
        "backend_request_loops",
        "mean_loop_ms",
        "p95_loop_ms",
        "mean_backend_cycle_ms",
        "producer_fps",
        "display_fps",
    ]

    def __init__(self, path, flush_seconds=1.0):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("w", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._file, fieldnames=self.FIELDNAMES)
        self._writer.writeheader()
        self._file.flush()
        self.flush_seconds = flush_seconds
        self._poi_count = None
        self._started = None
        self._loop_ms = []
        self._backend_ms = []
        self._fps = []
        self._active_cameras = []
        self._backend_cameras = []

    def record(self, loop_ms, backend_ms, display_fps, poi_count,
               active_cameras, backend_cameras):
        now = time.monotonic()
        if self._poi_count is not None and poi_count != self._poi_count:
            self._flush(now)
        if self._started is None:
            self._started = now
        self._poi_count = poi_count
        self._loop_ms.append(loop_ms)
        if backend_ms is not None:
            self._backend_ms.append(backend_ms)
        self._fps.append(display_fps)
        self._active_cameras.append(active_cameras)
        self._backend_cameras.append(backend_cameras)
        if now - self._started >= self.flush_seconds:
            self._flush(now)

    def _flush(self, now):
        if not self._loop_ms:
            self._started = now
            return
        ordered = sorted(self._loop_ms)
        p95_index = max(0, math.ceil(0.95 * len(ordered)) - 1)
        self._writer.writerow({
            "timestamp_local": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "window_seconds": round(now - self._started, 3),
            "poi_count": self._poi_count,
            "active_camera_count": round(statistics.fmean(self._active_cameras), 2),
            "backend_camera_count": round(statistics.fmean(self._backend_cameras), 2),
            "loop_count": len(self._loop_ms),
            "backend_request_loops": len(self._backend_ms),
            "mean_loop_ms": round(statistics.fmean(self._loop_ms), 3),
            "p95_loop_ms": round(ordered[p95_index], 3),
            "mean_backend_cycle_ms": round(statistics.fmean(self._backend_ms), 3) if self._backend_ms else "",
            "producer_fps": round(len(self._loop_ms) / max(now - self._started, 0.001), 3),
            "display_fps": round(statistics.fmean(self._fps), 3),
        })
        self._file.flush()
        self._started = now
        self._loop_ms.clear()
        self._backend_ms.clear()
        self._fps.clear()
        self._active_cameras.clear()
        self._backend_cameras.clear()

    def close(self):
        self._flush(time.monotonic())
        self._file.close()
