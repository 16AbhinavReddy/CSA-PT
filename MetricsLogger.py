import os
import threading
import pandas as pd

class MetricsLogger:
    def __init__(self, config: dict, run_id: str, flush_interval: int = 20):
        """
        config must include 'metrics_log_path' pointing to a .csv file.
        run_id: unique identifier for this experiment or process.
        flush_interval: number of entries per metric before auto-flush & average.
        """
        self.filepath       = config.get("metrics_log_path")
        if not self.filepath:
            raise ValueError("config must include 'metrics_log_path'")
        self.run_id         = run_id
        self.flush_interval = flush_interval

        self._lock    = threading.Lock()
        # map metric_name -> list of elapsed times
        self._buffers = {}
        self._metrics_summary  = {}

    def log(self, metric: str, elapsed: float):
        """Record one measurement; when enough samples, compute batch average and update cumulative stats."""
        # self._write_raw(metric, elapsed)
        with self._lock:
            buf = self._buffers.setdefault(metric, [])
            buf.append(elapsed)

            if len(buf) >= self.flush_interval:
                batch_sum   = sum(buf)
                batch_count = len(buf)
                buf.clear()

                # Update cumulative summary
                summary = self._metrics_summary.get(metric, {"total_sum": 0.0, "total_count": 0})
                summary["total_sum"]   += batch_sum
                summary["total_count"] += batch_count
                self._metrics_summary[metric] = summary

                # Compute new cumulative average
                avg_elapsed = summary["total_sum"] / summary["total_count"]

                # Write updated row
                self._update_csv(metric, avg_elapsed, summary["total_count"])

    def _write_raw(self, metric: str, elapsed: float):
        """Append raw elapsed time entry to a separate CSV file per metric."""
        base, ext = os.path.splitext(self.filepath)
        raw_path = f"{base}_{metric}.csv"
        dirpath = os.path.dirname(raw_path)
        if dirpath:
            os.makedirs(dirpath, exist_ok=True)

        # Prepare DataFrame for this single entry
        df = pd.DataFrame([{
            "run_id": self.run_id,
            "elapsed": elapsed
        }])
        # Write header only if new file
        write_header = not os.path.exists(raw_path)
        df.to_csv(
            raw_path,
            mode='a',
            header=write_header,
            index=False
        )

    def _update_csv(self, metric: str, avg_elapsed: float, count: int):
        """
        Ensure one row per (run_id, metric). Update its average & total count, or insert if new.
        """
        dirpath = os.path.dirname(self.filepath)
        if dirpath:
            os.makedirs(dirpath, exist_ok=True)

        if os.path.exists(self.filepath):
            df = pd.read_csv(self.filepath)
        else:
            df = pd.DataFrame(columns=["run_id", "metric", "average_elapsed", "count"])

        mask = (df["run_id"] == self.run_id) & (df["metric"] == metric)
        if mask.any():
            df.loc[mask, "average_elapsed"] = avg_elapsed
            df.loc[mask, "count"] = count
        else:
            new_row = pd.DataFrame([{
                "run_id":         self.run_id,
                "metric":         metric,
                "average_elapsed": avg_elapsed,
                "count":          count
            }])
            df = pd.concat([df, new_row], ignore_index=True)

        df.to_csv(self.filepath, index=False)
