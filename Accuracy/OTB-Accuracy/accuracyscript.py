# # # import cv2
# # # import os
# # # import re
# # # import json
# # # import numpy as np
# # # import zmq
# # # import msgpack
# # # import argparse
# # # import zipfile
# # # from tqdm import tqdm
# # # import msgpack_numpy as m
# # # m.patch()

# # # # =========================
# # # # CONFIG
# # # # =========================
# # # ZIP_ROOT = "C:\\Users\\Vipin Gautam.DESKTOP-CEOJEBC\\OneDrive\\Desktop\\BTP\\Final Reviewed version\\Accuracy\\OTB50-20260502T202653Z-3-001\\HumanOTBTest"
# # # EXTRACT_ROOT = "otb_extracted"
# # # SERVER_ADDRESS = "tcp://127.0.0.1:5555"

# # # os.makedirs(EXTRACT_ROOT, exist_ok=True)

# # # # =========================
# # # # EXTRACT ZIPS
# # # # =========================
# # # def extract_all_zips():
# # #     zip_files = [f for f in os.listdir(ZIP_ROOT) if f.endswith(".zip")]

# # #     extracted_paths = []

# # #     for zip_file in zip_files:
# # #         zip_path = os.path.join(ZIP_ROOT, zip_file)
# # #         seq_name = zip_file.replace(".zip", "")
# # #         extract_path = os.path.join(EXTRACT_ROOT, seq_name)

# # #         if not os.path.exists(extract_path):
# # #             print(f"📦 Extracting {zip_file}")
# # #             with zipfile.ZipFile(zip_path, 'r') as zip_ref:
# # #                 zip_ref.extractall(extract_path)

# # #         extracted_paths.append(extract_path)

# # #     return extracted_paths

# # # # =========================
# # # # FIND VALID SEQUENCES
# # # # =========================
# # # def find_sequences(root_path):
# # #     sequences = []

# # #     # case 1: direct sequence
# # #     if os.path.exists(os.path.join(root_path, "img")):
# # #         sequences.append(root_path)
# # #         return sequences

# # #     # case 2: subfolders (Jogging-1, Jogging-2)
# # #     for sub in os.listdir(root_path):
# # #         sub_path = os.path.join(root_path, sub)
# # #         if os.path.isdir(sub_path) and os.path.exists(os.path.join(sub_path, "img")):
# # #             sequences.append(sub_path)

# # #     return sequences

# # # # =========================
# # # # LOAD FRAMES
# # # # =========================
# # # def load_frames(seq_path):
# # #     img_dir = os.path.join(seq_path, "img")

# # #     frames = sorted([
# # #         os.path.join(img_dir, f)
# # #         for f in os.listdir(img_dir)
# # #         if f.endswith(".jpg")
# # #     ])

# # #     return frames

# # # # =========================
# # # # LOAD GT
# # # # =========================
# # # def load_gt(gt_file):
# # #     gt = {}

# # #     with open(gt_file) as f:
# # #         for i, line in enumerate(f):
# # #             parts = re.split('[,\\s]+', line.strip())
# # #             x, y, w, h = map(float, parts)

# # #             x1 = int(x)
# # #             y1 = int(y)
# # #             x2 = int(x + w)
# # #             y2 = int(y + h)

# # #             gt[i + 1] = [x1, y1, x2, y2]

# # #     return {"0": gt}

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
# # # # ZMQ CLIENT
# # # # =========================
# # # class ZMQTrackerClient:
# # #     def __init__(self, address):
# # #         self.ctx = zmq.Context()
# # #         self.sock = self.ctx.socket(zmq.DEALER)
# # #         self.sock.connect(address)

# # #     def send(self, payload):
# # #         self.sock.send(msgpack.packb(payload, use_bin_type=True))
# # #         resp = self.sock.recv()
# # #         return json.loads(resp.decode())["main_data"]

# # #     def close(self):
# # #         self.sock.close()
# # #         self.ctx.term()

# # # # =========================
# # # # ENCODE FRAME
# # # # =========================
# # # def encode_frame(frame):
# # #     return {
# # #         "height": int(frame.shape[0]),
# # #         "width": int(frame.shape[1]),
# # #         "channels": int(frame.shape[2]),
# # #         "dtype": str(frame.dtype),
# # #         "data": frame.tobytes(),
# # #     }

