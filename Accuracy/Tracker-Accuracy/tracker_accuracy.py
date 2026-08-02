import argparse
import json
import os
import re
from multiprocessing import Pool, cpu_count

import cv2
import numpy as np
from tqdm import tqdm


TRACKERS = ["MIL", "KCF", "CSRT", "MOSSE", "BOOSTING", "TLD", "MEDIANFLOW"]

OUTPUT_DIR = "outputs"
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Keep this command list aligned with REID-Accuracy/accuracyscript.py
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


def load_gt(gt_file):
    gt = {}
    with open(gt_file) as f:
        for line in f:
            match = re.search(r"ID:\s*(\w+).*BBOX:\s*\((.*?)\).*Frame No:\s*(\d+)", line)
            if not match:
                continue

            sid = match.group(1)
            bbox = list(map(int, match.group(2).split(",")))
            frame_no = int(match.group(3))

            gt.setdefault(sid, {})
            gt[sid][frame_no] = bbox
    return gt


def create_tracker(name):
    return {
        "MIL": cv2.legacy.TrackerMIL_create,
        "KCF": cv2.legacy.TrackerKCF_create,
        "CSRT": cv2.legacy.TrackerCSRT_create,
        "MOSSE": cv2.legacy.TrackerMOSSE_create,
        "BOOSTING": cv2.legacy.TrackerBoosting_create,
        "TLD": cv2.legacy.TrackerTLD_create,
        "MEDIANFLOW": cv2.legacy.TrackerMedianFlow_create,
    }[name]()


def save_detections(preds, video_idx):
    for tracker_name, tracker_preds in preds.items():
        tracker_dir = os.path.join(OUTPUT_DIR, tracker_name)
        os.makedirs(tracker_dir, exist_ok=True)

        file_path = os.path.join(tracker_dir, f"video_{video_idx}.txt")
        with open(file_path, "w") as f:
            for sid, frame_preds in tracker_preds.items():
                for frame_id, bbox in frame_preds.items():
                    x1, y1, x2, y2 = bbox
                    f.write(f"ID: {sid} BBOX: ({x1},{y1},{x2},{y2}) Frame No: {frame_id}\n")


def build_intervals(gt):
    intervals = {}
    for sid, gt_frames in gt.items():
        frames_sorted = sorted(gt_frames.keys())
        if not frames_sorted:
            continue
        intervals[sid] = {
            "start": frames_sorted[0],
            "end": frames_sorted[-1],
        }
    return intervals


def init_suspect_trackers(frame, gt, sid, start_frame):
    x1, y1, x2, y2 = gt[sid][start_frame]
    bbox_xywh = (x1, y1, x2 - x1, y2 - y1)

    trackers = {}
    for tracker_name in TRACKERS:
        tracker = create_tracker(tracker_name)
        tracker.init(frame, bbox_xywh)
        trackers[tracker_name] = tracker
    return trackers


def process_video(video, gt, show=False):
    preds = {tracker_name: {} for tracker_name in TRACKERS}
    intervals = build_intervals(gt)
    if not intervals:
        return preds

    min_start = min(info["start"] for info in intervals.values())
    max_end = max(info["end"] for info in intervals.values())

    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        return preds

    active_trackers = {}
    frame_id = 0

    while frame_id <= max_end:
        ret, frame = cap.read()
        if not ret:
            break

        if frame_id < min_start:
            frame_id += 1
            continue

        frame_to_show = frame.copy() if show else None

        for sid, info in intervals.items():
            if info["start"] == frame_id:
                active_trackers[sid] = init_suspect_trackers(frame, gt, sid, frame_id)

        expired_suspects = []
        for sid, suspect_trackers in active_trackers.items():
            info = intervals[sid]
            if frame_id > info["end"]:
                expired_suspects.append(sid)
                continue

            for tracker_name, tracker in suspect_trackers.items():
                ok, box = tracker.update(frame)
                if not ok:
                    continue

                x, y, w, h = map(int, box)
                preds[tracker_name].setdefault(sid, {})
                preds[tracker_name][sid][frame_id] = [x, y, x + w, y + h]

                if show:
                    cv2.rectangle(frame_to_show, (x, y), (x + w, y + h), (0, 255, 0), 2)
                    cv2.putText(
                        frame_to_show,
                        f"{tracker_name}-{sid}",
                        (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        1,
                        (0, 255, 0),
                        2,
                    )

        for sid in expired_suspects:
            active_trackers.pop(sid, None)

        if show and frame_to_show is not None:
            cv2.imshow(os.path.basename(video), frame_to_show)
            if cv2.waitKey(1) & 0xFF == 27:
                break

        frame_id += 1

    cap.release()
    if show:
        cv2.destroyAllWindows()

    return preds


def compute_metrics(gt, preds):
    results = {}

    for tracker_name, tracker_preds in preds.items():
        results[tracker_name] = {}

        for sid, gt_frames in gt.items():
            pred_frames = tracker_preds.get(sid, {})

            tp = fp = fn = 0
            tp_ious = []
            eval_frames = sorted(set(gt_frames) | set(pred_frames))

            for frame_id in eval_frames:
                gt_box = gt_frames.get(frame_id)
                pred_box = pred_frames.get(frame_id)

                if gt_box and pred_box:
                    iou = compute_iou(gt_box, pred_box)

                    if iou >= 0.5:
                        tp += 1
                        tp_ious.append(iou)
                    else:
                        fp += 1

                elif gt_box:
                    fn += 1
                elif pred_box:
                    fp += 1

            precision = tp / (tp + fp + 1e-6)
            recall = tp / (tp + fn + 1e-6)
            f1 = 2 * precision * recall / (precision + recall + 1e-6)
            miou = np.mean(tp_ious) if tp_ious else 0.0

            results[tracker_name][sid] = {
                "precision": precision,
                "recall": recall,
                "f1": f1,
                "iou": miou,
                "TP": tp,
                "FP": fp,
                "FN": fn,
            }

    return results


def run_video(args):
    video_idx, cmd, show = args

    video = cmd["video"]
    gt = load_gt(cmd["gt"])
    preds = process_video(video, gt, show)

    save_detections(preds, video_idx)
    metrics = compute_metrics(gt, preds)
    return (f"video_{video_idx}", metrics)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()

    pool_args = [(i, cmd, args.show) for i, cmd in enumerate(COMMANDS)]
    num_workers = min(cpu_count(), len(pool_args))

    results = []
    with Pool(num_workers) as pool:
        for res in tqdm(
            pool.imap_unordered(run_video, pool_args, chunksize=1),
            total=len(pool_args),
            desc="Processing Videos",
        ):
            results.append(res)

    with open("full_results.json", "w") as f:
        json.dump(dict(results), f, indent=4)

    print("\nDone")


if __name__ == "__main__":
    main()
