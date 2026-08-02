# import cv2
# import os
# import re
# import json
# import numpy as np
# import argparse
# from tqdm import tqdm

# # =========================
# # CONFIG
# # =========================
# DATASET_ROOT = r"C:\Users\Vipin Gautam.DESKTOP-CEOJEBC\Downloads\OTB50-20260504T153431Z-3-001\OTB50"

# TRACKERS = [
#     "CSRT",
#     "KCF",
#     "MIL",
#     "MOSSE",
#     "MEDIANFLOW",
#     "BOOSTING",
#     "TLD"
# ]

# # =========================
# # FIND SEQUENCES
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
# # LOAD GT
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

#     return gt


# # =========================
# # CREATE TRACKER
# # =========================
# def create_tracker(name):

#     tracker_map = {

#         "CSRT": cv2.legacy.TrackerCSRT_create,
#         "KCF": cv2.legacy.TrackerKCF_create,
#         "MIL": cv2.legacy.TrackerMIL_create,
#         "MOSSE": cv2.legacy.TrackerMOSSE_create,
#         "MEDIANFLOW": cv2.legacy.TrackerMedianFlow_create,
#         "BOOSTING": cv2.legacy.TrackerBoosting_create,
#         "TLD": cv2.legacy.TrackerTLD_create,

#     }

#     return tracker_map[name]()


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
# # RUN ALL TRACKERS TOGETHER
# # =========================
# def run_all_trackers(
#     frames,
#     gt_frames,
#     show=False
# ):

#     tracker_preds = {
#         tracker_name: {}
#         for tracker_name in TRACKERS
#     }

#     if not gt_frames:
#         return tracker_preds

#     start = min(gt_frames.keys())
#     end = max(gt_frames.keys())

#     end = min(end, len(frames))

#     init_frame = cv2.imread(frames[start - 1])

#     if init_frame is None:
#         return tracker_preds

#     x1, y1, x2, y2 = gt_frames[start]

#     bbox = (
#         x1,
#         y1,
#         x2 - x1,
#         y2 - y1
#     )

#     # =========================
#     # INIT ALL TRACKERS
#     # =========================
#     trackers = {}

#     for tracker_name in TRACKERS:

#         try:

#             tracker = create_tracker(tracker_name)

#             tracker.init(init_frame, bbox)

#             trackers[tracker_name] = tracker

#         except Exception as e:

#             print(f"Failed init {tracker_name}: {e}")

#     # =========================
#     # FRAME LOOP
#     # =========================
#     for fid in tqdm(
#         range(start, end + 1),
#         leave=False
#     ):

#         if fid - 1 >= len(frames):
#             continue

#         frame = cv2.imread(frames[fid - 1])

#         if frame is None:
#             continue

#         vis = frame.copy()

#         # =========================
#         # GT BOX
#         # =========================
#         if fid in gt_frames:

#             gx1, gy1, gx2, gy2 = gt_frames[fid]

#             cv2.rectangle(
#                 vis,
#                 (gx1, gy1),
#                 (gx2, gy2),
#                 (0,255,0),
#                 3
#             )

#             cv2.putText(
#                 vis,
#                 "GT",
#                 (gx1, gy1 - 10),
#                 cv2.FONT_HERSHEY_SIMPLEX,
#                 0.8,
#                 (0,255,0),
#                 2
#             )

#         # =========================
#         # UPDATE ALL TRACKERS
#         # =========================
#         y_text = 30

#         for tracker_name, tracker in trackers.items():

#             try:

#                 success, box = tracker.update(frame)

#                 if success:

#                     x, y, w, h = map(int, box)

#                     px1 = x
#                     py1 = y
#                     px2 = x + w
#                     py2 = y + h

#                     tracker_preds[tracker_name][fid] = [
#                         px1,
#                         py1,
#                         px2,
#                         py2
#                     ]

#                     # =========================
#                     # DRAW PREDICTION
#                     # =========================
#                     if show:

#                         cv2.rectangle(
#                             vis,
#                             (px1, py1),
#                             (px2, py2),
#                             (0,0,255),
#                             2
#                         )

#                         iou = 0

#                         if fid in gt_frames:
#                             iou = compute_iou(
#                                 gt_frames[fid],
#                                 tracker_preds[tracker_name][fid]
#                             )

#                         cv2.putText(
#                             vis,
#                             f"{tracker_name} IOU:{iou:.2f}",
#                             (20, y_text),
#                             cv2.FONT_HERSHEY_SIMPLEX,
#                             0.6,
#                             (255,255,255),
#                             2
#                         )

#                         y_text += 25

#             except Exception as e:

#                 print(f"{tracker_name} failed: {e}")

#         # =========================
#         # SHOW
#         # =========================
#         if show:

#             cv2.putText(
#                 vis,
#                 f"Frame: {fid}",
#                 (20, y_text + 20),
#                 cv2.FONT_HERSHEY_SIMPLEX,
#                 0.8,
#                 (255,255,255),
#                 2
#             )

#             cv2.imshow(
#                 "ALL TRACKERS",
#                 vis
#             )

#             key = cv2.waitKey(1)

#             if key == 27:
#                 break

#     cv2.destroyAllWindows()

#     return tracker_preds


# # =========================
# # METRICS
# # EXACT SAME AS OLD SCRIPT
# # =========================
# def compute_metrics(gt, preds):

#     TP = 0
#     FP = 0
#     FN = 0

#     tp_ious = []

#     frames = sorted(set(gt) | set(preds))

#     for fid in frames:

#         g = gt.get(fid)
#         p = preds.get(fid)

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

#     f1 = (
#         2 * precision * recall
#         /
#         (precision + recall + 1e-6)
#     )

#     miou = np.mean(tp_ious) if tp_ious else 0

#     return {
#         "precision": precision,
#         "recall": recall,
#         "f1": f1,
#         "iou": miou,
#         "TP": TP,
#         "FP": FP,
#         "FN": FN,
#         "tp_ious": tp_ious
#     }


# # =========================
# # MAIN
# # =========================
# def main():

#     parser = argparse.ArgumentParser()

#     parser.add_argument(
#         "--show",
#         action="store_true"
#     )

#     args = parser.parse_args()

#     sequences = find_sequences(DATASET_ROOT)

#     print(f"\nFound {len(sequences)} sequences\n")

#     final_output = {}

#     # =========================
#     # GLOBAL RESULTS
#     # =========================
#     global_results = {}

#     for tracker_name in TRACKERS:

#         global_results[tracker_name] = {

#             "TP": 0,
#             "FP": 0,
#             "FN": 0,
#             "ious": [],
#             "per_sequence": {}

#         }

#     # =========================
#     # PROCESS SEQUENCES
#     # =========================
#     for seq_path, gt_file in tqdm(
#         sequences,
#         desc="Sequences"
#     ):

#         name = (
#             seq_path
#             .replace(DATASET_ROOT, "")
#             .replace("\\", "_")
#             .strip("_")
#         )

#         print(f"\n{name}")

#         frames = load_frames(seq_path)

#         if len(frames) == 0:
#             continue

#         gt = load_gt(gt_file)

#         try:

#             all_preds = run_all_trackers(
#                 frames,
#                 gt,
#                 show=args.show
#             )

#             # =========================
#             # EVALUATE EACH TRACKER
#             # =========================
#             for tracker_name in TRACKERS:

#                 preds = all_preds[tracker_name]

#                 metrics = compute_metrics(
#                     gt,
#                     preds
#                 )

#                 global_results[tracker_name]["TP"] += metrics["TP"]
#                 global_results[tracker_name]["FP"] += metrics["FP"]
#                 global_results[tracker_name]["FN"] += metrics["FN"]

#                 global_results[tracker_name]["ious"].extend(
#                     metrics["tp_ious"]
#                 )

#                 global_results[tracker_name]["per_sequence"][name] = {

#                     "precision": metrics["precision"],
#                     "recall": metrics["recall"],
#                     "f1": metrics["f1"],
#                     "iou": metrics["iou"]

#                 }

#                 print(
#                     f"{tracker_name} | "
#                     f"F1={metrics['f1']:.4f} "
#                     f"IOU={metrics['iou']:.4f}"
#                 )

#         except Exception as e:

#             print(f"Error in {name}: {e}")

#     # =========================
#     # FINAL AGGREGATION
#     # =========================
#     for tracker_name in TRACKERS:

#         TP = global_results[tracker_name]["TP"]
#         FP = global_results[tracker_name]["FP"]
#         FN = global_results[tracker_name]["FN"]

#         ious = global_results[tracker_name]["ious"]

#         precision = TP / (TP + FP + 1e-6)

#         recall = TP / (TP + FN + 1e-6)

#         f1 = (
#             2 * precision * recall
#             /
#             (precision + recall + 1e-6)
#         )

#         miou = np.mean(ious) if ious else 0

#         final_output[tracker_name] = {

#             "per_sequence":
#                 global_results[tracker_name]["per_sequence"],

#             "overall": {

#                 "precision": precision,
#                 "recall": recall,
#                 "f1": f1,
#                 "iou": miou,

#                 "TP": TP,
#                 "FP": FP,
#                 "FN": FN
#             }
#         }

#     # =========================
#     # SAVE
#     # =========================
#     with open(
#         "all_trackers_results.json",
#         "w"
#     ) as f:

#         json.dump(
#             final_output,
#             f,
#             indent=4
#         )