# # # # =========================
# # # # TRACK
# # # # =========================
# # # def track(frames, gt_frames, client, show=False):
# # #     start = min(gt_frames.keys())
# # #     end = max(gt_frames.keys())

# # #     frame = cv2.imread(frames[start - 1])
# # #     x1, y1, x2, y2 = gt_frames[start]

# # #     crop = frame[y1:y2, x1:x2]

# # #     response = client.send({
# # #         "mode": "INITIATE_TRACKING",
# # #         "suspect_img_encoded": crop.copy(),
# # #         "suspect_feat_img_encoded": []
# # #     })

# # #     server_id = response["suspect_id"]

# # #     preds = {}
# # #     mode = "TRACKING"

# # #     for fid in tqdm(range(start, end + 1), leave=False):
# # #         frame = cv2.imread(frames[fid - 1])

# # #         resp = client.send({
# # #             "mode": mode,
# # #             "suspect_ids": [server_id],
# # #             "camera_ids": [0],
# # #             "frames": [encode_frame(frame)]
# # #         })

# # #         if str(server_id) in resp:
# # #             result = resp[str(server_id)]

# # #             if "coords" in result:
# # #                 x1, y1, x2, y2 = map(int, result["coords"])
# # #                 preds[fid] = [x1, y1, x2, y2]
# # #                 mode = "TRACKING"

# # #             elif "ReidStatus" in result:
# # #                 mode = "REID"

# # #         if show:
# # #             cv2.rectangle(frame, (x1,y1), (x2,y2), (0,255,0), 2)
# # #             cv2.imshow("track", frame)
# # #             if cv2.waitKey(1) & 0xFF == 27:
# # #                 break

# # #     client.send({"mode": "CLEAR", "suspect_ids": [], "camera_ids": []})

# # #     return preds

# # # # =========================
# # # # METRICS
# # # # =========================
# # # def compute_metrics(gt, preds):
# # #     TP = FP = FN = 0
# # #     tp_ious = []

# # #     frames = sorted(set(gt) | set(preds))

# # #     for f in frames:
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
# # #     miou = np.mean(tp_ious) if tp_ious else 0

# # #     return dict(precision=precision, recall=recall, f1=f1, iou=miou)

# # # # =========================
# # # # MAIN
# # # # =========================
# # # def main():
# # #     parser = argparse.ArgumentParser()
# # #     parser.add_argument("--show", action="store_true")
# # #     args = parser.parse_args()

# # #     client = ZMQTrackerClient(SERVER_ADDRESS)

# # #     roots = extract_all_zips()

# # #     all_results = {}

# # #     for root in tqdm(roots, desc="Zips"):
# # #         sequences = find_sequences(root)

# # #         for seq in sequences:
# # #             name = os.path.basename(seq)
# # #             print(f"\n📂 {name}")

# # #             gt_file = os.path.join(seq, "groundtruth_rect.txt")
# # #             if not os.path.exists(gt_file):
# # #                 print("❌ Missing GT")
# # #                 continue

# # #             frames = load_frames(seq)
# # #             gt = load_gt(gt_file)["0"]

# # #             preds = track(frames, gt, client, args.show)
# # #             metrics = compute_metrics(gt, preds)

# # #             all_results[name] = metrics

# # #     with open("results_otb.json", "w") as f:
# # #         json.dump(all_results, f, indent=4)

# # #     client.close()
# # #     print("\n✅ DONE")

# # # if __name__ == "__main__":
# # #     main()


# # import cv2
# # import os
# # import re
# # import json
# # import numpy as np
# # import zmq
# # import msgpack
# # import argparse
# # from tqdm import tqdm
# # import msgpack_numpy as m
# # m.patch()

# # # =========================
# # # CONFIG (CHANGE THIS)
# # # =========================
# # DATASET_ROOT = r"C:\Users\Vipin Gautam.DESKTOP-CEOJEBC\OneDrive\Desktop\BTP\Final Reviewed version\Accuracy\OTB50-20260502T202653Z-3-001\HumanOTB"
# # SERVER_ADDRESS = "tcp://127.0.0.1:5555"

