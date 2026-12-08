import csv
import math
import statistics
import time
from datetime import datetime
from pathlib import Path


LATENCY_SAMPLES_CSV = "latency_samples.csv"

# Per-event latency metrics recorded alongside the per-window tracking rows.
#   scheduling        -- per client cycle: building the backend request plan
#                        (per-POI mode/camera selection incl. recommender calls,
#                        and the missing-camera check).
#   active_stream     -- per client cycle: reading the active-window streams,
#                        dispatching backend requests (non-blocking), and
#                        annotating/resizing/writing the display buffers.
#                        Excludes the backend response wait and the RTSP
#                        begin_cycle() frame wait.
#   recommender_search -- per CameraRecommender.get_nearest_cameras() call
#                        (only issued for POIs in REID mode).
LATENCY_METRICS = ("scheduling", "active_stream", "recommender_search")


def _p95(values):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


class SaturationMetricsWriter:
    """Write one compact tracking-performance row per stable POI-count window.

    Raw per-event latency samples are also written to latency_samples.csv
    (long format) so exact percentiles can be computed per POI count.
    """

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
        "mean_scheduling_ms",
        "p95_scheduling_ms",
        "mean_active_stream_ms",
        "p95_active_stream_ms",
        "recommender_calls",
        "mean_recommender_search_ms",
        "p95_recommender_search_ms",
    ]
    SAMPLE_FIELDNAMES = ["timestamp_local", "poi_count", "metric", "value_ms"]

    def __init__(self, path, flush_seconds=1.0):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("w", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._file, fieldnames=self.FIELDNAMES)
        self._writer.writeheader()
        self._file.flush()
        self._samples_file = (path.parent / LATENCY_SAMPLES_CSV).open("w", newline="", encoding="utf-8")
        self._samples_writer = csv.writer(self._samples_file)
        self._samples_writer.writerow(self.SAMPLE_FIELDNAMES)
        self._samples_file.flush()
        self.flush_seconds = flush_seconds
        self._poi_count = None
        self._started = None
        self._loop_ms = []
        self._backend_ms = []
        self._fps = []
        self._active_cameras = []
        self._backend_cameras = []
        self._scheduling_ms = []
        self._active_stream_ms = []
        self._recommender_ms = []

    def record(self, loop_ms, backend_ms, display_fps, poi_count,
               active_cameras, backend_cameras,
               scheduling_ms=None, active_stream_ms=None, recommender_ms=()):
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

        timestamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
        if scheduling_ms is not None:
            self._scheduling_ms.append(scheduling_ms)
            self._samples_writer.writerow([timestamp, poi_count, "scheduling", f"{scheduling_ms:.4f}"])
        if active_stream_ms is not None:
            self._active_stream_ms.append(active_stream_ms)
            self._samples_writer.writerow([timestamp, poi_count, "active_stream", f"{active_stream_ms:.4f}"])
        for value in recommender_ms:
            self._recommender_ms.append(value)
            self._samples_writer.writerow([timestamp, poi_count, "recommender_search", f"{value:.4f}"])

        if now - self._started >= self.flush_seconds:
            self._flush(now)

    def _flush(self, now):
        if not self._loop_ms:
            self._started = now
            return
        self._writer.writerow({
            "timestamp_local": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "window_seconds": round(now - self._started, 3),
            "poi_count": self._poi_count,
            "active_camera_count": round(statistics.fmean(self._active_cameras), 2),
            "backend_camera_count": round(statistics.fmean(self._backend_cameras), 2),
            "loop_count": len(self._loop_ms),
            "backend_request_loops": len(self._backend_ms),
            "mean_loop_ms": round(statistics.fmean(self._loop_ms), 3),
            "p95_loop_ms": round(_p95(self._loop_ms), 3),
            "mean_backend_cycle_ms": round(statistics.fmean(self._backend_ms), 3) if self._backend_ms else "",
            "producer_fps": round(len(self._loop_ms) / max(now - self._started, 0.001), 3),
            "display_fps": round(statistics.fmean(self._fps), 3),
            "mean_scheduling_ms": round(statistics.fmean(self._scheduling_ms), 4) if self._scheduling_ms else "",
            "p95_scheduling_ms": round(_p95(self._scheduling_ms), 4) if self._scheduling_ms else "",
            "mean_active_stream_ms": round(statistics.fmean(self._active_stream_ms), 3) if self._active_stream_ms else "",
            "p95_active_stream_ms": round(_p95(self._active_stream_ms), 3) if self._active_stream_ms else "",
            "recommender_calls": len(self._recommender_ms),
            "mean_recommender_search_ms": round(statistics.fmean(self._recommender_ms), 4) if self._recommender_ms else "",
            "p95_recommender_search_ms": round(_p95(self._recommender_ms), 4) if self._recommender_ms else "",
        })
        self._file.flush()
        self._samples_file.flush()
        self._started = now
        self._loop_ms.clear()
        self._backend_ms.clear()
        self._fps.clear()
        self._active_cameras.clear()
        self._backend_cameras.clear()
        self._scheduling_ms.clear()
        self._active_stream_ms.clear()
        self._recommender_ms.clear()

    def close(self):
        self._flush(time.monotonic())
        self._file.close()
        self._samples_file.close()
