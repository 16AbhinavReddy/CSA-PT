# import json

# # =========================
# # LOAD RESULTS
# # =========================
# with open("results_custom_tracker.json") as f:
#     data = json.load(f)

# # =========================
# # METRIC FUNCTION
# # =========================
# def compute_metrics(TP, FP, FN):
#     precision = TP / (TP + FP + 1e-6)
#     recall = TP / (TP + FN + 1e-6)
#     f1 = 2 * precision * recall / (precision + recall + 1e-6)
#     return {
#         "precision": precision,
#         "recall": recall,
#         "f1": f1,
#         "TP": TP,
#         "FP": FP,
#         "FN": FN
#     }

# # =========================
# # 1️⃣ PER VIDEO
# # =========================
# per_video = {}

# for video, suspects in data.items():
#     TP = FP = FN = 0

#     for s in suspects.values():
#         TP += s["TP"]
#         FP += s["FP"]
#         FN += s["FN"]

#     per_video[video] = compute_metrics(TP, FP, FN)

# # =========================
# # 2️⃣ PER SUSPECT (ACROSS VIDEOS)
# # =========================
# per_suspect = {}

# for video, suspects in data.items():
#     for name, s in suspects.items():
#         if name not in per_suspect:
#             per_suspect[name] = {"TP": 0, "FP": 0, "FN": 0}

#         per_suspect[name]["TP"] += s["TP"]
#         per_suspect[name]["FP"] += s["FP"]
#         per_suspect[name]["FN"] += s["FN"]

# # compute metrics
# for name in per_suspect:
#     TP = per_suspect[name]["TP"]
#     FP = per_suspect[name]["FP"]
#     FN = per_suspect[name]["FN"]
#     per_suspect[name] = compute_metrics(TP, FP, FN)

# # =========================
# # 3️⃣ GLOBAL METRICS
# # =========================
# TP = FP = FN = 0

# for video in data.values():
#     for s in video.values():
#         TP += s["TP"]
#         FP += s["FP"]
#         FN += s["FN"]

# global_metrics = compute_metrics(TP, FP, FN)

# # =========================
# # SAVE OUTPUT
# # =========================
# output = {
#     "per_video": per_video,
#     "per_suspect": per_suspect,
#     "global": global_metrics
# }

# with open("aggregated_metrics.json", "w") as f:
#     json.dump(output, f, indent=4)

# print("✅ Aggregation complete. Saved to aggregated_metrics.json")


import json

# =========================
# LOAD RESULTS
# =========================
with open("results_custom_tracker.json") as f:
    data = json.load(f)

# =========================
# METRIC FUNCTION
# =========================
def compute_metrics(TP, FP, FN, iou_sum):
    precision = TP / (TP + FP + 1e-6)
    recall = TP / (TP + FN + 1e-6)
    f1 = 2 * precision * recall / (precision + recall + 1e-6)

    # weighted IoU
    iou = iou_sum / (TP + 1e-6)

    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "iou": iou,
        "TP": TP,
        "FP": FP,
        "FN": FN
    }

# =========================
# 1️⃣ PER VIDEO
# =========================
per_video = {}

for video, suspects in data.items():
    TP = FP = FN = 0
    iou_sum = 0.0

    for s in suspects.values():
        TP += s["TP"]
        FP += s["FP"]
        FN += s["FN"]

        # weighted IoU accumulation
        iou_sum += s["iou"] * s["TP"]

    per_video[video] = compute_metrics(TP, FP, FN, iou_sum)

# =========================
# 2️⃣ PER SUSPECT (ACROSS VIDEOS)
# =========================
per_suspect = {}

for video, suspects in data.items():
    for name, s in suspects.items():
        if name not in per_suspect:
            per_suspect[name] = {
                "TP": 0,
                "FP": 0,
                "FN": 0,
                "iou_sum": 0.0
            }

        per_suspect[name]["TP"] += s["TP"]
        per_suspect[name]["FP"] += s["FP"]
        per_suspect[name]["FN"] += s["FN"]
        per_suspect[name]["iou_sum"] += s["iou"] * s["TP"]

# compute per suspect metrics
for name in per_suspect:
    TP = per_suspect[name]["TP"]
    FP = per_suspect[name]["FP"]
    FN = per_suspect[name]["FN"]
    iou_sum = per_suspect[name]["iou_sum"]

    per_suspect[name] = compute_metrics(TP, FP, FN, iou_sum)

# =========================
# 3️⃣ GLOBAL METRICS
# =========================
TP = FP = FN = 0
iou_sum = 0.0

for video in data.values():
    for s in video.values():
        TP += s["TP"]
        FP += s["FP"]
        FN += s["FN"]
        iou_sum += s["iou"] * s["TP"]

global_metrics = compute_metrics(TP, FP, FN, iou_sum)

# =========================
# SAVE OUTPUT
# =========================
output = {
    "per_video": per_video,
    "per_suspect": per_suspect,
    "global": global_metrics
}

with open("aggregated_metrics.json", "w") as f:
    json.dump(output, f, indent=4)

print("✅ Aggregation complete with IoU (weighted). Saved to aggregated_metrics.json")