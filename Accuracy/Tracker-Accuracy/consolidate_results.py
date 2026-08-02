import json
import numpy as np

INPUT_FILE = "full_results.json"

def consolidate_metrics(data):
    tracker_totals = {}

    for video in data:
        for tracker in data[video]:
            if tracker not in tracker_totals:
                tracker_totals[tracker] = {
                    "TP": 0,
                    "FP": 0,
                    "FN": 0,
                    "ious": []
                }

            for sid in data[video][tracker]:
                entry = data[video][tracker][sid]

                tracker_totals[tracker]["TP"] += entry["TP"]
                tracker_totals[tracker]["FP"] += entry["FP"]
                tracker_totals[tracker]["FN"] += entry["FN"]
                tracker_totals[tracker]["ious"].append(entry["iou"])

    # compute final metrics
    final_results = {}

    for tracker in tracker_totals:
        TP = tracker_totals[tracker]["TP"]
        FP = tracker_totals[tracker]["FP"]
        FN = tracker_totals[tracker]["FN"]
        ious = tracker_totals[tracker]["ious"]

        precision = TP / (TP + FP + 1e-6)
        recall = TP / (TP + FN + 1e-6)
        f1 = 2 * precision * recall / (precision + recall + 1e-6)
        miou = np.mean(ious) if len(ious) > 0 else 0.0

        final_results[tracker] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "iou": miou,
            "TP": TP,
            "FP": FP,
            "FN": FN
        }

    return final_results


if __name__ == "__main__":
    with open(INPUT_FILE, "r") as f:
        data = json.load(f)

    results = consolidate_metrics(data)

    print("\n===== FINAL TRACKER PERFORMANCE =====\n")
    for tracker, metrics in results.items():
        print(f"{tracker}:")
        for k, v in metrics.items():
            print(f"  {k}: {v:.6f}" if isinstance(v, float) else f"  {k}: {v}")
        print()

    with open("tracker_summary.json", "w") as f:
        json.dump(results, f, indent=4)

    print("✅ Saved to tracker_summary.json")