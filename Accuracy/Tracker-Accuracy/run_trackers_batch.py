import subprocess
import json
import os

TRACKERS = ["MIL", "KCF", "CSRT", "MOSSE", "BOOSTING", "TLD", "MEDIANFLOW"]

OUTPUT_DIR = "outputs"
os.makedirs(OUTPUT_DIR, exist_ok=True)

with open("commands.json") as f:
    commands = json.load(f)

for i, cmd_data in enumerate(commands):

    print(f"\n🚀 Running Video {i}")

    out_dir = os.path.join(OUTPUT_DIR, f"video_{i}")
    os.makedirs(out_dir, exist_ok=True)

    cmd = [
        "python",
        "tracker_accuracy.py",
        "--video", cmd_data["video"],
        "--gt", cmd_data["gt"],
        "--start_frame", str(cmd_data["start"]),
        "--end_frame", str(cmd_data["end"]),
        "--out_dir", out_dir,
        "--trackers"
    ] + TRACKERS

    subprocess.run(cmd)

print("\n✅ ALL VIDEOS COMPLETED")