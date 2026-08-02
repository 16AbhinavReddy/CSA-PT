# # # # import cv2
# # # # import os
# # # # import re
# # # # import json
# # # # import numpy as np
# # # # import argparse
# # # # from tqdm import tqdm
# # # # import requests
# # # # import base64
# # # # import pandas as pd

# # # # # =========================
# # # # # CONFIG
# # # # # =========================
# # # # OUTPUT_DIR = "outputs_custom"
# # # # os.makedirs(OUTPUT_DIR, exist_ok=True)

# # # # SERVER_URL = "http://127.0.0.1:5000/predict"

# # # # COMMANDS = [
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/0auto_converted.mp4", "gt": "./finaldatasetlabels/0.txt", "start": 4000, "end": 7000},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/1auto_converted.mp4", "gt": "./finaldatasetlabels/1.txt", "start": 14000, "end": 16000},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/2auto_converted.mp4", "gt": "./finaldatasetlabels/2.txt", "start": 15000, "end": 21000},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/3auto_converted.mp4", "gt": "./finaldatasetlabels/3.txt", "start": 22000, "end": 26084},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/4auto_converted.mp4", "gt": "./finaldatasetlabels/4.txt", "start": 21000, "end": 26400},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/5auto_converted.mp4", "gt": "./finaldatasetlabels/5.txt", "start": 15000, "end": 26500},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/6auto_converted.mp4", "gt": "./finaldatasetlabels/6.txt", "start": 11000, "end": 15000},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/7auto_converted.mp4", "gt": "./finaldatasetlabels/7.txt", "start": 6000, "end": 9000},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/8auto_converted.mp4", "gt": "./finaldatasetlabels/8.txt", "start": 8500, "end": 12000},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/9auto_converted.mp4", "gt": "./finaldatasetlabels/9.txt", "start": 1, "end": 3500},
# # # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/10auto_converted.mp4", "gt": "./finaldatasetlabels/10.txt", "start": 3000, "end": 5000},
# # # #     # {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/11auto_converted.mp4", "gt": "./finaldatasetlabels/11.txt", "start": 1, "end": 2000}
# # # # ]

# # # # # =========================
# # # # # IOU
# # # # # =========================
# # # # def compute_iou(a, b):
# # # #     xA = max(a[0], b[0])
# # # #     yA = max(a[1], b[1])
# # # #     xB = min(a[2], b[2])
# # # #     yB = min(a[3], b[3])

# # # #     inter = max(0, xB - xA) * max(0, yB - yA)
# # # #     if inter == 0:
# # # #         return 0.0

# # # #     areaA = (a[2] - a[0]) * (a[3] - a[1])
# # # #     areaB = (b[2] - b[0]) * (b[3] - b[1])

# # # #     return inter / (areaA + areaB - inter + 1e-6)

# # # # # =========================
# # # # # LOAD GT
# # # # # =========================
# # # # def load_gt(gt_file):
# # # #     gt = {}
# # # #     with open(gt_file) as f:
# # # #         for line in f:
# # # #             m = re.search(r"ID:\s*(\w+).*BBOX:\s*\((.*?)\).*Frame No:\s*(\d+)", line)
# # # #             if not m:
# # # #                 continue

# # # #             sid = m.group(1)
# # # #             bbox = list(map(int, m.group(2).split(",")))
# # # #             frame = int(m.group(3))

# # # #             gt.setdefault(sid, {})
# # # #             gt[sid][frame] = bbox
# # # #     return gt

# # # # # =========================
# # # # # ENCODE FRAME
# # # # # =========================
# # # # def encode_frame(frame):
# # # #     return base64.b64encode(cv2.imencode('.jpg', frame)[1]).decode()

# # # # # =========================
# # # # # TRACK ONE SUSPECT
# # # # # =========================
# # # # def track_suspect(video, sid, gt_frames, session, show=False):
# # # #     frames_sorted = sorted(gt_frames.keys())
# # # #     start = frames_sorted[0]
# # # #     end = frames_sorted[-1]

# # # #     cap = cv2.VideoCapture(video)

# # # #     # skip to start
# # # #     for _ in range(start):
# # # #         ret, _ = cap.read()
# # # #         if not ret:
# # # #             cap.release()
# # # #             return {}

# # # #     ret, frame = cap.read()
# # # #     if not ret:
# # # #         cap.release()
# # # #         return {}

# # # #     x1, y1, x2, y2 = gt_frames[start]

# # # #     crop = frame[y1:y2, x1:x2]
# # # #     if crop.size == 0:
# # # #         cap.release()
# # # #         return {}

# # # #     suspect_img_encoded = encode_frame(crop)
# # # #     suspect_feat_img_encoded = None

# # # #     preds = {}
# # # #     current_mode = "TRACKING"

# # # #     for frame_id in tqdm(range(start, end + 1), desc=f"{sid}", leave=False):

# # # #         if frame_id != start:
# # # #             ret, frame = cap.read()
# # # #             if not ret:
# # # #                 break

# # # #         encoded = encode_frame(frame)

# # # #         try:
# # # #             if current_mode == "TRACKING":
# # # #                 response = session.post(SERVER_URL, json={
# # # #                     "image": encoded,
# # # #                     "suspect_img": suspect_img_encoded,
# # # #                     "suspect_feat_img": suspect_feat_img_encoded
# # # #                 }, timeout=5)

# # # #             else:  # REID
# # # #                 response = session.post(SERVER_URL, json={
# # # #                     "image_data": {"0": encoded},
# # # #                     "suspect_img": suspect_img_encoded,
# # # #                     "suspect_feat_img": suspect_feat_img_encoded
# # # #                 }, timeout=5)