# # # =========================
# # # FIND ALL VALID SEQUENCES
# # # =========================
# # def find_sequences(root_path):
# #     sequences = []

# #     for root, dirs, files in os.walk(root_path):

# #         img_path = os.path.join(root, "img")

# #         # find GT file
# #         gt_file = None
# #         for f in files:
# #             if "groundtruth" in f:
# #                 gt_file = os.path.join(root, f)
# #                 break

# #         if os.path.exists(img_path) and gt_file is not None:
# #             sequences.append((root, gt_file))

# #     return sequences

# # # =========================
# # # LOAD FRAMES
# # # =========================
# # def load_frames(seq_path):
# #     img_dir = os.path.join(seq_path, "img")

# #     frames = sorted([
# #         os.path.join(img_dir, f)
# #         for f in os.listdir(img_dir)
# #         if f.endswith(".jpg")
# #     ])

# #     return frames

# # # =========================
# # # LOAD GT
# # # =========================
# # def load_gt(gt_file):
# #     gt = {}

# #     with open(gt_file) as f:
# #         for i, line in enumerate(f):
# #             parts = re.split('[,\\s]+', line.strip())
# #             x, y, w, h = map(float, parts)

# #             x1 = int(x)
# #             y1 = int(y)
# #             x2 = int(x + w)
# #             y2 = int(y + h)

# #             gt[i + 1] = [x1, y1, x2, y2]

# #     return {"0": gt}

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
# # # ZMQ CLIENT
# # # =========================
# # class ZMQTrackerClient:
# #     def __init__(self, address):
# #         self.ctx = zmq.Context()
# #         self.sock = self.ctx.socket(zmq.DEALER)
# #         self.sock.connect(address)

# #     def send(self, payload):
# #         self.sock.send(msgpack.packb(payload, use_bin_type=True))
# #         resp = self.sock.recv()
# #         return json.loads(resp.decode())["main_data"]

# #     def close(self):
# #         self.sock.close()
# #         self.ctx.term()

# # # =========================
# # # ENCODE FRAME
# # # =========================
# # def encode_frame(frame):
# #     return {
# #         "height": int(frame.shape[0]),
# #         "width": int(frame.shape[1]),
# #         "channels": int(frame.shape[2]),
# #         "dtype": str(frame.dtype),
# #         "data": frame.tobytes(),
# #     }

# # # =========================
# # # TRACK
# # # =========================
# # def track(frames, gt_frames, client, show=False):
# #     start = min(gt_frames.keys())
# #     end = max(gt_frames.keys())

# #     frame = cv2.imread(frames[start - 1])
# #     x1, y1, x2, y2 = gt_frames[start]

# #     crop = frame[y1:y2, x1:x2]

# #     response = client.send({
# #         "mode": "INITIATE_TRACKING",
# #         "suspect_img_encoded": crop.copy(),
# #         "suspect_feat_img_encoded": []
# #     })

# #     server_id = response["suspect_id"]

# #     preds = {}
# #     mode = "TRACKING"

# #     for fid in tqdm(range(start, end + 1), leave=False):
# #         frame = cv2.imread(frames[fid - 1])

# #         resp = client.send({
# #             "mode": mode,
# #             "suspect_ids": [server_id],
# #             "camera_ids": [0],
# #             "frames": [encode_frame(frame)]
# #         })

# #         if str(server_id) in resp:
# #             result = resp[str(server_id)]

# #             if "coords" in result:
# #                 x1, y1, x2, y2 = map(int, result["coords"])
# #                 preds[fid] = [x1, y1, x2, y2]
# #                 mode = "TRACKING"

# #             elif "ReidStatus" in result:
# #                 mode = "REID"

# #         if show:
# #             cv2.rectangle(frame, (x1,y1), (x2,y2), (0,255,0), 2)
# #             cv2.imshow("track", frame)
# #             if cv2.waitKey(1) & 0xFF == 27:
# #                 break

# #     client.send({"mode": "CLEAR", "suspect_ids": [], "camera_ids": []})

# #     return preds

