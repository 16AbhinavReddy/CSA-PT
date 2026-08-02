import cv2
import os
import re
import json
import numpy as np
import zmq
import msgpack
import argparse
from tqdm import tqdm
import msgpack_numpy as m
m.patch()
# =========================
# CONFIG
# =========================
OUTPUT_DIR = "outputs_custom"
os.makedirs(OUTPUT_DIR, exist_ok=True)

COMMANDS = [
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/0auto_converted.mp4", "gt": "./finaldatasetlabels/0.txt", "start": 4000, "end": 7000},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/1auto_converted.mp4", "gt": "./finaldatasetlabels/1.txt", "start": 14000, "end": 16000},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/2auto_converted.mp4", "gt": "./finaldatasetlabels/2.txt", "start": 15000, "end": 21000},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/3auto_converted.mp4", "gt": "./finaldatasetlabels/3.txt", "start": 22000, "end": 26084},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/4auto_converted.mp4", "gt": "./finaldatasetlabels/4.txt", "start": 21000, "end": 26400},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/5auto_converted.mp4", "gt": "./finaldatasetlabels/5.txt", "start": 15000, "end": 26500},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/6auto_converted.mp4", "gt": "./finaldatasetlabels/6.txt", "start": 11000, "end": 15000},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/7auto_converted.mp4", "gt": "./finaldatasetlabels/7.txt", "start": 6000, "end": 9000},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/8auto_converted.mp4", "gt": "./finaldatasetlabels/8.txt", "start": 8500, "end": 12000},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/9auto_converted.mp4", "gt": "./finaldatasetlabels/9.txt", "start": 1, "end": 3500},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/10auto_converted.mp4", "gt": "./finaldatasetlabels/10.txt", "start": 3000, "end": 5000},
    {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/11auto_converted.mp4", "gt": "./finaldatasetlabels/11.txt", "start": 1, "end": 2000}
]

SERVER_ADDRESS = "tcp://127.0.0.1:5555"

# =========================
# IOU
# =========================
def compute_iou(a, b):
    xA = max(a[0], b[0])
    yA = max(a[1], b[1])
    xB = min(a[2], b[2])
    yB = min(a[3], b[3])

    inter = max(0, xB - xA) * max(0, yB - yA)
    if inter == 0:
        return 0.0

    areaA = (a[2] - a[0]) * (a[3] - a[1])
    areaB = (b[2] - b[0]) * (b[3] - b[1])

    return inter / (areaA + areaB - inter + 1e-6)

# =========================
# LOAD GT
# =========================
def load_gt(gt_file):
    gt = {}
    with open(gt_file) as f:
        for line in f:
            m = re.search(r"ID:\s*(\w+).*BBOX:\s*\((.*?)\).*Frame No:\s*(\d+)", line)
            if not m:
                continue

            sid = m.group(1)
            bbox = list(map(int, m.group(2).split(",")))
            frame = int(m.group(3))

            gt.setdefault(sid, {})
            gt[sid][frame] = bbox
    return gt

# =========================
# ZMQ CLIENT
# =========================
class ZMQTrackerClient:
    def __init__(self, address):
        self.ctx = zmq.Context()
        self.sock = self.ctx.socket(zmq.DEALER)
        self.sock.connect(address)

    def send(self, payload):
        self.sock.send(msgpack.packb(payload, use_bin_type=True))
        resp = self.sock.recv()
        return json.loads(resp.decode())["main_data"]

    def close(self):
        self.sock.close()
        self.ctx.term()

# =========================
# ENCODE FRAME
# =========================
def encode_frame(frame):
    return {
        "height": int(frame.shape[0]),
        "width": int(frame.shape[1]),
        "channels": int(frame.shape[2]),
        "dtype": str(frame.dtype),
        "data": frame.tobytes(),
    }