# # # #             json_data = response.json()

# # # #         except Exception as e:
# # # #             print("Request failed:", e)
# # # #             current_mode = "REID"
# # # #             continue

# # # #         # ================= HANDLE RESPONSE =================
# # # #         if "ReidStatus" in json_data:
# # # #             current_mode = "REID"

# # # #         else:
# # # #             try:
# # # #                 arr = pd.DataFrame(json_data).T.values
# # # #                 x1, y1, x2, y2 = map(int, arr[0])
# # # #                 preds[frame_id] = [x1, y1, x2, y2]
# # # #                 current_mode = "TRACKING"

# # # #                 if show:
# # # #                     cv2.rectangle(frame, (x1, y1), (x2, y2), (0,255,0), 2)

# # # #             except Exception as e:
# # # #                 current_mode = "REID"

# # # #         if show:
# # # #             cv2.imshow(f"{sid}", frame)
# # # #             if cv2.waitKey(1) & 0xFF == 27:
# # # #                 break

# # # #     cap.release()
# # # #     if show:
# # # #         cv2.destroyAllWindows()

# # # #     return preds

# # # # # =========================
# # # # # METRICS
# # # # # =========================
# # # # def compute_metrics(gt, preds):
# # # #     TP = FP = FN = 0
# # # #     tp_ious = []

# # # #     eval_frames = sorted(set(gt) | set(preds))

# # # #     for f in eval_frames:
# # # #         g = gt.get(f)
# # # #         p = preds.get(f)

# # # #         if g and p:
# # # #             iou = compute_iou(g, p)

# # # #             if iou >= 0.5:
# # # #                 TP += 1
# # # #                 tp_ious.append(iou)
# # # #             else:
# # # #                 FP += 1

# # # #         elif g:
# # # #             FN += 1
# # # #         elif p:
# # # #             FP += 1

# # # #     precision = TP / (TP + FP + 1e-6)
# # # #     recall = TP / (TP + FN + 1e-6)
# # # #     f1 = 2 * precision * recall / (precision + recall + 1e-6)
# # # #     miou = np.mean(tp_ious) if tp_ious else 0.0

# # # #     return {
# # # #         "precision": precision,
# # # #         "recall": recall,
# # # #         "f1": f1,
# # # #         "iou": miou,
# # # #         "TP": TP,
# # # #         "FP": FP,
# # # #         "FN": FN
# # # #     }

# # # # # =========================
# # # # # MAIN
# # # # # =========================
# # # # def main():
# # # #     parser = argparse.ArgumentParser()
# # # #     parser.add_argument("--show", action="store_true")
# # # #     args = parser.parse_args()

# # # #     session = requests.Session()  # 🔥 important

# # # #     all_results = {}

# # # #     for vid_idx, cmd in enumerate(tqdm(COMMANDS, desc="Videos")):
# # # #         video = cmd["video"]
# # # #         gt = load_gt(cmd["gt"])

# # # #         video_results = {}

# # # #         for sid in tqdm(gt, desc="Suspects", leave=False):
# # # #             preds = track_suspect(video, sid, gt[sid], session, args.show)
# # # #             metrics = compute_metrics(gt[sid], preds)
# # # #             video_results[sid] = metrics

# # # #         all_results[f"video_{vid_idx}"] = video_results

# # # #     with open("results_custom_tracker.json", "w") as f:
# # # #         json.dump(all_results, f, indent=4)

# # # #     print("\n✅ DONE")

# # # # if __name__ == "__main__":
# # # #     main()


# # # import cv2
# # # import os
# # # import re
# # # import json
# # # import numpy as np
# # # import argparse
# # # from tqdm import tqdm
# # # import requests
# # # import base64
# # # import pandas as pd

# # # # =========================
# # # # CONFIG
# # # # =========================
# # # OUTPUT_DIR = "outputs_custom"
# # # os.makedirs(OUTPUT_DIR, exist_ok=True)

# # # SERVER_URL = "http://127.0.0.1:5000/predict"

# # # COMMANDS = [
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/0auto_converted.mp4", "gt": "./finaldatasetlabels/0.txt", "start": 4000, "end": 7000},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/1auto_converted.mp4", "gt": "./finaldatasetlabels/1.txt", "start": 14000, "end": 16000},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/2auto_converted.mp4", "gt": "./finaldatasetlabels/2.txt", "start": 15000, "end": 21000},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/3auto_converted.mp4", "gt": "./finaldatasetlabels/3.txt", "start": 22000, "end": 26084},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/4auto_converted.mp4", "gt": "./finaldatasetlabels/4.txt", "start": 21000, "end": 26400},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/5auto_converted.mp4", "gt": "./finaldatasetlabels/5.txt", "start": 15000, "end": 26500},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/6auto_converted.mp4", "gt": "./finaldatasetlabels/6.txt", "start": 11000, "end": 15000},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/7auto_converted.mp4", "gt": "./finaldatasetlabels/7.txt", "start": 6000, "end": 9000},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/8auto_converted.mp4", "gt": "./finaldatasetlabels/8.txt", "start": 8500, "end": 12000},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/9auto_converted.mp4", "gt": "./finaldatasetlabels/9.txt", "start": 1, "end": 3500},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/10auto_converted.mp4", "gt": "./finaldatasetlabels/10.txt", "start": 3000, "end": 5000},
# # #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/11auto_converted.mp4", "gt": "./finaldatasetlabels/11.txt", "start": 1, "end": 2000}
# # # ]

