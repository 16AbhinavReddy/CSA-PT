"""Run the client while recording POI, process, NVIDIA GPU, and latency metrics.

Latency metrics: scheduling, active stream processing, and camera recommender
search (see producer/saturation_metrics.py for exact definitions).

Start server.py separately, then run this script from the client virtualenv.
The script launches main.py; manually select and remove POIs in its UI.
"""

import argparse
import csv
import json
import math
import os
import shutil
import shlex
import socket
import statistics
import subprocess
import sys
import time
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import psutil


REPO_ROOT = Path(__file__).resolve().parents[1]
TRACKING_CSV = "tracking.csv"
LATENCY_SAMPLES_CSV = "latency_samples.csv"
LATENCY_METRICS = ("scheduling", "active_stream", "recommender_search")
RESOURCE_FIELDS = [
    "timestamp_local", "poi_count", "role", "pid", "parent_pid", "process_name", "executable",
    "cpu_pct_one_core", "cpu_pct_host", "rss_mb", "gpu_memory_mb",
]
GPU_FIELDS = [
    "timestamp_local", "poi_count", "host_role", "gpu_index", "gpu_util_pct",
    "gpu_memory_used_mb", "gpu_memory_total_mb", "gpu_memory_pct",
]


def parse_number(value):
    value = value.strip()
    if not value or value.upper() in {"N/A", "[N/A]", "NOT SUPPORTED"}:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def latest_poi_count(path):
    if not path.exists():
        return 0
    last_row = None
    try:
        with path.open("r", newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                last_row = row
    except (OSError, csv.Error):
        return 0
    try:
        return int(last_row["poi_count"]) if last_row else 0
    except (KeyError, TypeError, ValueError):
        return 0


def find_server_root(repo_root):
    repo_path = os.path.normcase(str(repo_root.resolve()))
    for proc in psutil.process_iter(attrs=["pid", "cmdline", "cwd", "exe"]):
        try:
            info = proc.info
            cwd = os.path.normcase(str(Path(info.get("cwd") or "").resolve()))
            args = info.get("cmdline") or []
            runs_server = any(Path(arg).name.lower() == "server.py" for arg in args)
            if cwd == repo_path and runs_server:
                return info["pid"]
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return None


def process_groups(client_pid, server_pid, server_env, include_server=True):
    groups = {"client": {}, "server": {}}
    for role, root_pid in (("client", client_pid), ("server", server_pid)):
        if root_pid is None:
            continue
        try:
            root = psutil.Process(root_pid)
            groups[role][root.pid] = root
            for child in root.children(recursive=True):
                groups[role][child.pid] = child
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    # Include the venv-server process tree if its launcher command line was
    # hidden by Windows; descendants of a detected server root remain preferred.
    if include_server and server_pid is None:
        server_prefix = os.path.normcase(str(server_env.resolve())) + os.sep
        for proc in psutil.process_iter(attrs=["pid", "exe"]):
            try:
                exe = os.path.normcase(os.path.abspath(proc.info.get("exe") or ""))
                if exe.startswith(server_prefix):
                    groups["server"][proc.info["pid"]] = proc
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
    return groups


def collect_remote_rows(ssh_process, run_dir, pending_rows, errors, ready_event):
    """Read JSONL samples from the remote agent while SSH remains connected."""
    tracking_path = run_dir / TRACKING_CSV
    for line in ssh_process.stdout:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            errors.append(line)
            continue
        item["timestamp_local"] = datetime.now().astimezone().isoformat(timespec="milliseconds")
        item["poi_count"] = latest_poi_count(tracking_path)
        row_type = item.pop("type", "")
        if row_type == "status":
            if item.get("message") == "ready":
                ready_event.set()
            continue
        if row_type == "resource":
            item["role"] = "server"
            pending_rows.append(("resource", item))
        elif row_type == "gpu":
            item["host_role"] = "server"
            pending_rows.append(("gpu", item))


def query_nvidia_smi(nvidia_smi):
    gpu_rows = []
    process_memory = {}
    errors = []
    try:
        result = subprocess.run(
            [nvidia_smi, "--query-gpu=index,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=True,
        )
        for row in csv.reader(result.stdout.splitlines()):
            if len(row) < 4:
                continue
            gpu_rows.append({
                "gpu_index": row[0].strip(),
                "gpu_util_pct": parse_number(row[1]),
                "gpu_memory_used_mb": parse_number(row[2]),
                "gpu_memory_total_mb": parse_number(row[3]),
            })
    except (OSError, subprocess.SubprocessError) as exc:
        errors.append(f"GPU query failed: {exc}")

    try:
        result = subprocess.run(
            [nvidia_smi, "--query-compute-apps=pid,used_memory",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=True,
        )
        for row in csv.reader(result.stdout.splitlines()):
            if len(row) < 2:
                continue
            try:
                pid = int(row[0].strip())
            except ValueError:
                continue
            process_memory[pid] = parse_number(row[1])
    except (OSError, subprocess.SubprocessError) as exc:
        errors.append(f"Per-process GPU memory unavailable: {exc}")
    return gpu_rows, process_memory, errors


def percentile(values, pct):
    """Nearest-rank percentile (same convention as the per-window p95)."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(pct / 100.0 * len(ordered)) - 1)]


def read_latency_samples(path):
    by_count = defaultdict(lambda: defaultdict(list))
    if not path.exists():
        return by_count
    with path.open("r", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                by_count[int(row["poi_count"])][row["metric"]].append(float(row["value_ms"]))
            except (KeyError, TypeError, ValueError):
                continue
    return by_count


def write_summary(run_dir):
    tracking_path = run_dir / TRACKING_CSV
    resources_path = run_dir / "resources.csv"
    gpu_path = run_dir / "gpu.csv"

    tracking_by_count = defaultdict(list)
    if tracking_path.exists():
        with tracking_path.open("r", newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                try:
                    count = int(row["poi_count"])
                    loops = max(1, int(row["loop_count"]))
                    duration = max(0.001, float(row["window_seconds"]))
                    tracking_by_count[count].append({
                        "loops": loops,
                        "duration": duration,
                        "mean_loop_ms": float(row["mean_loop_ms"]),
                    })
                except (KeyError, TypeError, ValueError):
                    continue

    # Combine each process snapshot into one client/server total per sample.
    resource_samples = defaultdict(lambda: {"cpu": 0.0, "rss": 0.0, "cpu_present": False})
    if resources_path.exists():
        with resources_path.open("r", newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                try:
                    count = int(row["poi_count"])
                    key = (row["timestamp_local"], count, row["role"])
                except (KeyError, TypeError, ValueError):
                    continue
                sample = resource_samples[key]
                cpu = parse_number(row.get("cpu_pct_host", ""))
                rss = parse_number(row.get("rss_mb", ""))
                if cpu is not None:
                    sample["cpu"] += cpu
                    sample["cpu_present"] = True
                if rss is not None:
                    sample["rss"] += rss

    resource_by_count = defaultdict(lambda: defaultdict(list))
    for (_, count, role), sample in resource_samples.items():
        if sample["cpu_present"]:
            resource_by_count[count][role].append(sample)

    gpu_by_count = defaultdict(lambda: defaultdict(list))
    if gpu_path.exists():
        with gpu_path.open("r", newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                try:
                    count = int(row["poi_count"])
                except (KeyError, TypeError, ValueError):
                    continue
                gpu_by_count[count][row.get("host_role") or "client"].append(row)

    latency_by_count = read_latency_samples(run_dir / LATENCY_SAMPLES_CSV)

    poi_counts = sorted(set(tracking_by_count) | set(resource_by_count) | set(gpu_by_count)
                        | set(latency_by_count))
    fields = [
        "poi_count", "tracking_windows", "mean_loop_ms",
        "client_cpu_avg_host_pct", "client_cpu_peak_host_pct",
        "client_ram_avg_mb", "client_ram_peak_mb",
        "server_cpu_avg_host_pct", "server_cpu_peak_host_pct",
        "server_ram_avg_mb", "server_ram_peak_mb", "gpu_util_avg_pct",
        "gpu_util_peak_pct", "gpu_memory_avg_mb", "gpu_memory_peak_mb",
        "gpu_memory_peak_pct", "server_gpu_util_avg_pct", "server_gpu_util_peak_pct",
        "server_gpu_memory_avg_mb", "server_gpu_memory_peak_mb", "server_gpu_memory_peak_pct",
    ]
    for metric in LATENCY_METRICS:
        fields += [f"{metric}_samples", f"{metric}_mean_ms", f"{metric}_p50_ms", f"{metric}_p95_ms"]
    summary_path = run_dir / "summary_by_poi.csv"
    with summary_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for count in poi_counts:
            tracking = tracking_by_count[count]
            total_loops = sum(item["loops"] for item in tracking)
            row = {
                "poi_count": count,
                "tracking_windows": len(tracking),
                "mean_loop_ms": round(sum(x["mean_loop_ms"] * x["loops"] for x in tracking) / total_loops, 3) if tracking else "",
            }
            for role in ("client", "server"):
                samples = resource_by_count[count][role]
                cpus = [x["cpu"] for x in samples]
                rss_values = [x["rss"] for x in samples]
                row[f"{role}_cpu_avg_host_pct"] = round(statistics.fmean(cpus), 3) if cpus else ""
                row[f"{role}_cpu_peak_host_pct"] = round(max(cpus), 3) if cpus else ""
                row[f"{role}_ram_avg_mb"] = round(statistics.fmean(rss_values), 1) if rss_values else ""
                row[f"{role}_ram_peak_mb"] = round(max(rss_values), 1) if rss_values else ""
            gpu_rows = gpu_by_count[count]["client"]
            util = [parse_number(x.get("gpu_util_pct", "")) for x in gpu_rows]
            util = [x for x in util if x is not None]
            used = [parse_number(x.get("gpu_memory_used_mb", "")) for x in gpu_rows]
            used = [x for x in used if x is not None]
            memory_pct = [parse_number(x.get("gpu_memory_pct", "")) for x in gpu_rows]
            memory_pct = [x for x in memory_pct if x is not None]
            row["gpu_util_avg_pct"] = round(statistics.fmean(util), 3) if util else ""
            row["gpu_util_peak_pct"] = round(max(util), 3) if util else ""
            row["gpu_memory_avg_mb"] = round(statistics.fmean(used), 1) if used else ""
            row["gpu_memory_peak_mb"] = round(max(used), 1) if used else ""
            row["gpu_memory_peak_pct"] = round(max(memory_pct), 2) if memory_pct else ""
            server_gpu_rows = gpu_by_count[count]["server"]
            server_util = [parse_number(x.get("gpu_util_pct", "")) for x in server_gpu_rows]
            server_util = [x for x in server_util if x is not None]
            server_used = [parse_number(x.get("gpu_memory_used_mb", "")) for x in server_gpu_rows]
            server_used = [x for x in server_used if x is not None]
            server_pct = [parse_number(x.get("gpu_memory_pct", "")) for x in server_gpu_rows]
            server_pct = [x for x in server_pct if x is not None]
            row["server_gpu_util_avg_pct"] = round(statistics.fmean(server_util), 3) if server_util else ""
            row["server_gpu_util_peak_pct"] = round(max(server_util), 3) if server_util else ""
            row["server_gpu_memory_avg_mb"] = round(statistics.fmean(server_used), 1) if server_used else ""
            row["server_gpu_memory_peak_mb"] = round(max(server_used), 1) if server_used else ""
            row["server_gpu_memory_peak_pct"] = round(max(server_pct), 2) if server_pct else ""
            for metric in LATENCY_METRICS:
                values = latency_by_count[count][metric]
                row[f"{metric}_samples"] = len(values)
                row[f"{metric}_mean_ms"] = round(statistics.fmean(values), 4) if values else ""
                row[f"{metric}_p50_ms"] = round(percentile(values, 50), 4) if values else ""
                row[f"{metric}_p95_ms"] = round(percentile(values, 95), 4) if values else ""
            writer.writerow(row)
    return summary_path


def main():
    parser = argparse.ArgumentParser(description="Measure the client/server as manually selected POIs increase.")
    parser.add_argument("--sample-seconds", type=float, default=1.0, help="Resource sampling interval (default: 1 second).")
    parser.add_argument("--server-host", default="127.0.0.1", help="Server address used for the local port readiness check.")
    parser.add_argument("--server-port", type=int, default=5555, help="ZeroMQ server port used for readiness check.")
    parser.add_argument("--server-ssh", help="SSH destination for a server on another node, e.g. user@10.0.0.12.")
    parser.add_argument("--server-agent-path", help="Absolute path to Performance/server_resource_agent.py on the server node.")
    parser.add_argument("--server-python", default="python", help="Python command on the server node (default: python).")
    parser.add_argument("--server-shell", choices=("posix", "windows"), default="posix",
                        help="Remote command shell used by SSH (default: posix).")
    parser.add_argument("--run-name", help="Optional name for this output folder.")
    args = parser.parse_args()
    if args.sample_seconds <= 0:
        parser.error("--sample-seconds must be greater than zero")
    if args.server_ssh and not args.server_agent_path:
        parser.error("--server-agent-path is required with --server-ssh")

    # Accept either an in-repo env (REPO_ROOT/venv-client) or a conda env named
    # venv-client stored elsewhere (e.g. under a custom envs_dirs such as C:\conda_envs).
    active_env = Path(sys.prefix).resolve()
    if (REPO_ROOT / "venv-client").exists():
        client_env = (REPO_ROOT / "venv-client").resolve()
    elif active_env.name.lower() == "venv-client":
        client_env = active_env
    else:
        client_env = (REPO_ROOT / "venv-client").resolve()
    if (REPO_ROOT / "venv-server").exists():
        server_env = (REPO_ROOT / "venv-server").resolve()
    else:
        server_env = (client_env.parent / "venv-server").resolve()
    executable = Path(sys.executable).resolve()
    if not str(executable).lower().startswith(str(client_env).lower() + os.sep):
        raise SystemExit(
            "Activate venv-client first, then run this script with its python.exe."
        )

    run_name = args.run_name or datetime.now().astimezone().strftime("run_%Y%m%d_%H%M%S")
    run_name = Path(run_name).name
    run_dir = REPO_ROOT / "Performance" / "saturation_runs" / run_name
    run_dir.mkdir(parents=True, exist_ok=False)

    try:
        with socket.create_connection((args.server_host, args.server_port), timeout=1):
            print(f"[SATURATION] Server reachable at {args.server_host}:{args.server_port}")
    except OSError:
        print(f"[SATURATION] WARNING: cannot connect to {args.server_host}:{args.server_port}; start server.py first.")

    server_pid = None if args.server_ssh else find_server_root(REPO_ROOT)
    if args.server_ssh:
        print(f"[SATURATION] Server process/GPU metrics will be streamed over SSH from {args.server_ssh}.")
    elif server_pid is None:
        print("[SATURATION] WARNING: server PID not found; server CPU/RAM may be missing from this run.")
    else:
        print(f"[SATURATION] Monitoring server process tree rooted at PID {server_pid}")

    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        print("[SATURATION] WARNING: nvidia-smi not found; GPU CSV will be empty.")

    env = os.environ.copy()
    env["CSA_PT_SATURATION_DIR"] = str(run_dir)
    client = subprocess.Popen([sys.executable, str(REPO_ROOT / "main.py")], cwd=REPO_ROOT, env=env)
    print(f"[SATURATION] Run folder: {run_dir}")
    print("[SATURATION] Select POIs in the client. Close the client window to finish and summarize.")

    resources_path = run_dir / "resources.csv"
    gpu_path = run_dir / "gpu.csv"
    resource_fields = RESOURCE_FIELDS
    gpu_fields = GPU_FIELDS
    process_cache = {}
    warned_gpu = False
    host_cpus = max(1, psutil.cpu_count(logical=True) or 1)
    remote_ssh = None
    remote_thread = None
    remote_rows = []
    remote_errors = []
    remote_ready = threading.Event()
    if args.server_ssh:
        ssh = shutil.which("ssh")
        if not ssh:
            client.terminate()
            raise SystemExit("OpenSSH client 'ssh' was not found on the client node.")
        remote_args = [args.server_python, "-u", args.server_agent_path,
                       "--sample-seconds", str(args.sample_seconds)]
        remote_command = (subprocess.list2cmdline(remote_args) if args.server_shell == "windows"
                          else " ".join(shlex.quote(arg) for arg in remote_args))
        remote_ssh = subprocess.Popen(
            [ssh, "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", args.server_ssh, remote_command],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        remote_thread = threading.Thread(
            target=collect_remote_rows,
            args=(remote_ssh, run_dir, remote_rows, remote_errors, remote_ready),
            daemon=True,
        )
        remote_thread.start()
        if not remote_ready.wait(timeout=20):
            remote_ssh.terminate()
            client.terminate()
            raise SystemExit("Remote sampler did not start. Check SSH access, server agent path, and server Python.")
        print("[SATURATION] Remote server sampler connected.")

    try:
        with resources_path.open("w", newline="", encoding="utf-8") as resources_file, \
                gpu_path.open("w", newline="", encoding="utf-8") as gpu_file:
            resources_writer = csv.DictWriter(resources_file, fieldnames=resource_fields)
            gpu_writer = csv.DictWriter(gpu_file, fieldnames=gpu_fields)
            resources_writer.writeheader()
            gpu_writer.writeheader()
            resources_file.flush()
            gpu_file.flush()

            while client.poll() is None:
                timestamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
                poi_count = latest_poi_count(run_dir / TRACKING_CSV)
                gpu_rows, gpu_process_memory, errors = query_nvidia_smi(nvidia_smi) if nvidia_smi else ([], {}, [])
                if errors and not warned_gpu:
                    print("[SATURATION] WARNING: " + "; ".join(errors))
                    warned_gpu = True

                seen = set()
                for role, processes in process_groups(
                        client.pid, server_pid, server_env, include_server=not bool(args.server_ssh)).items():
                    for proc in processes.values():
                        try:
                            pid = proc.pid
                            key = (pid, proc.create_time())
                            seen.add(key)
                            cached = process_cache.get(key)
                            if cached is None:
                                cached = psutil.Process(pid)
                                cached.cpu_percent(interval=None)
                                process_cache[key] = cached
                                cpu_one_core = None
                            else:
                                cpu_one_core = cached.cpu_percent(interval=None)
                            try:
                                rss_mb = cached.memory_info().rss / (1024 * 1024)
                                process_name = cached.name()
                                parent_pid = cached.ppid()
                                executable_path = cached.exe()
                            except (psutil.NoSuchProcess, psutil.AccessDenied):
                                rss_mb = None
                                process_name = ""
                                parent_pid = ""
                                executable_path = ""
                            resources_writer.writerow({
                                "timestamp_local": timestamp,
                                "poi_count": poi_count,
                                "role": role,
                                "pid": pid,
                                "parent_pid": parent_pid,
                                "process_name": process_name,
                                "executable": executable_path,
                                "cpu_pct_one_core": round(cpu_one_core, 3) if cpu_one_core is not None else "",
                                "cpu_pct_host": round(cpu_one_core / host_cpus, 3) if cpu_one_core is not None else "",
                                "rss_mb": round(rss_mb, 1) if rss_mb is not None else "",
                                "gpu_memory_mb": gpu_process_memory.get(pid, ""),
                            })
                        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                            continue
                process_cache = {key: value for key, value in process_cache.items() if key in seen}

                for gpu in gpu_rows:
                    used = gpu["gpu_memory_used_mb"]
                    total = gpu["gpu_memory_total_mb"]
                    gpu_writer.writerow({
                        "timestamp_local": timestamp,
                        "poi_count": poi_count,
                        "host_role": "client",
                        **gpu,
                        "gpu_memory_pct": round(used * 100.0 / total, 3) if used is not None and total else "",
                    })
                resources_file.flush()
                gpu_file.flush()

                # Do not catch up with rapid samples after a slow nvidia-smi
                # call; doing so makes process CPU deltas collapse to zero.
                time.sleep(args.sample_seconds)
    except KeyboardInterrupt:
        print("\n[SATURATION] Stopping client and ending capture.")
        if client.poll() is None:
            try:
                for child in psutil.Process(client.pid).children(recursive=True):
                    child.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            client.terminate()
    finally:
        if client.poll() is None:
            try:
                client.wait(timeout=10)
            except subprocess.TimeoutExpired:
                client.kill()
                client.wait()
        if remote_ssh is not None:
            try:
                if remote_ssh.poll() is None and remote_ssh.stdin:
                    remote_ssh.stdin.write("STOP\n")
                    remote_ssh.stdin.flush()
                    remote_ssh.stdin.close()
                remote_ssh.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                remote_ssh.terminate()
            if remote_thread is not None:
                remote_thread.join(timeout=10)

    if remote_rows:
        with (run_dir / "resources.csv").open("a", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=resource_fields, extrasaction="ignore")
            writer.writerows(row for kind, row in remote_rows if kind == "resource")
        with (run_dir / "gpu.csv").open("a", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=gpu_fields, extrasaction="ignore")
            writer.writerows(row for kind, row in remote_rows if kind == "gpu")
    for error in remote_errors:
        print("[SATURATION] Remote sampler: " + error)

    summary_path = write_summary(run_dir)
    print(f"[SATURATION] Summary: {summary_path}")
    print(f"[SATURATION] Tracking: {run_dir / TRACKING_CSV}")
    print(f"[SATURATION] Per-process resources: {resources_path}")
    print(f"[SATURATION] GPU metrics: {gpu_path}")
    print(f"[SATURATION] Latency samples: {run_dir / LATENCY_SAMPLES_CSV}")


if __name__ == "__main__":
    main()