#     # =========================
#     # PRINT FINAL
#     # =========================
#     print("\n====================================")
#     print("FINAL RESULTS")
#     print("====================================")

#     for tracker_name in TRACKERS:

#         print(f"\n{tracker_name}")

#         print(json.dumps(
#             final_output[tracker_name]["overall"],
#             indent=4
#         ))

#     print("\nSaved: all_trackers_results.json")


# if __name__ == "__main__":
#     main()


import cv2
import os
import re
import json
import numpy as np
import argparse
from tqdm import tqdm

# =========================
# CONFIG
# =========================
DATASET_ROOT = r"C:\Users\Vipin Gautam.DESKTOP-CEOJEBC\Downloads\OTB50-20260504T153431Z-3-001\OTB50"

TRACKERS = [
    "CSRT",
    "KCF",
    "MIL",
    "MOSSE",
    "MEDIANFLOW",
    "BOOSTING",
    "TLD"
]

# =========================
# ALLOWED SEQUENCES ONLY
# =========================
VALID_SEQUENCES = {

    "Couple_Couple",
    "Crowds_Crowds",
    "Human6_Human6",
    "Jump_Jump",
    "Singer2_Singer2",
    "Skating1_Skating1",
    "Skating2_Skating2",
    "Walking2_Walking2",
    "Woman_Woman"

}

# =========================
# FIND VALID SEQUENCES
# PREVENT __MACOSX
# =========================
def find_sequences(root_path):

    sequences = []

    for root, dirs, files in os.walk(root_path):

        # REMOVE MACOSX DIRS
        dirs[:] = [
            d for d in dirs
            if "__MACOSX" not in d
        ]

        # SKIP MACOSX PATHS
        if "__MACOSX" in root:
            continue

        img_path = os.path.join(root, "img")

        gt_file = None

        for f in files:

            if "groundtruth" in f.lower():

                gt_file = os.path.join(root, f)
                break

        if os.path.exists(img_path) and gt_file:

            seq_name = (
                root
                .replace(DATASET_ROOT, "")
                .replace("\\", "_")
                .strip("_")
            )

            # ONLY ALLOWED SEQUENCES
            if seq_name in VALID_SEQUENCES:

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

    return gt