# # # =========================
# # # METRICS
# # # =========================
# # def compute_metrics(gt, preds):
# #     TP = FP = FN = 0
# #     tp_ious = []

# #     frames = sorted(set(gt) | set(preds))

# #     for f in frames:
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
# #     miou = np.mean(tp_ious) if tp_ious else 0

# #     return dict(precision=precision, recall=recall, f1=f1, iou=miou)

# # # =========================
# # # MAIN
# # # =========================
# # def main():
# #     parser = argparse.ArgumentParser()
# #     parser.add_argument("--show", action="store_true")
# #     args = parser.parse_args()

# #     client = ZMQTrackerClient(SERVER_ADDRESS)

# #     sequences = find_sequences(DATASET_ROOT)

# #     print(f"\n✅ Found {len(sequences)} sequences\n")

# #     all_results = {}

# #     for seq_path, gt_file in tqdm(sequences, desc="Sequences"):

# #         # better naming for nested structure
# #         name = seq_path.replace(DATASET_ROOT, "").replace("\\", "_").strip("_")

# #         print(f"\n📂 {name}")

# #         frames = load_frames(seq_path)
# #         if len(frames) == 0:
# #             print("❌ No frames found")
# #             continue

# #         gt = load_gt(gt_file)["0"]

# #         preds = track(frames, gt, client, args.show)
# #         metrics = compute_metrics(gt, preds)

# #         all_results[name] = metrics

# #     with open("results_otb.json", "w") as f:
# #         json.dump(all_results, f, indent=4)

# #     client.close()
# #     print("\n✅ DONE")

# # if __name__ == "__main__":
# #     main()


# import cv2
# import os
# import re
# import json
# import numpy as np
# import zmq
# import msgpack
# import argparse
# from tqdm import tqdm
# import msgpack_numpy as m
# m.patch()

# # =========================
# # CONFIG
# # =========================
# DATASET_ROOT = r"C:\Users\Vipin Gautam.DESKTOP-CEOJEBC\Downloads\OTB50-20260504T153431Z-3-001\OTB50"
# SERVER_ADDRESS = "tcp://127.0.0.1:5555"

# # =========================
# # FIND ALL VALID SEQUENCES
# # =========================
# def find_sequences(root_path):
#     sequences = []

#     for root, dirs, files in os.walk(root_path):
#         img_path = os.path.join(root, "img")

#         gt_file = None
#         for f in files:
#             if "groundtruth" in f.lower():
#                 gt_file = os.path.join(root, f)
#                 break

#         if os.path.exists(img_path) and gt_file:
#             sequences.append((root, gt_file))

#     return sequences

# # =========================
# # LOAD FRAMES
# # =========================
# def load_frames(seq_path):
#     img_dir = os.path.join(seq_path, "img")

#     frames = sorted([
#         os.path.join(img_dir, f)
#         for f in os.listdir(img_dir)
#         if f.endswith(".jpg")
#     ])

#     return frames

# # =========================
# # LOAD GT (ROBUST)
# # =========================
# def load_gt(gt_file):
#     gt = {}

#     with open(gt_file) as f:
#         lines = f.readlines()

#     for i, line in enumerate(lines):
#         line = line.strip()
#         if not line:
#             continue

#         parts = re.split('[,\\s]+', line)

#         if len(parts) < 4:
#             continue

#         try:
#             x, y, w, h = map(float, parts[:4])
#         except:
#             continue

#         if w <= 0 or h <= 0:
#             continue

#         x1 = int(x)
#         y1 = int(y)
#         x2 = int(x + w)
#         y2 = int(y + h)

#         gt[i + 1] = [x1, y1, x2, y2]

#     return {"0": gt}

# # =========================
# # IOU
# # =========================
# def compute_iou(a, b):
#     xA = max(a[0], b[0])
#     yA = max(a[1], b[1])
#     xB = min(a[2], b[2])
#     yB = min(a[3], b[3])

#     inter = max(0, xB - xA) * max(0, yB - yA)
#     if inter == 0:
#         return 0.0

#     areaA = (a[2] - a[0]) * (a[3] - a[1])
#     areaB = (b[2] - b[0]) * (b[3] - b[1])

