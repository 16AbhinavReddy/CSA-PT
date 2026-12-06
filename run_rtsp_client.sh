#!/usr/bin/env bash
# Start the local RTSP server (your 11 feeds as 44 streams, 30 fps) and the client in RTSP mode.
# The backend (server.py): see "server_addresses" in clientconfig.json. If those addresses are
# on this machine (127.0.0.1 / localhost) and nothing listens there yet, server.py is started
# here too (with $BACKEND_PYTHON), and its output goes to backend.log.
# When the client exits (window closed / Ctrl+C), everything this script started is stopped.
#
#   ./run_rtsp_client.sh            # normal network
#   ./run_rtsp_client_netsim.sh     # simulated network delays/loss + timestamps on every tile
#
#   PYTHON=/path/to/python ./run_rtsp_client.sh
#   BACKEND_PYTHON=/path/to/python ./run_rtsp_client.sh     # env with torch/ultralytics for server.py
#   STREAM_CONFIG=RTSPServer/streamconfig.json ./run_rtsp_client.sh     # test-pattern streams

set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-/c/conda_envs/csa_pt/python.exe}"
STREAM_CONFIG="${STREAM_CONFIG:-RTSPServer/streamconfig_feeds.json}"
NETSIM="${NETSIM:-0}"
BACKEND_PYTHON="${BACKEND_PYTHON:-/c/conda_envs/csa_pt_server/python.exe}"
BACKEND_WINPID=""
export PYTHONIOENCODING=utf-8

[ -x "$PYTHON" ] || command -v "$PYTHON" >/dev/null || { echo "python not found: $PYTHON (set PYTHON=...)"; exit 1; }

port_open() {   # port_open [port]
    "$PYTHON" -c "import socket,sys; s=socket.socket(); s.settimeout(0.5); sys.exit(s.connect_ex(('127.0.0.1', ${1:-8554})))"
}

stop_server() {
    if [ -n "$BACKEND_WINPID" ]; then
        echo "[run] stopping backend (server.py)"
        taskkill //PID "$BACKEND_WINPID" //T //F >/dev/null 2>&1 || true
    fi
    echo "[run] stopping RTSP server"
    (cd RTSPServer && "$PYTHON" rtsp_server.py --stop) || true
}

# A server we started earlier may be in the other mode: restart it in the mode asked for.
if [ -f RTSPServer/mediamtx.pid ]; then
    (cd RTSPServer && "$PYTHON" rtsp_server.py --stop) >/dev/null 2>&1 || true
fi
if port_open; then
    echo "[run] port 8554 is used by a server this script did not start - stop it first"
    exit 1
fi

server_args=(--config "../$STREAM_CONFIG" --detach)
if [ "$NETSIM" = 1 ]; then
    server_args+=(--netsim)
    # same client settings as clientconfig.json, plus capture-time/age overlay on every tile
    GEN=RTSPServer/clientconfig.netsim.generated.json
    "$PYTHON" -c "
import json
cfg = json.load(open('clientconfig.json'))
cfg['ShowTimestamps'] = True
json.dump(cfg, open('$GEN', 'w'), indent=2)"
    export CSA_PT_CONFIG="$GEN"
    echo "[run] NETWORK SIMULATION ON: delays / jitter / loss per camera (network_sim in $STREAM_CONFIG)"
fi

echo "[run] starting RTSP server ($STREAM_CONFIG); first run prepares the videos"
(cd RTSPServer && "$PYTHON" rtsp_server.py "${server_args[@]}") | grep -E "^\[(mediamtx|netsim)\]" || true
trap stop_server EXIT
trap 'exit 130' INT TERM
port_open || { echo "[run] RTSP server did not start; see RTSPServer/mediamtx.log"; exit 1; }

if [ "$NETSIM" = 1 ]; then
    "$PYTHON" - "$STREAM_CONFIG" <<'EOF'
import sys
sys.path.insert(0, "RTSPServer")
from rtsp_server import load_config
from netsim import impaired_streams
cfg = load_config(sys.argv[1]); cfg["network_sim"]["enabled"] = True
imp = {name: (prof_name, prof) for name, _, _, prof_name, prof in impaired_streams(cfg)}
from rtsp_server import stream_layout
print("[run] per camera (latency +/- jitter, loss):")
row = []
for i, (name, _, _) in enumerate(stream_layout(cfg)):
    if name in imp:
        p, d = imp[name]
        row.append(f"{name}={p}({d['latency_ms']}+/-{d['jitter_ms']}ms" + (f",{d['loss_pct']}%loss" if d.get('loss_pct') else "") + ")")
    else:
        row.append(f"{name}=clean")
    if len(row) == 3:
        print("   " + "   ".join(f"{x:<38}" for x in row)); row = []
if row:
    print("   " + "   ".join(f"{x:<38}" for x in row))
print("[run] each tile shows 'cap <capture time> age <ms>': age = how old the frame is when shown")
EOF
fi

# local backend: start server.py if the client is configured for this machine and it is not up
local_ports=$("$PYTHON" -c "
import json, os
from urllib.parse import urlparse
cfg = json.load(open(os.environ.get('CSA_PT_CONFIG', 'clientconfig.json')))
u = [urlparse(a.replace('tcp://', 'http://')) for a in cfg['server_addresses']['zeromq']]
print(' '.join(str(x.port) for x in u if x.hostname in ('127.0.0.1', 'localhost')))")
if [ -n "$local_ports" ]; then
    missing=""
    for p in $local_ports; do port_open "$p" || missing="$missing $p"; done
    if [ -z "$missing" ]; then
        echo "[run] backend already listening on port(s) $local_ports"
    else
        [ -x "$BACKEND_PYTHON" ] || { echo "[run] backend python not found: $BACKEND_PYTHON (set BACKEND_PYTHON=...)"; exit 1; }
        echo "[run] starting backend server.py on this machine (log: backend.log); loading models..."
        "$BACKEND_PYTHON" -u server.py > backend.log 2>&1 &
        BACKEND_WINPID=$(cat /proc/$!/winpid 2>/dev/null || echo "")
        for i in $(seq 1 120); do
            up=1; for p in $local_ports; do port_open "$p" || up=0; done
            [ "$up" = 1 ] && break
            kill -0 $! 2>/dev/null || { echo "[run] server.py exited; see backend.log"; tail -5 backend.log; exit 1; }
            sleep 1
        done
        [ "$up" = 1 ] || { echo "[run] backend did not open port(s) $local_ports in 120 s; see backend.log"; exit 1; }
        echo "[run] backend listening on port(s) $local_ports"
    fi
fi

mode=$("$PYTHON" -c "import json,os; print(json.load(open(os.environ.get('CSA_PT_CONFIG','clientconfig.json')))['ReaderMode'])")
[ "$mode" = "rtsp" ] || echo "[run] warning: ReaderMode is '$mode', not 'rtsp' (the client will read files)"

echo "[run] starting client (close the window or press Ctrl+C to stop)"
"$PYTHON" main.py