# # # # =========================
# # # # WAIT FOR SERVER RESTART
# # # # =========================
# # # def wait_for_server_restart():
# # #     while True:
# # #         ans = input("\n⚠️ Have you restarted the server? (yes/no): ").strip().lower()
# # #         if ans == "yes":
# # #             print("✅ Continuing...\n")
# # #             break
# # #         else:
# # #             print("⛔ Please restart the server before continuing.")

# # # # =========================
# # # # IOU
# # # # =========================
# # # def compute_iou(a, b):
# # #     xA = max(a[0], b[0])
# # #     yA = max(a[1], b[1])
# # #     xB = min(a[2], b[2])
# # #     yB = min(a[3], b[3])

# # #     inter = max(0, xB - xA) * max(0, yB - yA)
# # #     if inter == 0:
# # #         return 0.0

# # #     areaA = (a[2] - a[0]) * (a[3] - a[1])
# # #     areaB = (b[2] - b[0]) * (b[3] - b[1])

# # #     return inter / (areaA + areaB - inter + 1e-6)

# # # # =========================
# # # # LOAD GT
# # # # =========================
# # # def load_gt(gt_file):
# # #     gt = {}
# # #     with open(gt_file) as f:
# # #         for line in f:
# # #             m = re.search(r"ID:\s*(\w+).*BBOX:\s*\((.*?)\).*Frame No:\s*(\d+)", line)
# # #             if not m:
# # #                 continue

# # #             sid = m.group(1)
# # #             bbox = list(map(int, m.group(2).split(",")))
# # #             frame = int(m.group(3))

# # #             gt.setdefault(sid, {})
# # #             gt[sid][frame] = bbox
# # #     return gt

# # # # =========================
# # # # ENCODE FRAME
# # # # =========================
# # # def encode_frame(frame):
# # #     return base64.b64encode(cv2.imencode('.jpg', frame)[1]).decode()

# # # # =========================
# # # # TRACK ONE SUSPECT
# # # # =========================
# # # def track_suspect(video, sid, gt_frames, session, show=False):
# # #     frames_sorted = sorted(gt_frames.keys())
# # #     start = frames_sorted[0]
# # #     end = frames_sorted[-1]

# # #     cap = cv2.VideoCapture(video)

# # #     # skip to start
# # #     for _ in range(start):
# # #         ret, _ = cap.read()
# # #         if not ret:
# # #             cap.release()
# # #             return {}

# # #     ret, frame = cap.read()
# # #     if not ret:
# # #         cap.release()
# # #         return {}

# # #     x1, y1, x2, y2 = gt_frames[start]

# # #     crop = frame[y1:y2, x1:x2]
# # #     if crop.size == 0:
# # #         cap.release()
# # #         return {}

# # #     suspect_img_encoded = encode_frame(crop)
# # #     suspect_feat_img_encoded = None

# # #     preds = {}
# # #     current_mode = "TRACKING"

# # #     for frame_id in tqdm(range(start, end + 1), desc=f"{sid}", leave=False):

# # #         if frame_id != start:
# # #             ret, frame = cap.read()
# # #             if not ret:
# # #                 break

# # #         encoded = encode_frame(frame)

# # #         try:
# # #             if current_mode == "TRACKING":
# # #                 response = session.post(SERVER_URL, json={
# # #                     "image": encoded,
# # #                     "suspect_img": suspect_img_encoded,
# # #                     "suspect_feat_img": suspect_feat_img_encoded
# # #                 }, timeout=5)

# # #             else:  # REID
# # #                 response = session.post(SERVER_URL, json={
# # #                     "image_data": {"0": encoded},
# # #                     "suspect_img": suspect_img_encoded,
# # #                     "suspect_feat_img": suspect_feat_img_encoded
# # #                 }, timeout=5)

# # #             json_data = response.json()

# # #         except Exception as e:
# # #             print("Request failed:", e)
# # #             current_mode = "REID"
# # #             continue

# # #         # ================= HANDLE RESPONSE =================
# # #         if "ReidStatus" in json_data:
# # #             current_mode = "REID"

# # #         else:
# # #             try:
# # #                 arr = pd.DataFrame(json_data).T.values
# # #                 x1, y1, x2, y2 = map(int, arr[0])
# # #                 preds[frame_id] = [x1, y1, x2, y2]
# # #                 current_mode = "TRACKING"

# # #                 if show:
# # #                     cv2.rectangle(frame, (x1, y1), (x2, y2), (0,255,0), 2)

# # #             except Exception as e:
# # #                 current_mode = "REID"

# # #         if show:
# # #             cv2.imshow(f"{sid}", frame)
# # #             if cv2.waitKey(1) & 0xFF == 27:
# # #                 break

# # #     cap.release()
# # #     if show:
# # #         cv2.destroyAllWindows()

# # #     return preds

# # # # =========================
# # # # METRICS
# # # # =========================
# # # def compute_metrics(gt, preds):
# # #     TP = FP = FN = 0
# # #     tp_ious = []

# # #     eval_frames = sorted(set(gt) | set(preds))

# # #     for f in eval_frames:
# # #         g = gt.get(f)
# # #         p = preds.get(f)

# # #         if g and p:
# # #             iou = compute_iou(g, p)

# # #             if iou >= 0.5:
# # #                 TP += 1
# # #                 tp_ious.append(iou)
# # #             else:
# # #                 FP += 1

# # #         elif g:
# # #             FN += 1
# # #         elif p:
# # #             FP += 1

# # #     precision = TP / (TP + FP + 1e-6)
# # #     recall = TP / (TP + FN + 1e-6)
# # #     f1 = 2 * precision * recall / (precision + recall + 1e-6)
# # #     miou = np.mean(tp_ious) if tp_ious else 0.0