#     return inter / (areaA + areaB - inter + 1e-6)

# # =========================
# # ZMQ CLIENT
# # =========================
# class ZMQTrackerClient:
#     def __init__(self, address):
#         self.ctx = zmq.Context()
#         self.sock = self.ctx.socket(zmq.DEALER)
#         self.sock.connect(address)

#     def send(self, payload):
#         self.sock.send(msgpack.packb(payload, use_bin_type=True))
#         resp = self.sock.recv()
#         return json.loads(resp.decode())["main_data"]

#     def close(self):
#         self.sock.close()
#         self.ctx.term()

# # =========================
# # ENCODE FRAME
# # =========================
# def encode_frame(frame):
#     return {
#         "height": int(frame.shape[0]),
#         "width": int(frame.shape[1]),
#         "channels": int(frame.shape[2]),
#         "dtype": str(frame.dtype),
#         "data": frame.tobytes(),
#     }

# # =========================
# # TRACK (ROBUST + VISUAL)
# # =========================
# def track(frames, gt_frames, client, show=False):

#     if not gt_frames:
#         print("❌ Empty GT — skipping")
#         return {}

#     start = min(gt_frames.keys())
#     end = max(gt_frames.keys())
#     end = min(end, len(frames))

#     if start - 1 >= len(frames):
#         print("❌ GT start out of bounds")
#         return {}

#     frame = cv2.imread(frames[start - 1])
#     if frame is None:
#         return {}

#     x1, y1, x2, y2 = gt_frames[start]
#     crop = frame[y1:y2, x1:x2]

#     response = client.send({
#         "mode": "INITIATE_TRACKING",
#         "suspect_img_encoded": crop.copy(),
#         "suspect_feat_img_encoded": []
#     })

#     server_id = response["suspect_id"]

#     preds = {}
#     mode = "TRACKING"

#     for fid in tqdm(range(start, end + 1), leave=False):

#         if fid - 1 >= len(frames):
#             continue

#         frame = cv2.imread(frames[fid - 1])
#         if frame is None:
#             continue

#         resp = client.send({
#             "mode": mode,
#             "suspect_ids": [server_id],
#             "camera_ids": [0],
#             "frames": [encode_frame(frame)]
#         })

#         if str(server_id) in resp:
#             result = resp[str(server_id)]

#             if "coords" in result:
#                 px1, py1, px2, py2 = map(int, result["coords"])
#                 preds[fid] = [px1, py1, px2, py2]
#                 mode = "TRACKING"

#             elif "ReidStatus" in result:
#                 mode = "REID"

#         # ================= VISUALIZATION =================
#         if show:
#             vis = frame.copy()

#             if fid in gt_frames:
#                 gx1, gy1, gx2, gy2 = gt_frames[fid]
#                 cv2.rectangle(vis, (gx1, gy1), (gx2, gy2), (0,255,0), 2)

#             if fid in preds:
#                 px1, py1, px2, py2 = preds[fid]
#                 cv2.rectangle(vis, (px1, py1), (px2, py2), (0,0,255), 2)

#             cv2.putText(vis, f"Frame {fid}", (10,30),
#                         cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255,255,255), 2)

#             cv2.imshow("Tracking", vis)
#             if cv2.waitKey(1) & 0xFF == 27:
#                 break

#     client.send({"mode": "CLEAR", "suspect_ids": [], "camera_ids": []})

#     return preds

# # =========================
# # METRICS
# # =========================
# def compute_metrics(gt, preds):
#     TP = FP = FN = 0
#     tp_ious = []

#     frames = sorted(set(gt) | set(preds))

#     for f in frames:
#         g = gt.get(f)
#         p = preds.get(f)

#         if g and p:
#             iou = compute_iou(g, p)
#             if iou >= 0.5:
#                 TP += 1
#                 tp_ious.append(iou)
#             else:
#                 FP += 1
#         elif g:
#             FN += 1
#         elif p:
#             FP += 1

#     precision = TP / (TP + FP + 1e-6)
#     recall = TP / (TP + FN + 1e-6)
#     f1 = 2 * precision * recall / (precision + recall + 1e-6)
#     miou = np.mean(tp_ious) if tp_ious else 0

