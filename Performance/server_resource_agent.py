"""Stream server-node process and NVIDIA metrics as JSON Lines over stdout."""

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil


def server_processes():
    roots = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            if any(Path(arg).name.lower() == "server.py" for arg in (proc.info.get("cmdline") or [])):
                roots.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    found = {}
    for root in roots:
        try:
            found[root.pid] = root
            found.update({child.pid: child for child in root.children(recursive=True)})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


def gpu_data(executable):
    if not executable:
        return [], {}
    gpus, process_memory = [], {}
    try:
        result = subprocess.run(
            [executable, "--query-gpu=index,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=True,
        )
        for row in csv.reader(result.stdout.splitlines()):
            if len(row) >= 4:
                try:
                    gpus.append({"gpu_index": row[0].strip(), "gpu_util_pct": float(row[1]),
                                 "gpu_memory_used_mb": float(row[2]),
                                 "gpu_memory_total_mb": float(row[3])})
                except ValueError:
                    pass
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        result = subprocess.run(
            [executable, "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=True,
        )
        for row in csv.reader(result.stdout.splitlines()):
            try:
                process_memory[int(row[0].strip())] = float(row[1].strip())
            except (ValueError, IndexError):
                continue
    except (OSError, subprocess.SubprocessError):
        pass
    return gpus, process_memory


def emit(row):
    print(json.dumps(row, separators=(",", ":")), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-seconds", type=float, default=1.0)
    args = parser.parse_args()
    if args.sample_seconds <= 0:
        parser.error("--sample-seconds must be greater than zero")

    stopped = threading.Event()

    def wait_for_stop():
        try:
            sys.stdin.readline()
        finally:
            stopped.set()

    threading.Thread(target=wait_for_stop, daemon=True).start()
    nvidia_smi = shutil.which("nvidia-smi")
    host_cpus = max(1, psutil.cpu_count(logical=True) or 1)
    cache = {}
    emit({"type": "status", "message": "ready"})
    while not stopped.is_set():
        timestamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
        processes = server_processes()
        seen = set()
        _, gpu_process_memory = gpu_data(nvidia_smi)
        for pid, proc in processes.items():
            try:
                created = proc.create_time()
                key = (pid, created)
                seen.add(key)
                sample_proc = cache.get(key)
                if sample_proc is None:
                    sample_proc = psutil.Process(pid)
                    sample_proc.cpu_percent(interval=None)
                    cache[key] = sample_proc
                    cpu_one_core = None
                else:
                    cpu_one_core = sample_proc.cpu_percent(interval=None)
                try:
                    row = {
                        "type": "resource", "timestamp_local": timestamp, "pid": pid,
                        "parent_pid": sample_proc.ppid(), "process_name": sample_proc.name(),
                        "executable": sample_proc.exe(),
                        "cpu_pct_one_core": round(cpu_one_core, 3) if cpu_one_core is not None else "",
                        "cpu_pct_host": round(cpu_one_core / host_cpus, 3) if cpu_one_core is not None else "",
                        "rss_mb": round(sample_proc.memory_info().rss / (1024 * 1024), 1),
                        "gpu_memory_mb": gpu_process_memory.get(pid, ""),
                    }
                    emit(row)
                except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                    continue
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        cache = {key: proc for key, proc in cache.items() if key in seen}
        gpus, _ = gpu_data(nvidia_smi)
        for gpu in gpus:
            used, total = gpu["gpu_memory_used_mb"], gpu["gpu_memory_total_mb"]
            emit({"type": "gpu", "timestamp_local": timestamp, **gpu,
                  "gpu_memory_pct": round(used * 100.0 / total, 3) if total else ""})
        stopped.wait(args.sample_seconds)


if __name__ == "__main__":
    main()