# # #     return {
# # #         "precision": precision,
# # #         "recall": recall,
# # #         "f1": f1,
# # #         "iou": miou,
# # #         "TP": TP,
# # #         "FP": FP,
# # #         "FN": FN
# # #     }

# # # # =========================
# # # # MAIN
# # # # =========================
# # # def main():
# # #     parser = argparse.ArgumentParser()
# # #     parser.add_argument("--show", action="store_true")
# # #     args = parser.parse_args()

# # #     session = requests.Session()

# # #     all_results = {}

# # #     for vid_idx, cmd in enumerate(tqdm(COMMANDS, desc="Videos")):
# # #         video = cmd["video"]
# # #         gt = load_gt(cmd["gt"])

# # #         video_results = {}

# # #         for sid in tqdm(gt, desc="Suspects", leave=False):
# # #             print(f"\n🚀 Processing Video: {video} | Suspect: {sid}")

# # #             preds = track_suspect(video, sid, gt[sid], session, args.show)
# # #             metrics = compute_metrics(gt[sid], preds)
# # #             video_results[sid] = metrics

# # #             # 🔴 WAIT AFTER EACH SUSPECT
# # #             wait_for_server_restart()

# # #         all_results[f"video_{vid_idx}"] = video_results

# # #     with open("results_custom_tracker.json", "w") as f:
# # #         json.dump(all_results, f, indent=4)

# # #     print("\n✅ DONE")

# # # if __name__ == "__main__":
# # #     main()


# # import cv2
# # import os
# # import re
# # import json
# # import numpy as np
# # import argparse
# # from tqdm import tqdm
# # import requests
# # import base64
# # import pandas as pd
# # import subprocess
# # import time
# # import signal

# # # =========================
# # # CONFIG
# # # =========================
# # OUTPUT_DIR = "outputs_custom"
# # os.makedirs(OUTPUT_DIR, exist_ok=True)

# # SERVER_URL = "http://127.0.0.1:5000/predict"
# # SERVER_HOST = "127.0.0.1"
# # SERVER_PORT = 5000

# # COMMANDS = [
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/0auto_converted.mp4", "gt": "./finaldatasetlabels/0.txt", "start": 4000, "end": 7000},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/1auto_converted.mp4", "gt": "./finaldatasetlabels/1.txt", "start": 14000, "end": 16000},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/2auto_converted.mp4", "gt": "./finaldatasetlabels/2.txt", "start": 15000, "end": 21000},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/3auto_converted.mp4", "gt": "./finaldatasetlabels/3.txt", "start": 22000, "end": 26084},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/4auto_converted.mp4", "gt": "./finaldatasetlabels/4.txt", "start": 21000, "end": 26400},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/5auto_converted.mp4", "gt": "./finaldatasetlabels/5.txt", "start": 15000, "end": 26500},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/6auto_converted.mp4", "gt": "./finaldatasetlabels/6.txt", "start": 11000, "end": 15000},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/7auto_converted.mp4", "gt": "./finaldatasetlabels/7.txt", "start": 6000, "end": 9000},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/8auto_converted.mp4", "gt": "./finaldatasetlabels/8.txt", "start": 8500, "end": 12000},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/9auto_converted.mp4", "gt": "./finaldatasetlabels/9.txt", "start": 1, "end": 3500},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/10auto_converted.mp4", "gt": "./finaldatasetlabels/10.txt", "start": 3000, "end": 5000},
# #     {"video": "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/11auto_converted.mp4", "gt": "./finaldatasetlabels/11.txt", "start": 1, "end": 2000}
# # ]

# # # =========================
# # # SERVER CONTROL
# # # =========================
# # def wait_until_server_ready(timeout=30):
# #     start = time.time()
# #     while time.time() - start < timeout:
# #         try:
# #             requests.get(f"http://{SERVER_HOST}:{SERVER_PORT}", timeout=1)
# #             return True
# #         except:
# #             time.sleep(0.5)
# #     raise RuntimeError("❌ Server did not start in time")


# # def start_server(server_script_path):
# #     print("🚀 Starting server...")

# #     if os.name == "nt":
# #         proc = subprocess.Popen(
# #             ["python", server_script_path],
# #             stdout=subprocess.DEVNULL,
# #             stderr=subprocess.DEVNULL
# #         )
# #     else:
# #         proc = subprocess.Popen(
# #             ["python", server_script_path],
# #             stdout=subprocess.DEVNULL,
# #             stderr=subprocess.DEVNULL,
# #             preexec_fn=os.setsid
# #         )

# #     wait_until_server_ready()
# #     print("✅ Server ready\n")
# #     return proc


# # def stop_server(proc):
# #     print("🛑 Stopping server...")

# #     try:
# #         if os.name == "nt":
# #             proc.terminate()
# #         else:
# #             os.killpg(os.getpgid(proc.pid), signal.SIGTERM)

# #         proc.wait(timeout=5)

# #     except Exception:
# #         print("⚠️ Force killing server...")
# #         proc.kill()

# #     print("✅ Server stopped\n")


# # # =========================
# # # IOU
# # # =========================
# # def compute_iou(a, b):
# #     xA = max(a[0], b[0])
# #     yA = max(a[1], b[1])
# #     xB = min(a[2], b[2])
# #     yB = min(a[3], b[3])

# #     inter = max(0, xB - xA) * max(0, yB - yA)
# #     if inter == 0:
# #         return 0.0

# #     areaA = (a[2] - a[0]) * (a[3] - a[1])
# #     areaB = (b[2] - b[0]) * (b[3] - b[1])

# #     return inter / (areaA + areaB - inter + 1e-6)


