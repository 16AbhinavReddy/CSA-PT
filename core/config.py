import json
import os


def load_config():
    # CSA_PT_CONFIG: optional path to another client config (used by run_rtsp_client_netsim.sh)
    with open(os.environ.get("CSA_PT_CONFIG", "clientconfig.json")) as f:
        return json.load(f)