#     return dict(precision=precision, recall=recall, f1=f1, iou=miou)

# # =========================
# # MAIN
# # =========================
# def main():
#     parser = argparse.ArgumentParser()
#     parser.add_argument("--show", action="store_true")
#     args = parser.parse_args()

#     client = ZMQTrackerClient(SERVER_ADDRESS)

#     sequences = find_sequences(DATASET_ROOT)
#     print(f"\n✅ Found {len(sequences)} sequences\n")

#     all_results = {}

#     for seq_path, gt_file in tqdm(sequences, desc="Sequences"):
#         name = seq_path.replace(DATASET_ROOT, "").replace("\\", "_").strip("_")
#         print(f"\n📂 {name}")

#         frames = load_frames(seq_path)
#         if len(frames) == 0:
#             print("❌ No frames")
#             continue

#         gt = load_gt(gt_file)["0"]

#         try:
#             preds = track(frames, gt, client, args.show)

#             if len(preds) == 0:
#                 print("⚠️ No predictions")
#                 continue

#             metrics = compute_metrics(gt, preds)
#             all_results[name] = metrics

#         except Exception as e:
#             print(f"❌ Error in {name}: {e}")
#             continue

#     with open("results_otb.json", "w") as f:
#         json.dump(all_results, f, indent=4)

#     client.close()
#     print("\n✅ DONE")

# if __name__ == "__main__":
#     main()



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
DATASET_ROOT = r"C:\Users\Vipin Gautam.DESKTOP-CEOJEBC\Downloads\OTB50-20260504T153431Z-3-001\OTB50"
SERVER_ADDRESS = "tcp://127.0.0.1:5555"

# =========================
# FIND ALL VALID SEQUENCES
# =========================
def find_sequences(root_path):
    sequences = []

    for root, dirs, files in os.walk(root_path):
        img_path = os.path.join(root, "img")

        gt_file = None
        for f in files:
            if "groundtruth" in f.lower():
                gt_file = os.path.join(root, f)
                break

        if os.path.exists(img_path) and gt_file:
            sequences.append((root, gt_file))

    return sequences

# =========================
# LOAD FRAMES
# =========================
def load_frames(seq_path):
    img_dir = os.path.join(seq_path, "img")

    frames = sorted([
        os.path.join(img_dir, f)
        for f in os.listdir(img_dir)
        if f.endswith(".jpg")
    ])

    return frames

# =========================
# LOAD GT
# =========================
def load_gt(gt_file):
    gt = {}

    with open(gt_file) as f:
        lines = f.readlines()

    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue

        parts = re.split('[,\\s]+', line)

        if len(parts) < 4:
            continue

        try:
            x, y, w, h = map(float, parts[:4])
        except:
            continue

        if w <= 0 or h <= 0:
            continue

        x1 = int(x)
        y1 = int(y)
        x2 = int(x + w)
        y2 = int(y + h)

        gt[i + 1] = [x1, y1, x2, y2]

    return {"0": gt}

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
# TRACK
# =========================
def track(frames, gt_frames, client, show=False):

    if not gt_frames:
        print("❌ Empty GT — skipping")
        return {}

    start = min(gt_frames.keys())
    end = max(gt_frames.keys())
    end = min(end, len(frames))

    if start - 1 >= len(frames):
        print("❌ GT start out of bounds")
        return {}

    frame = cv2.imread(frames[start - 1])
    if frame is None:
        return {}

    x1, y1, x2, y2 = gt_frames[start]
    crop = frame[y1:y2, x1:x2]

    response = client.send({
        "mode": "INITIATE_TRACKING",
        "suspect_img_encoded": crop.copy(),
        "suspect_feat_img_encoded": []
    })

    server_id = response["suspect_id"]

    preds = {}
    mode = "TRACKING"

    for fid in tqdm(range(start, end + 1), leave=False):

        if fid - 1 >= len(frames):
            continue

        frame = cv2.imread(frames[fid - 1])
        if frame is None:
            continue

        resp = client.send({
            "mode": mode,
            "suspect_ids": [server_id],
            "camera_ids": [0],
            "frames": [encode_frame(frame)]
        })

        if str(server_id) in resp:
            result = resp[str(server_id)]

            if "coords" in result:
                px1, py1, px2, py2 = map(int, result["coords"])
                preds[fid] = [px1, py1, px2, py2]
                mode = "TRACKING"

            elif "ReidStatus" in result:
                mode = "REID"

        if show:
            vis = frame.copy()

            if fid in gt_frames:
                gx1, gy1, gx2, gy2 = gt_frames[fid]
                cv2.rectangle(vis, (gx1, gy1), (gx2, gy2), (0,255,0), 2)

            if fid in preds:
                px1, py1, px2, py2 = preds[fid]
                cv2.rectangle(vis, (px1, py1), (px2, py2), (0,0,255), 2)

            cv2.putText(vis, f"Frame {fid}", (10,30),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255,255,255), 2)

            cv2.imshow("Tracking", vis)
            if cv2.waitKey(1) & 0xFF == 27:
                break

    client.send({"mode": "CLEAR", "suspect_ids": [], "camera_ids": []})

    return preds