# # # =========================
# # # LOAD GT
# # # =========================
# # def load_gt(gt_file):
# #     gt = {}
# #     with open(gt_file) as f:
# #         for line in f:
# #             m = re.search(r"ID:\s*(\w+).*BBOX:\s*\((.*?)\).*Frame No:\s*(\d+)", line)
# #             if not m:
# #                 continue

# #             sid = m.group(1)
# #             bbox = list(map(int, m.group(2).split(",")))
# #             frame = int(m.group(3))

# #             gt.setdefault(sid, {})
# #             gt[sid][frame] = bbox
# #     return gt


# # # =========================
# # # ENCODE FRAME
# # # =========================
# # def encode_frame(frame):
# #     return base64.b64encode(cv2.imencode('.jpg', frame)[1]).decode()


# # # =========================
# # # TRACK ONE SUSPECT
# # # =========================
# # def track_suspect(video, sid, gt_frames, session, show=False):
# #     frames_sorted = sorted(gt_frames.keys())
# #     start = frames_sorted[0]
# #     end = frames_sorted[-1]

# #     cap = cv2.VideoCapture(video)

# #     for _ in range(start):
# #         ret, _ = cap.read()
# #         if not ret:
# #             cap.release()
# #             return {}

# #     ret, frame = cap.read()
# #     if not ret:
# #         cap.release()
# #         return {}

# #     x1, y1, x2, y2 = gt_frames[start]

# #     crop = frame[y1:y2, x1:x2]
# #     if crop.size == 0:
# #         cap.release()
# #         return {}

# #     suspect_img_encoded = encode_frame(crop)
# #     suspect_feat_img_encoded = None

# #     preds = {}
# #     current_mode = "TRACKING"

# #     for frame_id in tqdm(range(start, end + 1), desc=f"{sid}", leave=False):

# #         if frame_id != start:
# #             ret, frame = cap.read()
# #             if not ret:
# #                 break

# #         encoded = encode_frame(frame)

# #         try:
# #             if current_mode == "TRACKING":
# #                 response = session.post(SERVER_URL, json={
# #                     "image": encoded,
# #                     "suspect_img": suspect_img_encoded,
# #                     "suspect_feat_img": suspect_feat_img_encoded
# #                 }, timeout=5)
# #             else:
# #                 response = session.post(SERVER_URL, json={
# #                     "image_data": {"0": encoded},
# #                     "suspect_img": suspect_img_encoded,
# #                     "suspect_feat_img": suspect_feat_img_encoded
# #                 }, timeout=5)

# #             json_data = response.json()

# #         except Exception:
# #             current_mode = "REID"
# #             continue

# #         if "ReidStatus" in json_data:
# #             current_mode = "REID"
# #         else:
# #             try:
# #                 arr = pd.DataFrame(json_data).T.values
# #                 x1, y1, x2, y2 = map(int, arr[0])
# #                 preds[frame_id] = [x1, y1, x2, y2]
# #                 current_mode = "TRACKING"

# #                 if show:
# #                     cv2.rectangle(frame, (x1, y1), (x2, y2), (0,255,0), 2)

# #             except:
# #                 current_mode = "REID"

# #         if show:
# #             cv2.imshow(f"{sid}", frame)
# #             if cv2.waitKey(1) & 0xFF == 27:
# #                 break

# #     cap.release()
# #     if show:
# #         cv2.destroyAllWindows()

# #     return preds


# # # =========================
# # # METRICS
# # # =========================
# # def compute_metrics(gt, preds):
# #     TP = FP = FN = 0
# #     tp_ious = []

# #     eval_frames = sorted(set(gt) | set(preds))

# #     for f in eval_frames:
# #         g = gt.get(f)
# #         p = preds.get(f)

# #         if g and p:
# #             iou = compute_iou(g, p)

# #             if iou >= 0.5:
# #                 TP += 1
# #                 tp_ious.append(iou)
# #             else:
# #                 FP += 1

# #         elif g:
# #             FN += 1
# #         elif p:
# #             FP += 1

# #     precision = TP / (TP + FP + 1e-6)
# #     recall = TP / (TP + FN + 1e-6)
# #     f1 = 2 * precision * recall / (precision + recall + 1e-6)
# #     miou = np.mean(tp_ious) if tp_ious else 0.0

# #     return {
# #         "precision": precision,
# #         "recall": recall,
# #         "f1": f1,
# #         "iou": miou,
# #         "TP": TP,
# #         "FP": FP,
# #         "FN": FN
# #     }


# # # =========================
# # # MAIN
# # # =========================
# # def main():
# #     parser = argparse.ArgumentParser()
# #     parser.add_argument("--show", action="store_true")
# #     parser.add_argument("--server", type=str, required=True)
# #     args = parser.parse_args()

# #     session = requests.Session()
# #     all_results = {}
# #     server_proc = None

# #     try:
# #         for vid_idx, cmd in enumerate(tqdm(COMMANDS, desc="Videos")):
# #             video = cmd["video"]
# #             gt = load_gt(cmd["gt"])

# #             video_results = {}

# #             for sid in tqdm(gt, desc="Suspects", leave=False):

# #                 print(f"\n Processing Video: {video} | Suspect: {sid}")

# #                 if server_proc:
# #                     stop_server(server_proc)

# #                 server_proc = start_server(args.server)

# #                 preds = track_suspect(video, sid, gt[sid], session, args.show)
# #                 metrics = compute_metrics(gt[sid], preds)

# #                 video_results[sid] = metrics

# #             all_results[f"video_{vid_idx}"] = video_results

# #     finally:
# #         if server_proc:
# #             stop_server(server_proc)

# #     with open("results_custom_tracker.json", "w") as f:
# #         json.dump(all_results, f, indent=4)

# #     print("\n✅ DONE")


# # if __name__ == "__main__":
# #     main()