# =========================
# CREATE TRACKER
# =========================
def create_tracker(name):

    tracker_map = {

        "CSRT": cv2.legacy.TrackerCSRT_create,
        "KCF": cv2.legacy.TrackerKCF_create,
        "MIL": cv2.legacy.TrackerMIL_create,
        "MOSSE": cv2.legacy.TrackerMOSSE_create,
        "MEDIANFLOW": cv2.legacy.TrackerMedianFlow_create,
        "BOOSTING": cv2.legacy.TrackerBoosting_create,
        "TLD": cv2.legacy.TrackerTLD_create,

    }

    return tracker_map[name]()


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
# RUN ALL TRACKERS
# =========================
def run_all_trackers(
    frames,
    gt_frames,
    show=False
):

    tracker_preds = {
        tracker_name: {}
        for tracker_name in TRACKERS
    }

    if not gt_frames:
        return tracker_preds

    start = min(gt_frames.keys())
    end = max(gt_frames.keys())

    end = min(end, len(frames))

    init_frame = cv2.imread(frames[start - 1])

    if init_frame is None:
        return tracker_preds

    x1, y1, x2, y2 = gt_frames[start]

    bbox = (
        x1,
        y1,
        x2 - x1,
        y2 - y1
    )

    trackers = {}

    # =========================
    # INIT TRACKERS
    # =========================
    for tracker_name in TRACKERS:

        try:

            tracker = create_tracker(tracker_name)

            tracker.init(init_frame, bbox)

            trackers[tracker_name] = tracker

        except Exception as e:

            print(f"Init failed {tracker_name}: {e}")

    # =========================
    # FRAME LOOP
    # =========================
    for fid in tqdm(
        range(start, end + 1),
        leave=False
    ):

        if fid - 1 >= len(frames):
            continue

        frame = cv2.imread(frames[fid - 1])

        if frame is None:
            continue

        vis = frame.copy()

        # GT
        if fid in gt_frames:

            gx1, gy1, gx2, gy2 = gt_frames[fid]

            cv2.rectangle(
                vis,
                (gx1, gy1),
                (gx2, gy2),
                (0,255,0),
                3
            )

        y_text = 30

        # =========================
        # UPDATE TRACKERS
        # =========================
        for tracker_name, tracker in trackers.items():

            try:

                success, box = tracker.update(frame)

                if success:

                    x, y, w, h = map(int, box)

                    # INVALID BOX CHECK
                    if w <= 0 or h <= 0:
                        continue

                    px1 = x
                    py1 = y
                    px2 = x + w
                    py2 = y + h

                    # OUT OF FRAME CHECK
                    if (
                        px2 <= 0 or
                        py2 <= 0 or
                        px1 >= frame.shape[1] or
                        py1 >= frame.shape[0]
                    ):
                        continue

                    tracker_preds[tracker_name][fid] = [
                        px1,
                        py1,
                        px2,
                        py2
                    ]

                    # =========================
                    # VISUALIZATION
                    # =========================
                    if show:

                        cv2.rectangle(
                            vis,
                            (px1, py1),
                            (px2, py2),
                            (0,0,255),
                            2
                        )

                        iou = 0

                        if fid in gt_frames:

                            iou = compute_iou(
                                gt_frames[fid],
                                tracker_preds[tracker_name][fid]
                            )

                        cv2.putText(
                            vis,
                            f"{tracker_name} IOU:{iou:.2f}",
                            (20, y_text),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.6,
                            (255,255,255),
                            2
                        )

                        y_text += 25

            except:
                continue

        if show:

            cv2.putText(
                vis,
                f"Frame: {fid}",
                (20, y_text + 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (255,255,255),
                2
            )

            cv2.imshow(
                "ALL TRACKERS",
                vis
            )

            key = cv2.waitKey(1)

            if key == 27:
                break

    cv2.destroyAllWindows()

    return tracker_preds


# =========================
# METRICS
# EXACT SAME AS OLD SCRIPT
# =========================
def compute_metrics(gt, preds):

    TP = 0
    FP = 0
    FN = 0

    tp_ious = []

    frames = sorted(set(gt) | set(preds))

    for fid in frames:

        g = gt.get(fid)
        p = preds.get(fid)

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

    f1 = (
        2 * precision * recall
        /
        (precision + recall + 1e-6)
    )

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

    parser.add_argument(
        "--show",
        action="store_true"
    )

    args = parser.parse_args()

    sequences = find_sequences(DATASET_ROOT)

    print(f"\nVALID SEQUENCES FOUND: {len(sequences)}\n")

    final_output = {}

    global_results = {}

    for tracker_name in TRACKERS:

        global_results[tracker_name] = {

            "TP": 0,
            "FP": 0,
            "FN": 0,

            "ious": [],

            "per_sequence": {}

        }

    # =========================
    # PROCESS
    # =========================
    for seq_path, gt_file in tqdm(
        sequences,
        desc="Sequences"
    ):

        name = (
            seq_path
            .replace(DATASET_ROOT, "")
            .replace("\\", "_")
            .strip("_")
        )

        print(f"\n{name}")

        frames = load_frames(seq_path)

        if len(frames) == 0:
            continue

        gt = load_gt(gt_file)

        try:

            all_preds = run_all_trackers(
                frames,
                gt,
                show=args.show
            )

            # =========================
            # METRICS
            # =========================
            for tracker_name in TRACKERS:

                preds = all_preds[tracker_name]

                metrics = compute_metrics(
                    gt,
                    preds
                )

                global_results[tracker_name]["TP"] += metrics["TP"]

                global_results[tracker_name]["FP"] += metrics["FP"]

                global_results[tracker_name]["FN"] += metrics["FN"]

                global_results[tracker_name]["ious"].extend(
                    metrics["tp_ious"]
                )

                global_results[tracker_name]["per_sequence"][name] = {

                    "precision": metrics["precision"],
                    "recall": metrics["recall"],
                    "f1": metrics["f1"],
                    "iou": metrics["iou"]

                }

                print(
                    f"{tracker_name} | "
                    f"F1={metrics['f1']:.4f} | "
                    f"IOU={metrics['iou']:.4f}"
                )

        except Exception as e:

            print(f"ERROR: {name}: {e}")

    # =========================
    # FINAL
    # =========================
    for tracker_name in TRACKERS:

        TP = global_results[tracker_name]["TP"]
        FP = global_results[tracker_name]["FP"]
        FN = global_results[tracker_name]["FN"]

        ious = global_results[tracker_name]["ious"]

        precision = TP / (TP + FP + 1e-6)

        recall = TP / (TP + FN + 1e-6)

        f1 = (
            2 * precision * recall
            /
            (precision + recall + 1e-6)
        )

        miou = np.mean(ious) if ious else 0

        final_output[tracker_name] = {

            "per_sequence":
                global_results[tracker_name]["per_sequence"],

            "overall": {

                "precision": precision,
                "recall": recall,
                "f1": f1,
                "iou": miou,

                "TP": TP,
                "FP": FP,
                "FN": FN
            }
        }

    # =========================
    # SAVE
    # =========================
    with open(
        "all_trackers_results_clean.json",
        "w"
    ) as f:

        json.dump(
            final_output,
            f,
            indent=4
        )

    print("\n===================================")
    print("DONE")
    print("Saved: all_trackers_results_clean.json")
    print("===================================")


if __name__ == "__main__":
    main()