# =========================
# METRICS
# =========================
def compute_metrics(gt, preds):
    TP = FP = FN = 0
    tp_ious = []

    frames = sorted(set(gt) | set(preds))

    for f in frames:
        g = gt.get(f)
        p = preds.get(f)

        if g and p:
            iou = compute_iou(g, p)
            if iou >= 0.5:
                TP += 1
                tp_ious.append(iou)
            else:
                FP += 1
        elif g:
            FN += 1
        elif p:
            FP += 1

    precision = TP / (TP + FP + 1e-6)
    recall = TP / (TP + FN + 1e-6)
    f1 = 2 * precision * recall / (precision + recall + 1e-6)
    miou = np.mean(tp_ious) if tp_ious else 0

    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "iou": miou,
        "TP": TP,
        "FP": FP,
        "FN": FN,
        "tp_ious": tp_ious
    }

# =========================
# MAIN
# =========================
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()

    client = ZMQTrackerClient(SERVER_ADDRESS)

    sequences = find_sequences(DATASET_ROOT)
    print(f"\n✅ Found {len(sequences)} sequences\n")

    all_results = {}

    # 🔥 GLOBAL ACCUMULATORS
    global_TP = 0
    global_FP = 0
    global_FN = 0
    global_ious = []

    for seq_path, gt_file in tqdm(sequences, desc="Sequences"):
        name = seq_path.replace(DATASET_ROOT, "").replace("\\", "_").strip("_")
        print(f"\n📂 {name}")

        frames = load_frames(seq_path)
        if len(frames) == 0:
            print("❌ No frames")
            continue

        gt = load_gt(gt_file)["0"]

        try:
            preds = track(frames, gt, client, args.show)

            if len(preds) == 0:
                print("⚠️ No predictions")
                continue

            metrics = compute_metrics(gt, preds)

            # Save per-sequence
            all_results[name] = {
                "precision": metrics["precision"],
                "recall": metrics["recall"],
                "f1": metrics["f1"],
                "iou": metrics["iou"]
            }

            # 🔥 accumulate global
            global_TP += metrics["TP"]
            global_FP += metrics["FP"]
            global_FN += metrics["FN"]
            global_ious.extend(metrics["tp_ious"])

        except Exception as e:
            print(f"❌ Error in {name}: {e}")
            continue

    # =========================
    # FINAL OVERALL METRICS
    # =========================
    overall_precision = global_TP / (global_TP + global_FP + 1e-6)
    overall_recall = global_TP / (global_TP + global_FN + 1e-6)
    overall_f1 = 2 * overall_precision * overall_recall / (overall_precision + overall_recall + 1e-6)
    overall_iou = np.mean(global_ious) if global_ious else 0

    final_output = {
        "per_sequence": all_results,
        "overall": {
            "precision": overall_precision,
            "recall": overall_recall,
            "f1": overall_f1,
            "iou": overall_iou,
            "TP": global_TP,
            "FP": global_FP,
            "FN": global_FN
        }
    }

    with open("results_otb.json", "w") as f:
        json.dump(final_output, f, indent=4)

    client.close()
    print("\n✅ DONE")


if __name__ == "__main__":
    main()