# import cv2
# import os
# import re
# import json
# import numpy as np
# import requests
# import base64
# import argparse
# from tqdm import tqdm
# from multiprocessing import Pool

# # =========================
# # CONFIG
# # =========================

# OUTPUT_DIR="outputs_custom"
# os.makedirs(OUTPUT_DIR,exist_ok=True)

# PORTS=[5000,5001,5002,5003,5004,5005]

# COMMANDS=[
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/0auto_converted.mp4","gt":"./finaldatasetlabels/0.txt","start":4000,"end":7000},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/1auto_converted.mp4","gt":"./finaldatasetlabels/1.txt","start":14000,"end":16000},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/2auto_converted.mp4","gt":"./finaldatasetlabels/2.txt","start":15000,"end":21000},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/3auto_converted.mp4","gt":"./finaldatasetlabels/3.txt","start":22000,"end":26084},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/4auto_converted.mp4","gt":"./finaldatasetlabels/4.txt","start":21000,"end":26400},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/5auto_converted.mp4","gt":"./finaldatasetlabels/5.txt","start":15000,"end":26500},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/6auto_converted.mp4","gt":"./finaldatasetlabels/6.txt","start":11000,"end":15000},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/7auto_converted.mp4","gt":"./finaldatasetlabels/7.txt","start":6000,"end":9000},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/8auto_converted.mp4","gt":"./finaldatasetlabels/8.txt","start":8500,"end":12000},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/9auto_converted.mp4","gt":"./finaldatasetlabels/9.txt","start":1,"end":3500},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/10auto_converted.mp4","gt":"./finaldatasetlabels/10.txt","start":3000,"end":5000},
#     {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/11auto_converted.mp4","gt":"./finaldatasetlabels/11.txt","start":1,"end":2000},
# ]


# # =========================
# # CLIENT
# # =========================

# class TrackerClient:

#     def __init__(self,port):

#         self.session=requests.Session()

#         self.predict=f"http://127.0.0.1:{port}/predict"
#         self.clear_url=f"http://127.0.0.1:{port}/clear"

#         self.suspect=None


#     def encode(self,img):

#         return base64.b64encode(
#             cv2.imencode(
#                 ".jpg",
#                 img
#             )[1]
#         ).decode()


#     def clear(self):

#         try:

#             self.session.post(
#                 self.clear_url,
#                 timeout=5
#             )

#         except:
#             pass


#     def initialize(
#         self,
#         frame,
#         crop
#     ):

#         self.suspect=self.encode(crop)

#         payload={

#             "image":
#             self.encode(frame),

#             "suspect_img":
#             self.suspect,

#             "suspect_feat_img":
#             None
#         }

#         return self.session.post(
#             self.predict,
#             json=payload,
#             timeout=30
#         ).json()


#     def track(self,frame):

#         payload={

#             "image":
#             self.encode(frame),

#             "suspect_img":
#             self.suspect,

#             "suspect_feat_img":
#             None
#         }

#         return self.session.post(
#             self.predict,
#             json=payload,
#             timeout=30
#         ).json()


#     def reid(self,frame):

#         payload={

#             "image_data":{

#                 "0":
#                 self.encode(frame)
#             },

#             "suspect_img":
#             self.suspect,

#             "suspect_feat_img":
#             None
#         }

#         return self.session.post(
#             self.predict,
#             json=payload,
#             timeout=30
#         ).json()


# # =========================
# # UTILITIES
# # =========================

# def compute_iou(a,b):

#     xA=max(a[0],b[0])
#     yA=max(a[1],b[1])
#     xB=min(a[2],b[2])
#     yB=min(a[3],b[3])

#     inter=max(0,xB-xA)*max(0,yB-yA)

#     if inter==0:
#         return 0

#     areaA=(a[2]-a[0])*(a[3]-a[1])
#     areaB=(b[2]-b[0])*(b[3]-b[1])

#     return inter/(areaA+areaB-inter+1e-6)


# def load_gt(gt_file):

#     gt={}

#     with open(gt_file) as f:

#         for line in f:

#             m=re.search(
#                 r"ID:\s*(\w+).*BBOX:\s*\((.*?)\).*Frame No:\s*(\d+)",
#                 line
#             )

#             if not m:
#                 continue

#             sid=m.group(1)

#             bbox=list(
#                 map(
#                     int,
#                     m.group(2).split(",")
#                 )
#             )

#             frame=int(
#                 m.group(3)
#             )

#             gt.setdefault(
#                 sid,
#                 {}
#             )

#             gt[sid][frame]=bbox

#     return gt


# def parse_bbox(resp):

#     try:

#         vals=[]

#         for k in sorted(
#             resp.keys(),
#             key=str
#         ):
#             vals.append(
#                 list(
#                     resp[k].values()
#                 )[0]
#             )

#         return list(
#             map(
#                 int,
#                 vals[:4]
#             )
#         )

#     except:

#         return None


# # =========================
# # TRACK SUSPECT
# # =========================

# def track_suspect(
#     video,
#     sid,
#     gt_frames,
#     client
# ):

#     frames_sorted=sorted(
#         gt_frames.keys()
#     )

#     start=frames_sorted[0]
#     end=frames_sorted[-1]

#     cap=cv2.VideoCapture(video)

#     cap.set(
#         cv2.CAP_PROP_POS_FRAMES,
#         start
#     )

#     ret,frame=cap.read()

#     if not ret:
#         return {}

#     x1,y1,x2,y2=gt_frames[start]

#     crop=frame[y1:y2,x1:x2]

#     if crop.size==0:
#         return {}

#     client.initialize(
#         frame,
#         crop
#     )