# =========================
# TRACK ONE SUSPECT
# =========================
def track_suspect(video, sid, gt_frames, client, show=False):
    frames_sorted = sorted(gt_frames.keys())
    start = frames_sorted[0]
    end = frames_sorted[-1]

    cap = cv2.VideoCapture(video)

    # skip to start
    for _ in range(start):
        ret, _ = cap.read()
        if not ret:
            cap.release()
            return {}

    ret, frame = cap.read()
    if not ret:
        cap.release()
        return {}

    x1, y1, x2, y2 = gt_frames[start]

    # ================= INITIATE =================
    crop = frame[y1:y2, x1:x2]

    if crop.size == 0:
        print("❌ Empty crop")
        cap.release()
        return {}

    response = client.send({
        "mode": "INITIATE_TRACKING",
        "suspect_img_encoded": crop.copy(),
        "suspect_feat_img_encoded": []
    })

    if "suspect_id" not in response:
        print("INITIATE FAILED:", response)
        cap.release()
        return {}

    server_id = response["suspect_id"]

    preds = {}
    current_mode = "TRACKING"   # ✅ start in tracking

    # ================= LOOP =================
    for frame_id in tqdm(range(start, end + 1), desc=f"{sid}", leave=False):

        if frame_id != start:
            ret, frame = cap.read()
            if not ret:
                break

        batch = {
            "mode": current_mode,   # 🔥 dynamic mode
            "suspect_ids": [server_id],
            "camera_ids": [0],
            "frames": [encode_frame(frame)]
        }

        response = client.send(batch)
        # print(response)

        if str(server_id) in response:
            result = response[str(server_id)]

            # ================= HANDLE RESULT =================
            if "coords" in result:
                x1, y1, x2, y2 = map(int, result["coords"])
                preds[frame_id] = [x1, y1, x2, y2]

                # 🔥 if tracking successful → stay in TRACKING
                current_mode = "TRACKING"

                if show:
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (0,255,0), 2)
                    cv2.putText(frame, f"ID {sid}", (20,40),
                                cv2.FONT_HERSHEY_SIMPLEX, 1, (0,255,0), 2)

            elif "ReidStatus" in result:
                # 🔥 switch to REID
                current_mode = "REID"

        if show:
            cv2.imshow(f"{sid}", frame)
            if cv2.waitKey(1) & 0xFF == 27:
                break

    # ================= CLEAR =================
    client.send({
        "mode": "CLEAR",
        "suspect_ids": [],
        "camera_ids": []
    })

    cap.release()
    if show:
        cv2.destroyAllWindows()

    return preds

# =========================
# METRICS
# =========================
def compute_metrics(gt, preds):
    TP = FP = FN = 0
    tp_ious = []

    eval_frames = sorted(set(gt) | set(preds))

    for f in eval_frames:
        g = gt.get(f)
        p = preds.get(f)

        if g and p:
            iou = compute_iou(g, p)

            if iou >= 0.5:
                TP += 1
                tp_ious.append(iou)
            else:
                FP += 1
                # FN += 1

        elif g:
            FN += 1
        elif p:
            FP += 1

    precision = TP / (TP + FP + 1e-6)
    recall = TP / (TP + FN + 1e-6)
    f1 = 2 * precision * recall / (precision + recall + 1e-6)
    miou = np.mean(tp_ious) if tp_ious else 0.0

    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "iou": miou,
        "TP": TP,
        "FP": FP,
        "FN": FN
    }

# =========================
# MAIN
# =========================
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()

    client = ZMQTrackerClient(SERVER_ADDRESS)

    all_results = {}

    for vid_idx, cmd in enumerate(tqdm(COMMANDS, desc="Videos")):
        print(f"\n🚀 Video {vid_idx}")

        video = cmd["video"]
        gt = load_gt(cmd["gt"])

        video_results = {}

        for sid in tqdm(gt, desc="Suspects", leave=False):
            preds = track_suspect(video, sid, gt[sid], client, args.show)
            metrics = compute_metrics(gt[sid], preds)
            video_results[sid] = metrics

        all_results[f"video_{vid_idx}"] = video_results

    with open("results_custom_tracker.json", "w") as f:
        json.dump(all_results, f, indent=4)

    client.close()
    print("\n✅ DONE")

if __name__ == "__main__":
    main()