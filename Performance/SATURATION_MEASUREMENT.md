# POI saturation run

This runner launches the client and captures a time series while you select POIs manually. Start the server separately first.

## Run

1. In a server terminal, activate `venv-server` and run `python server.py`. Wait for `[ZMQ] Listening on port 5555`.
2. In a second terminal, activate `venv-client` and run `python Performance\run_saturation_experiment.py`. The script launches `main.py`; do not launch a second client separately.
3. Let the videos play with no POIs for a baseline. Then add POIs one at a time using the client. Keep each count steady for about 30–60 seconds; close the client window when done.

The script reads the active POI count directly from the client, checks the server port, and samples every second by default. Use `--sample-seconds 2` to reduce monitoring overhead, or `--run-name trial_a` to name an output folder.

## Output

Each run creates `Performance/saturation_runs/<run-name>/` with:

- `tracking.csv`: active POI count, full client-loop mean and p95 latency, backend request-cycle latency, producer loop FPS, the UI's visual FPS value, and active/backend camera counts.
- `resources.csv`: CPU and resident memory for every Python process in `venv-client` and `venv-server`, including PID. CPU percentages are reported both per logical core and normalized to total host capacity.
- `gpu.csv`: system GPU utilization and memory, plus best-effort GPU memory per process in `resources.csv` when NVIDIA exposes it.
- `summary_by_poi.csv`: POI count, number of tracking windows, mean loop latency, average and peak client/server CPU and RAM, and the GPU measurements.

`tracking_windows` is the number of aggregation rows recorded for a POI count. Each row is nominally about one second, but a window can be shorter when the POI count changes or longer if sampling is delayed. It is not a count of people, frames, or tracking sessions. For more precise elapsed time, sum `window_seconds` for that POI count in `tracking.csv`.

Full-loop latency covers one client iteration: frame reads, request/response work, and display-buffer writes. Backend-cycle latency covers the request/response portion measured by the client. Producer loop FPS is the number of completed client iterations per second; visual FPS uses the same corrected value shown in the UI. GPU utilization and total GPU memory are system-wide; per-process GPU memory can be unavailable with Windows WDDM drivers.

Compare the stable windows at each POI count. A saturation point typically appears as sustained FPS decline and latency increase while CPU/GPU utilization or memory approaches its limit. `backend_camera_count` helps identify runs where camera workload changed along with POI count.