#     preds={}
#     reid=False

#     for fid in range(
#         start,
#         end+1
#     ):

#         if fid!=start:

#             ret,frame=cap.read()

#             if not ret:
#                 break


#         try:

#             if reid:

#                 resp=client.reid(
#                     frame
#                 )

#             else:

#                 resp=client.track(
#                     frame
#                 )

#             if resp.get(
#                 "ReidStatus"
#             ):

#                 reid=True
#                 continue

#             reid=False

#             box=parse_bbox(
#                 resp
#             )

#             if box:

#                 preds[fid]=box

#         except:
#             continue


#     cap.release()

#     client.clear()

#     return preds


# def compute_metrics(gt,preds):

#     TP=FP=FN=0
#     ious=[]

#     frames=sorted(
#         set(gt)|
#         set(preds)
#     )

#     for f in frames:

#         g=gt.get(f)
#         p=preds.get(f)

#         if g and p:

#             iou=compute_iou(g,p)

#             if iou>=0.5:

#                 TP+=1
#                 ious.append(iou)

#             else:
#                 FP+=1

#         elif g:
#             FN+=1

#         elif p:
#             FP+=1


#     precision=TP/(TP+FP+1e-6)
#     recall=TP/(TP+FN+1e-6)

#     f1=2*precision*recall/(
#         precision+
#         recall+
#         1e-6
#     )

#     return {

#         "precision":precision,
#         "recall":recall,
#         "f1":f1,
#         "iou":np.mean(ious) if ious else 0,
#         "TP":TP,
#         "FP":FP,
#         "FN":FN
#     }


# # =========================
# # WORKER
# # =========================

# def worker(args):

#     worker_id,videos=args

#     port=PORTS[
#         worker_id
#     ]

#     client=TrackerClient(
#         port
#     )

#     client.clear()

#     results={}

#     for vid_idx,cmd in videos:

#         video_results={}

#         gt=load_gt(
#             cmd["gt"]
#         )

#         for sid in gt:

#             try:

#                 preds=track_suspect(
#                     cmd["video"],
#                     sid,
#                     gt[sid],
#                     client
#                 )

#                 video_results[sid]=compute_metrics(
#                     gt[sid],
#                     preds
#                 )

#             except:

#                 client.clear()

#         results[
#             f"video_{vid_idx}"
#         ]=video_results

#     return results


# # =========================
# # MAIN
# # =========================

# if __name__=="__main__":

#     parser=argparse.ArgumentParser()

#     parser.add_argument(
#         "--show",
#         action="store_true"
#     )

#     args=parser.parse_args()

#     # startup clear
#     for p in PORTS:

#         TrackerClient(
#             p
#         ).clear()


#     split=[
#         [] for _ in PORTS
#     ]

#     for i,cmd in enumerate(COMMANDS):

#         split[
#             i%len(PORTS)
#         ].append(
#             (i,cmd)
#         )


#     jobs=[]

#     for i in range(
#         len(PORTS)
#     ):

#         jobs.append(
#             (
#                 i,
#                 split[i]
#             )
#         )


#     with Pool(
#         len(PORTS)
#     ) as pool:

#         out=pool.map(
#             worker,
#             jobs
#         )


#     final={}

#     for x in out:

#         final.update(
#             x
#         )


#     with open(
#         "results_custom_tracker.json",
#         "w"
#     ) as f:

#         json.dump(
#             final,
#             f,
#             indent=4
#         )

#     print(
#         "\nDONE"
#     )



import cv2
import os
import re
import json
import numpy as np
import argparse
from tqdm import tqdm
from multiprocessing import Pool
import requests
import base64
import pandas as pd

# =========================
# CONFIG
# =========================

OUTPUT_DIR="outputs_custom"
os.makedirs(OUTPUT_DIR,exist_ok=True)

PORTS=[5000,5001,5002,5003,5004,5005]

COMMANDS=[
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/0auto_converted.mp4","gt":"./finaldatasetlabels/0.txt","start":4000,"end":7000},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/1auto_converted.mp4","gt":"./finaldatasetlabels/1.txt","start":14000,"end":16000},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/2auto_converted.mp4","gt":"./finaldatasetlabels/2.txt","start":15000,"end":21000},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/3auto_converted.mp4","gt":"./finaldatasetlabels/3.txt","start":22000,"end":26084},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/4auto_converted.mp4","gt":"./finaldatasetlabels/4.txt","start":21000,"end":26400},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/5auto_converted.mp4","gt":"./finaldatasetlabels/5.txt","start":15000,"end":26500},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/6auto_converted.mp4","gt":"./finaldatasetlabels/6.txt","start":11000,"end":15000},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/7auto_converted.mp4","gt":"./finaldatasetlabels/7.txt","start":6000,"end":9000},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/8auto_converted.mp4","gt":"./finaldatasetlabels/8.txt","start":8500,"end":12000},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/9auto_converted.mp4","gt":"./finaldatasetlabels/9.txt","start":1,"end":3500},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/10auto_converted.mp4","gt":"./finaldatasetlabels/10.txt","start":3000,"end":5000},
    {"video":"D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/11auto_converted.mp4","gt":"./finaldatasetlabels/11.txt","start":1,"end":2000}
]


