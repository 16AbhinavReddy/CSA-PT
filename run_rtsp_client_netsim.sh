#!/usr/bin/env bash
# Same as run_rtsp_client.sh, but every stream goes through the network simulator
# (per-camera latency, jitter, delay spikes, stalls and packet loss from "network_sim" in
# RTSPServer/streamconfig_feeds.json) and every tile shows its frame's capture time and age,
# so the delays are visible on screen. Your clientconfig.json is not modified.
cd "$(dirname "$0")"
NETSIM=1 exec ./run_rtsp_client.sh "$@"
