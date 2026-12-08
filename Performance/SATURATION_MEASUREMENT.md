# POI saturation run

This runner launches the client and captures a time series while you select POIs manually. Start the server separately first. By default it looks for the server process on the same node. Use the SSH options below to collect server CPU, RAM, and GPU metrics from a separate node.

## Run

1. In a server terminal, activate `venv-server` and run `python server.py`. Wait for `[ZMQ] Listening on port 5555`.
2. In a second terminal, activate `venv-client` and run `python Performance\run_saturation_experiment.py`. The script launches `main.py`; do not launch a second client separately.
3. Let the videos play with no POIs for a baseline. Then add POIs one at a time using the client. Keep each count steady for about 30–60 seconds; close the client window when done.

The script reads the active POI count directly from the client, checks the server port, and samples every second by default. Use `--sample-seconds 2` to reduce monitoring overhead, or `--run-name trial_a` to name an output folder.

## Separate client and server nodes

1. Check out this branch on the server node so `Performance/server_resource_agent.py` is present. Install the server requirements (including `psutil`) in the server environment.
2. Configure the client's `server_addresses` with the server node's reachable LAN address, and ensure the server port is reachable from the client.
3. Set up OpenSSH key authentication from the client node to the server node. The remote command must be able to run the server node's Python and read `Performance/server_resource_agent.py`.
4. Start `server.py` on the server node as usual. On the client node, run this from the client virtual environment, replacing the address and paths:

```powershell
python Performance\run_saturation_experiment.py `
  --server-host 192.168.1.20 --server-port 5555 `
  --server-ssh abhin@192.168.1.20 `
  --server-agent-path 'C:\CSA-PT\Performance\server_resource_agent.py' `
  --server-python 'C:\CSA-PT\venv-server\Scripts\python.exe' `
  --server-shell windows
```

For a POSIX server node, use its absolute script/Python paths and omit `--server-shell windows` (the default is `posix`). The client runner starts the remote sampler over SSH and sends it a stop signal when the client exits. SSH must be noninteractive (key authentication and a trusted host key); password prompts are disabled so they cannot stall the capture.

## Output

Each run creates `Performance/saturation_runs/<run-name>/` with:

- `tracking.csv`: active POI count, full client-loop mean and p95 latency, backend request-cycle latency, producer loop FPS, the UI's visual FPS value, active/backend camera counts, and per-window mean/p95 of scheduling, active stream processing, and camera recommender search latency (plus the number of recommender calls).
- `latency_samples.csv`: raw latency samples in long format (`timestamp_local, poi_count, metric, value_ms`), one row per cycle for `scheduling` and `active_stream`, and one row per call for `recommender_search`.
- `resources.csv`: CPU and resident memory for every sampled client/server process, including PID. CPU percentages are reported per logical core and normalized to the logical CPU count of that node. Remote server rows arrive over SSH.
- `gpu.csv`: system GPU utilization and memory. `host_role` identifies whether a GPU sample came from the client or server node. Per-process GPU memory is also recorded in `resources.csv` when NVIDIA exposes it.
- `summary_by_poi.csv`: POI count, number of tracking windows, mean loop latency, average and peak client/server CPU and RAM, client GPU measurements, separate server GPU measurements when remote sampling is enabled, and sample count, mean, p50, and p95 for each latency metric (computed exactly from `latency_samples.csv`).

`tracking_windows` is the number of aggregation rows recorded for a POI count. Each row is nominally about one second, but a window can be shorter when the POI count changes or longer if sampling is delayed. It is not a count of people, frames, or tracking sessions. For more precise elapsed time, sum `window_seconds` for that POI count in `tracking.csv`.

Full-loop latency covers one client iteration: frame reads, request/response work, and display-buffer writes. Backend-cycle latency covers the request/response portion measured by the client. Producer loop FPS is the number of completed client iterations per second; visual FPS uses the same corrected value shown in the UI. GPU utilization and total GPU memory are system-wide per node; per-process GPU memory can be unavailable with Windows WDDM drivers.

Latency metric definitions (all measured in the client producer loop with `time.perf_counter()`):

- **Scheduling latency** (per cycle): building that cycle's backend request plan. This covers choosing TRACKING or REID mode for each POI, choosing its cameras (including camera recommender calls), and the missing-camera check. Window swaps and the blocking `INITIATE_TRACKING` round trip are excluded.
- **Active stream processing latency** (per cycle): processing the streams in the active window. This covers reading backend-camera frames, reading display frames while backend requests are dispatched (the dispatch does not block), and annotating, resizing, and writing every tile to shared memory. The backend response wait and the RTSP `begin_cycle()` wait for new frames are excluded, so the value reflects client-side stream work only.
- **Camera recommender search latency** (per call): one `CameraRecommender.get_nearest_cameras()` call. Calls happen only for POIs in REID mode, so the columns are empty when every POI is tracking. Values are typically microseconds, so they are reported in ms with 4 decimals.

Compare the stable windows at each POI count. A saturation point typically appears as sustained FPS decline and latency increase while CPU/GPU utilization or memory approaches its limit. `backend_camera_count` helps identify runs where camera workload changed along with POI count.