class TrackerClient:

    def __init__(self,port):

        self.predict=f"http://127.0.0.1:{port}/predict"
        self.clear_url=f"http://127.0.0.1:{port}/clear"

        self.session=requests.Session()

        self.suspect=None


    def encode(self,img):

        ok,buf=cv2.imencode(".jpg",img)

        if not ok:
            return None

        return base64.b64encode(
            buf
        ).decode()


    def clear(self):

        try:

            self.session.post(
                self.clear_url,
                timeout=10
            )
        except:
            pass


    def initialize(self,frame,crop):

        self.suspect=self.encode(
            crop
        )

        payload={

            "image":
            self.encode(frame),

            "suspect_img":
            self.suspect,

            "suspect_feat_img":
            None
        }

        return self.session.post(
            self.predict,
            json=payload,
            timeout=30
        ).json()


    def track(self,frame):

        payload={

            "image":
            self.encode(frame),

            "suspect_img":
            self.suspect,

            "suspect_feat_img":
            None
        }

        return self.session.post(
            self.predict,
            json=payload,
            timeout=30
        ).json()


    def reid(self,frame):

        payload={

            "image_data":{
                "0":self.encode(frame)
            },

            "suspect_img":
            self.suspect,

            "suspect_feat_img":
            None
        }

        return self.session.post(
            self.predict,
            json=payload,
            timeout=30
        ).json()


def parse_bbox(resp):

    try:

        if "ReidStatus" in resp:
            return None

        first=list(resp.values())[0]

        if isinstance(first,list):

            if len(first)==4:
                return list(
                    map(int,first)
                )

        df=pd.DataFrame(resp)

        vals=df.T.values[0]

        return list(
            map(int,vals)
        )

    except:

        return None


def compute_iou(a,b):

    xA=max(a[0],b[0])
    yA=max(a[1],b[1])

    xB=min(a[2],b[2])
    yB=min(a[3],b[3])

    inter=max(0,xB-xA)*max(0,yB-yA)

    if inter==0:
        return 0

    areaA=(a[2]-a[0])*(a[3]-a[1])
    areaB=(b[2]-b[0])*(b[3]-b[1])

    return inter/(areaA+areaB-inter+1e-6)


def load_gt(gt_file):

    gt={}

    with open(gt_file) as f:

        for line in f:

            m=re.search(
                r"ID:\s*(\w+).*BBOX:\s*\((.*?)\).*Frame No:\s*(\d+)",
                line
            )

            if not m:
                continue

            sid=m.group(1)

            bbox=list(
                map(
                    int,
                    m.group(2).split(",")
                )
            )

            frame=int(
                m.group(3)
            )

            gt.setdefault(
                sid,
                {}
            )

            gt[sid][frame]=bbox

    return gt


def track_suspect(video,sid,gt_frames,client):

    frames_sorted=sorted(gt_frames.keys())

    start=frames_sorted[0]
    end=frames_sorted[-1]

    cap=cv2.VideoCapture(video)

    for _ in range(start):

        ret,_=cap.read()

        if not ret:

            cap.release()

            return {}


    ret,frame=cap.read()

    if not ret:

        cap.release()

        return {}


    x1,y1,x2,y2=gt_frames[start]

    crop=frame[y1:y2,x1:x2]

    if crop.size==0:

        cap.release()

        return {}


    client.initialize(
        frame,
        crop
    )

    preds={}
    mode="TRACK"

    for frame_id in range(
        start,
        end+1
    ):

        if frame_id!=start:

            ret,frame=cap.read()

            if not ret:
                break

        try:

            if mode=="REID":

                resp=client.reid(frame)

            else:

                resp=client.track(frame)


            if (
                isinstance(resp,dict)
                and
                resp.get("ReidStatus")
            ):

                mode="REID"

                continue


            mode="TRACK"

            box=parse_bbox(
                resp
            )

            if box:

                preds[frame_id]=box

        except Exception as e:

            print(
                sid,
                frame_id,
                e
            )

    client.clear()

    cap.release()

    return preds


def compute_metrics(gt,preds):

    TP=FP=FN=0

    ious=[]

    frames=sorted(
        set(gt)|
        set(preds)
    )

    for f in frames:

        g=gt.get(f)

        p=preds.get(f)

        if g and p:

            iou=compute_iou(
                g,p
            )

            if iou>=0.5:

                TP+=1

                ious.append(iou)

            else:

                FP+=1

        elif g:

            FN+=1

        elif p:

            FP+=1


    precision=TP/(TP+FP+1e-6)

    recall=TP/(TP+FN+1e-6)

    f1=2*precision*recall/(
        precision+
        recall+
        1e-6
    )

    return {

        "precision":precision,
        "recall":recall,
        "f1":f1,
        "iou":np.mean(ious) if ious else 0,
        "TP":TP,
        "FP":FP,
        "FN":FN
    }


def worker(args):

    worker_id,items=args

    port=PORTS[worker_id]

    client=TrackerClient(port)

    client.clear()

    out={}

    for vid_idx,cmd in items:

        gt=load_gt(
            cmd["gt"]
        )

        video_results={}

        for sid in gt:

            preds=track_suspect(
                cmd["video"],
                sid,
                gt[sid],
                client
            )

            metrics=compute_metrics(
                gt[sid],
                preds
            )

            video_results[sid]=metrics

            client.clear()

        out[
            f"video_{vid_idx}"
        ]=video_results

    return out


if __name__=="__main__":

    for p in PORTS:

        c=TrackerClient(p)

        c.clear()

    split=[
        [] for _ in PORTS
    ]

    for i,cmd in enumerate(COMMANDS):

        split[
            i%len(PORTS)
        ].append(
            (i,cmd)
        )

    jobs=[
        (i,split[i])
        for i in range(len(PORTS))
    ]

    with Pool(
        len(PORTS)
    ) as pool:

        res=pool.map(
            worker,
            jobs
        )

    final={}

    for r in res:

        final.update(r)

    with open(
        "results_custom_tracker.json",
        "w"
    ) as f:

        json.dump(
            final,
            f,
            indent=4
        )

    print("\nDONE")