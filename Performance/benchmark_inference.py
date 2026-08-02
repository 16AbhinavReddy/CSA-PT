# # import argparse
# # import csv
# # import json
# # import math
# # import os
# # import sys
# # import time
# # from pathlib import Path
# # from typing import List, Optional, Sequence, Tuple

# # REPO_ROOT = Path(__file__).resolve().parents[1]
# # sys.path.insert(0, str(REPO_ROOT))

# # ULTRALYTICS_SETTINGS_DIR = REPO_ROOT / "Performance" / "benchmark_outputs" / "ultralytics_settings"
# # ULTRALYTICS_SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
# # os.environ.setdefault("YOLO_CONFIG_DIR", str(ULTRALYTICS_SETTINGS_DIR))

# # import cv2
# # import matplotlib.pyplot as plt
# # import numpy as np
# # import torch
# # from PIL import Image
# # from ultralytics import YOLO

# # from servermodules.modifiedalignedreid import Aligned_Reid_class


# # def parse_args() -> argparse.Namespace:
# #     parser = argparse.ArgumentParser(
# #         description=(
# #             "Benchmark YOLO and Aligned ReID inference time on frames sampled from "
# #             "a video URL or local path for batch sizes 1..N."
# #         )
# #     )
# #     parser.add_argument("--video-url", required=True, help="Video URL, stream URL, or local video path.")
# #     parser.add_argument("--output-dir", default="Performance/benchmark_outputs", help="Directory for CSV/JSON/plots.")
# #     parser.add_argument("--config", default="serverconfig.json", help="Path to server config JSON.")
# #     parser.add_argument("--max-batch-size", type=int, default=60, help="Maximum batch size to benchmark.")
# #     parser.add_argument("--frame-samples", type=int, default=240, help="Number of frames to sample for YOLO timing.")
# #     parser.add_argument("--max-reid-crops", type=int, default=720, help="Maximum person crops to collect for REID timing.")
# #     parser.add_argument("--warmup-batches", type=int, default=2, help="Warmup batch passes before timing.")
# #     parser.add_argument("--sample-grid-size", type=int, default=12, help="Number of frames to show in the sample grid.")
# #     parser.add_argument("--yolo-batch-cap", type=int, default=16, help="Batch size used while extracting REID crops.")
# #     parser.add_argument("--device", default=None, help="Force device: cpu or cuda. Default selects automatically.")
# #     return parser.parse_args()


# # def ensure_ultralytics_writable(output_dir: Path) -> None:
# #     settings_dir = output_dir / "ultralytics_settings"
# #     settings_dir.mkdir(parents=True, exist_ok=True)
# #     os.environ["YOLO_CONFIG_DIR"] = str(settings_dir.resolve())


# # def load_config(config_path: Path) -> dict:
# #     with config_path.open("r", encoding="utf-8") as handle:
# #         return json.load(handle)


# # def resolve_video_source(video_url: str) -> str:
# #     path = Path(video_url)
# #     if path.exists():
# #         return str(path)

# #     capture = cv2.VideoCapture(video_url)
# #     if capture.isOpened():
# #         capture.release()
# #         return video_url
# #     capture.release()

# #     try:
# #         import yt_dlp
# #     except ImportError as exc:
# #         raise RuntimeError(
# #             "OpenCV could not open the source directly and yt-dlp is not installed. "
# #             "Use a direct video URL or install yt-dlp for YouTube-style URLs."
# #         ) from exc

# #     ydl_opts = {
# #         "quiet": True,
# #         "no_warnings": True,
# #         "format": "best[ext=mp4]/best",
# #     }
# #     with yt_dlp.YoutubeDL(ydl_opts) as ydl:
# #         info = ydl.extract_info(video_url, download=False)
# #     if "url" not in info:
# #         raise RuntimeError("yt-dlp did not return a playable video URL.")
# #     return info["url"]


# # def sample_frame_indices(frame_count: int, sample_count: int) -> List[int]:
# #     if frame_count <= 0:
# #         raise RuntimeError("Unable to determine frame count for the video source.")
# #     sample_count = max(1, min(sample_count, frame_count))
# #     return np.linspace(0, frame_count - 1, num=sample_count, dtype=int).tolist()


# # def read_frames(video_source: str, sample_count: int) -> List[np.ndarray]:
# #     capture = cv2.VideoCapture(video_source)
# #     if not capture.isOpened():
# #         raise RuntimeError(f"Failed to open video source: {video_source}")

# #     frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
# #     indices = sample_frame_indices(frame_count, sample_count)

# #     frames: List[np.ndarray] = []
# #     for idx in indices:
# #         capture.set(cv2.CAP_PROP_POS_FRAMES, idx)
# #         ok, frame = capture.read()
# #         if ok and frame is not None:
# #             frames.append(frame)
# #     capture.release()

# #     if not frames:
# #         raise RuntimeError("No frames could be read from the selected source.")
# #     return frames


# # def save_sample_grid(frames: Sequence[np.ndarray], output_path: Path, grid_items: int) -> None:
# #     selected = list(frames[: max(1, min(grid_items, len(frames)))])
# #     thumbs: List[np.ndarray] = []
# #     for frame in selected:
# #         rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
# #         thumbs.append(cv2.resize(rgb, (220, 124), interpolation=cv2.INTER_AREA))

# #     cols = min(4, len(thumbs))
# #     rows = math.ceil(len(thumbs) / cols)
# #     fig, axes = plt.subplots(rows, cols, figsize=(4 * cols, 2.6 * rows))
# #     axes_arr = np.atleast_1d(axes).reshape(rows, cols)

# #     for ax in axes_arr.flat:
# #         ax.axis("off")

# #     for ax, thumb in zip(axes_arr.flat, thumbs):
# #         ax.imshow(thumb)

# #     fig.suptitle("Sampled Frames", fontsize=14)
# #     fig.tight_layout()
# #     fig.savefig(output_path, dpi=180, bbox_inches="tight")
# #     plt.close(fig)


# # def get_device(explicit_device: Optional[str]) -> str:
# #     if explicit_device:
# #         return explicit_device
# #     return "cuda" if torch.cuda.is_available() else "cpu"


# # def sync_device(device: str) -> None:
# #     if device == "cuda" and torch.cuda.is_available():
# #         torch.cuda.synchronize()


# # def load_yolo_model(config: dict, device: str) -> YOLO:
# #     yolo_path = config.get("yolo_model_path", "./yolov8n.pt")
# #     model = YOLO(yolo_path, task="predict", verbose=False)
# #     model.to(device)
# #     return model


# # def crop_to_pil(frame: np.ndarray, box: Sequence[float]) -> Optional[Image.Image]:
# #     x1, y1, x2, y2 = map(int, box)
# #     h, w = frame.shape[:2]
# #     x1 = max(0, min(x1, w - 1))
# #     x2 = max(0, min(x2, w))
# #     y1 = max(0, min(y1, h - 1))
# #     y2 = max(0, min(y2, h))
# #     if x2 <= x1 or y2 <= y1:
# #         return None
# #     crop = frame[y1:y2, x1:x2]
# #     crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
# #     return Image.fromarray(crop)


# # def person_class_ids(model: YOLO) -> List[int]:
# #     ids: List[int] = []
# #     for idx, name in model.names.items():
# #         if str(name).lower() == "person":
# #             ids.append(int(idx))
# #     if not ids:
# #         raise RuntimeError("The YOLO model does not expose a 'person' class.")
# #     return ids


# # def collect_reid_crops(
# #     model: YOLO,
# #     frames: Sequence[np.ndarray],
# #     device: str,
# #     max_crops: int,
# #     extraction_batch_size: int,
# # ) -> List[Image.Image]:
# #     crops: List[Image.Image] = []
# #     target_ids = set(person_class_ids(model))

# #     for start in range(0, len(frames), extraction_batch_size):
# #         batch = list(frames[start:start + extraction_batch_size])
# #         results = model(batch, device=device, verbose=False)
# #         sync_device(device)
# #         for frame, result in zip(batch, results):
# #             boxes = result.boxes
# #             if boxes is None or len(boxes) == 0:
# #                 continue
# #             xyxy = boxes.xyxy.cpu().numpy()
# #             cls_ids = boxes.cls.cpu().numpy().astype(int)
# #             for box, cls_id in zip(xyxy, cls_ids):
# #                 if cls_id not in target_ids:
# #                     continue
# #                 pil_image = crop_to_pil(frame, box)
# #                 if pil_image is not None:
# #                     crops.append(pil_image)
# #                     if len(crops) >= max_crops:
# #                         return crops
# #     return crops


# # def batch_slices(items: Sequence, batch_size: int) -> List[Sequence]:
# #     usable = (len(items) // batch_size) * batch_size
# #     return [items[i:i + batch_size] for i in range(0, usable, batch_size)]


# # def benchmark_yolo(model: YOLO, frames: Sequence[np.ndarray], device: str, warmup_batches: int, max_batch_size: int) -> List[dict]:
# #     rows: List[dict] = []
# #     for batch_size in range(1, max_batch_size + 1):
# #         batches = batch_slices(frames, batch_size)
# #         if not batches:
# #             break

# #         for batch in batches[:warmup_batches]:
# #             model(list(batch), device=device, verbose=False)
# #             sync_device(device)

# #         elapsed: List[float] = []
# #         for batch in batches:
# #             start = time.perf_counter()
# #             model(list(batch), device=device, verbose=False)
# #             sync_device(device)
# #             elapsed.append(time.perf_counter() - start)

# #         avg_batch = float(np.mean(elapsed))
# #         rows.append({
# #             "batch_size": batch_size,
# #             "num_batches": len(batches),
# #             "num_items": len(batches) * batch_size,
# #             "avg_batch_time_sec": avg_batch,
# #             "avg_item_time_sec": avg_batch / batch_size,
# #             "throughput_items_per_sec": batch_size / avg_batch if avg_batch > 0 else 0.0,
# #         })
# #     return rows


# # def benchmark_reid(reid_model: Aligned_Reid_class, crops: Sequence[Image.Image], device: str, warmup_batches: int, max_batch_size: int) -> List[dict]:
# #     rows: List[dict] = []
# #     for batch_size in range(1, max_batch_size + 1):
# #         batches = batch_slices(crops, batch_size)
# #         if not batches:
# #             break

# #         for batch in batches[:warmup_batches]:
# #             reid_model.inference(list(batch))
# #             sync_device(device)

# #         elapsed: List[float] = []
# #         for batch in batches:
# #             start = time.perf_counter()
# #             reid_model.inference(list(batch))
# #             sync_device(device)
# #             elapsed.append(time.perf_counter() - start)

# #         avg_batch = float(np.mean(elapsed))
# #         rows.append({
# #             "batch_size": batch_size,
# #             "num_batches": len(batches),
# #             "num_items": len(batches) * batch_size,
# #             "avg_batch_time_sec": avg_batch,
# #             "avg_item_time_sec": avg_batch / batch_size,
# #             "throughput_items_per_sec": batch_size / avg_batch if avg_batch > 0 else 0.0,
# #         })
# #     return rows


# # def save_csv(output_path: Path, rows: Sequence[dict]) -> None:
# #     if not rows:
# #         return
# #     with output_path.open("w", newline="", encoding="utf-8") as handle:
# #         writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
# #         writer.writeheader()
# #         writer.writerows(rows)


# # def build_combined_rows(yolo_rows: Sequence[dict], reid_rows: Sequence[dict]) -> List[dict]:
# #     reid_map = {row["batch_size"]: row for row in reid_rows}
# #     merged: List[dict] = []
# #     for yolo_row in yolo_rows:
# #         batch_size = yolo_row["batch_size"]
# #         reid_row = reid_map.get(batch_size)
# #         if reid_row is None:
# #             continue
# #         merged.append({
# #             "batch_size": batch_size,
# #             "yolo_avg_batch_time_sec": yolo_row["avg_batch_time_sec"],
# #             "reid_avg_batch_time_sec": reid_row["avg_batch_time_sec"],
# #             "yolo_avg_item_time_sec": yolo_row["avg_item_time_sec"],
# #             "reid_avg_item_time_sec": reid_row["avg_item_time_sec"],
# #             "yolo_throughput_items_per_sec": yolo_row["throughput_items_per_sec"],
# #             "reid_throughput_items_per_sec": reid_row["throughput_items_per_sec"],
# #             "yolo_num_batches": yolo_row["num_batches"],
# #             "reid_num_batches": reid_row["num_batches"],
# #         })
# #     return merged


# # def save_plot(output_path: Path, combined_rows: Sequence[dict], title_suffix: str) -> None:
# #     batch_sizes = [row["batch_size"] for row in combined_rows]
# #     yolo_times_ms = [row["yolo_avg_batch_time_sec"] * 1000.0 for row in combined_rows]
# #     reid_times_ms = [row["reid_avg_batch_time_sec"] * 1000.0 for row in combined_rows]

# #     plt.figure(figsize=(11, 6.5))
# #     plt.plot(batch_sizes, yolo_times_ms, marker="o", linewidth=2, label="YOLO")
# #     plt.plot(batch_sizes, reid_times_ms, marker="s", linewidth=2, label="Aligned ReID")
# #     plt.xlabel("Batch Size")
# #     plt.ylabel("Average Batch Inference Time (ms)")
# #     plt.title(f"YOLO vs Aligned ReID Inference Time by Batch Size\n{title_suffix}")
# #     plt.grid(True, alpha=0.3)
# #     plt.legend()
# #     plt.tight_layout()
# #     plt.savefig(output_path, dpi=180)
# #     plt.close()


# # def save_summary(output_path: Path, summary: dict) -> None:
# #     with output_path.open("w", encoding="utf-8") as handle:
# #         json.dump(summary, handle, indent=2)


# # def main() -> None:
# #     args = parse_args()
# #     output_dir = Path(args.output_dir)
# #     output_dir.mkdir(parents=True, exist_ok=True)
# #     ensure_ultralytics_writable(output_dir)

# #     config = load_config(Path(args.config))
# #     device = get_device(args.device)
# #     source = resolve_video_source(args.video_url)

# #     frames = read_frames(source, args.frame_samples)
# #     save_sample_grid(frames, output_dir / "sample_frames.png", args.sample_grid_size)

# #     yolo_model = load_yolo_model(config, device)
# #     reid_model = Aligned_Reid_class()

# #     crops = collect_reid_crops(
# #         yolo_model,
# #         frames,
# #         device=device,
# #         max_crops=args.max_reid_crops,
# #         extraction_batch_size=max(1, args.yolo_batch_cap),
# #     )
# #     if not crops:
# #         raise RuntimeError("No person crops were found in the sampled frames, so REID timing cannot be measured.")

# #     yolo_rows = benchmark_yolo(yolo_model, frames, device, args.warmup_batches, args.max_batch_size)
# #     reid_rows = benchmark_reid(reid_model, crops, device, args.warmup_batches, args.max_batch_size)
# #     combined_rows = build_combined_rows(yolo_rows, reid_rows)

# #     if not combined_rows:
# #         raise RuntimeError("Combined YOLO/REID timing rows are empty.")

# #     save_csv(output_dir / "yolo_benchmark.csv", yolo_rows)
# #     save_csv(output_dir / "reid_benchmark.csv", reid_rows)
# #     save_csv(output_dir / "combined_benchmark.csv", combined_rows)

# #     title_suffix = f"Frames={len(frames)} | REID crops={len(crops)} | Device={device}"
# #     save_plot(output_dir / "benchmark_plot.png", combined_rows, title_suffix)

# #     summary = {
# #         "video_url": args.video_url,
# #         "resolved_video_source": source,
# #         "device": device,
# #         "frame_samples": len(frames),
# #         "reid_crops": len(crops),
# #         "max_batch_size": args.max_batch_size,
# #         "warmup_batches": args.warmup_batches,
# #         "outputs": {
# #             "sample_frames": str((output_dir / "sample_frames.png").resolve()),
# #             "plot": str((output_dir / "benchmark_plot.png").resolve()),
# #             "yolo_csv": str((output_dir / "yolo_benchmark.csv").resolve()),
# #             "reid_csv": str((output_dir / "reid_benchmark.csv").resolve()),
# #             "combined_csv": str((output_dir / "combined_benchmark.csv").resolve()),
# #         },
# #     }
# #     save_summary(output_dir / "benchmark_summary.json", summary)

# #     print(json.dumps(summary, indent=2))


# # if __name__ == "__main__":
# #     main()


# import argparse
# import csv
# import json
# import math
# import os
# import sys
# import time
# from pathlib import Path
# from typing import List, Optional, Sequence, Tuple

# REPO_ROOT = Path(__file__).resolve().parents[1]
# sys.path.insert(0, str(REPO_ROOT))

# ULTRALYTICS_SETTINGS_DIR = REPO_ROOT / "Performance" / "benchmark_outputs" / "ultralytics_settings"
# ULTRALYTICS_SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
# os.environ.setdefault("YOLO_CONFIG_DIR", str(ULTRALYTICS_SETTINGS_DIR))

# import cv2
# import matplotlib.pyplot as plt
# import numpy as np
# import torch
# from PIL import Image
# from ultralytics import YOLO

# from servermodules.modifiedalignedreid import Aligned_Reid_class


# def parse_args() -> argparse.Namespace:
#     parser = argparse.ArgumentParser(
#         description=(
#             "Benchmark YOLO and Aligned ReID inference time on frames sampled from "
#             "a video URL or local path for batch sizes 1..N."
#         )
#     )
#     parser.add_argument("--video-url", required=True, help="Video URL, stream URL, or local video path.")
#     parser.add_argument("--output-dir", default="Performance/benchmark_outputs", help="Directory for CSV/JSON/plots.")
#     parser.add_argument("--config", default="serverconfig.json", help="Path to server config JSON.")
#     parser.add_argument("--max-batch-size", type=int, default=40, help="Maximum batch size to benchmark.")
#     parser.add_argument("--frame-samples", type=int, default=240, help="Number of frames to sample for YOLO timing.")
#     parser.add_argument("--max-reid-crops", type=int, default=720, help="Maximum person crops to collect for REID timing.")
#     parser.add_argument("--warmup-batches", type=int, default=2, help="Warmup batch passes before timing.")
#     parser.add_argument("--sample-grid-size", type=int, default=12, help="Number of frames to show in the sample grid.")
#     parser.add_argument("--yolo-batch-cap", type=int, default=16, help="Batch size used while extracting REID crops.")
#     parser.add_argument("--device", default=None, help="Force device: cpu or cuda. Default selects automatically.")
#     return parser.parse_args()


# def ensure_ultralytics_writable(output_dir: Path) -> None:
#     settings_dir = output_dir / "ultralytics_settings"
#     settings_dir.mkdir(parents=True, exist_ok=True)
#     os.environ["YOLO_CONFIG_DIR"] = str(settings_dir.resolve())


# def load_config(config_path: Path) -> dict:
#     with config_path.open("r", encoding="utf-8") as handle:
#         return json.load(handle)


# def resolve_video_source(video_url: str) -> str:
#     path = Path(video_url)
#     if path.exists():
#         return str(path)

#     capture = cv2.VideoCapture(video_url)
#     if capture.isOpened():
#         capture.release()
#         return video_url
#     capture.release()

#     try:
#         import yt_dlp
#     except ImportError as exc:
#         raise RuntimeError(
#             "OpenCV could not open the source directly and yt-dlp is not installed. "
#             "Use a direct video URL or install yt-dlp for YouTube-style URLs."
#         ) from exc

#     ydl_opts = {
#         "quiet": True,
#         "no_warnings": True,
#         "format": "best[ext=mp4]/best",
#     }
#     with yt_dlp.YoutubeDL(ydl_opts) as ydl:
#         info = ydl.extract_info(video_url, download=False)
#     if "url" not in info:
#         raise RuntimeError("yt-dlp did not return a playable video URL.")
#     return info["url"]


# def sample_frame_indices(frame_count: int, sample_count: int) -> List[int]:
#     if frame_count <= 0:
#         raise RuntimeError("Unable to determine frame count for the video source.")
#     sample_count = max(1, min(sample_count, frame_count))
#     return np.linspace(0, frame_count - 1, num=sample_count, dtype=int).tolist()


# def read_frames(video_source: str, sample_count: int) -> List[np.ndarray]:
#     capture = cv2.VideoCapture(video_source)
#     if not capture.isOpened():
#         raise RuntimeError(f"Failed to open video source: {video_source}")

#     frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
#     indices = sample_frame_indices(frame_count, sample_count)

#     frames: List[np.ndarray] = []
#     for idx in indices:
#         capture.set(cv2.CAP_PROP_POS_FRAMES, idx)
#         ok, frame = capture.read()
#         if ok and frame is not None:
#             frames.append(frame)
#     capture.release()

#     if not frames:
#         raise RuntimeError("No frames could be read from the selected source.")
#     return frames


# def save_sample_grid(frames: Sequence[np.ndarray], output_path: Path, grid_items: int) -> None:
#     selected = list(frames[: max(1, min(grid_items, len(frames)))])
#     thumbs: List[np.ndarray] = []
#     for frame in selected:
#         rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
#         thumbs.append(cv2.resize(rgb, (220, 124), interpolation=cv2.INTER_AREA))

#     cols = min(4, len(thumbs))
#     rows = math.ceil(len(thumbs) / cols)
#     fig, axes = plt.subplots(rows, cols, figsize=(4 * cols, 2.6 * rows))
#     axes_arr = np.atleast_1d(axes).reshape(rows, cols)

#     for ax in axes_arr.flat:
#         ax.axis("off")

#     for ax, thumb in zip(axes_arr.flat, thumbs):
#         ax.imshow(thumb)

#     fig.suptitle("Sampled Frames", fontsize=14)
#     fig.tight_layout()
#     fig.savefig(output_path, dpi=180, bbox_inches="tight")
#     plt.close(fig)


# def get_device(explicit_device: Optional[str]) -> str:
#     if explicit_device:
#         return explicit_device
#     return "cuda" if torch.cuda.is_available() else "cpu"


# def sync_device(device: str) -> None:
#     if device == "cuda" and torch.cuda.is_available():
#         torch.cuda.synchronize()


# def load_yolo_model(config: dict, device: str) -> YOLO:
#     yolo_path = config.get("yolo_model_path", "./yolov8n.pt")
#     model = YOLO(yolo_path, task="predict", verbose=False)
#     model.to(device)
#     return model


# def crop_to_pil(frame: np.ndarray, box: Sequence[float]) -> Optional[Image.Image]:
#     x1, y1, x2, y2 = map(int, box)
#     h, w = frame.shape[:2]
#     x1 = max(0, min(x1, w - 1))
#     x2 = max(0, min(x2, w))
#     y1 = max(0, min(y1, h - 1))
#     y2 = max(0, min(y2, h))
#     if x2 <= x1 or y2 <= y1:
#         return None
#     crop = frame[y1:y2, x1:x2]
#     crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
#     return Image.fromarray(crop)


# def person_class_ids(model: YOLO) -> List[int]:
#     ids: List[int] = []
#     for idx, name in model.names.items():
#         if str(name).lower() == "person":
#             ids.append(int(idx))
#     if not ids:
#         raise RuntimeError("The YOLO model does not expose a 'person' class.")
#     return ids


# def collect_reid_crops(
#     model: YOLO,
#     frames: Sequence[np.ndarray],
#     device: str,
#     max_crops: int,
#     extraction_batch_size: int,
# ) -> List[Image.Image]:
#     crops: List[Image.Image] = []
#     target_ids = set(person_class_ids(model))

#     for start in range(0, len(frames), extraction_batch_size):
#         batch = list(frames[start:start + extraction_batch_size])
#         results = model(batch, device=device, verbose=False)
#         sync_device(device)
#         for frame, result in zip(batch, results):
#             boxes = result.boxes
#             if boxes is None or len(boxes) == 0:
#                 continue
#             xyxy = boxes.xyxy.cpu().numpy()
#             cls_ids = boxes.cls.cpu().numpy().astype(int)
#             for box, cls_id in zip(xyxy, cls_ids):
#                 if cls_id not in target_ids:
#                     continue
#                 pil_image = crop_to_pil(frame, box)
#                 if pil_image is not None:
#                     crops.append(pil_image)
#                     if len(crops) >= max_crops:
#                         return crops
#     return crops


# def batch_slices(items: Sequence, batch_size: int) -> List[Sequence]:
#     usable = (len(items) // batch_size) * batch_size
#     return [items[i:i + batch_size] for i in range(0, usable, batch_size)]


# def expand_to_min_count(items: Sequence, min_count: int) -> List:
#     if not items:
#         return []
#     if len(items) >= min_count:
#         return list(items)
#     repeats = math.ceil(min_count / len(items))
#     expanded = list(items) * repeats
#     return expanded[:min_count]


# def benchmark_yolo(model: YOLO, frames: Sequence[np.ndarray], device: str, warmup_batches: int, max_batch_size: int) -> List[dict]:
#     rows: List[dict] = []
#     for batch_size in range(1, max_batch_size + 1):
#         batches = batch_slices(frames, batch_size)
#         if not batches:
#             break

#         for batch in batches[:warmup_batches]:
#             model(list(batch), device=device, verbose=False)
#             sync_device(device)

#         elapsed: List[float] = []
#         for batch in batches:
#             start = time.perf_counter()
#             model(list(batch), device=device, verbose=False)
#             sync_device(device)
#             elapsed.append(time.perf_counter() - start)

#         avg_batch = float(np.mean(elapsed))
#         rows.append({"batch_size": batch_size, "avg_batch_time_sec": avg_batch})
#     return rows


# def benchmark_reid(reid_model: Aligned_Reid_class, crops: Sequence[Image.Image], device: str, warmup_batches: int, max_batch_size: int) -> List[dict]:
#     rows: List[dict] = []
#     for batch_size in range(1, max_batch_size + 1):
#         batches = batch_slices(crops, batch_size)
#         if not batches:
#             break

#         for batch in batches[:warmup_batches]:
#             reid_model.inference(list(batch))
#             sync_device(device)

#         elapsed: List[float] = []
#         for batch in batches:
#             start = time.perf_counter()
#             reid_model.inference(list(batch))
#             sync_device(device)
#             elapsed.append(time.perf_counter() - start)

#         avg_batch = float(np.mean(elapsed))
#         rows.append({"batch_size": batch_size, "avg_batch_time_sec": avg_batch})
#     return rows


# def save_csv(output_path: Path, rows: Sequence[dict]) -> None:
#     if not rows:
#         return
#     with output_path.open("w", newline="", encoding="utf-8") as handle:
#         writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
#         writer.writeheader()
#         writer.writerows(rows)


# def build_combined_rows(yolo_rows: Sequence[dict], reid_rows: Sequence[dict]) -> List[dict]:
#     reid_map = {row["batch_size"]: row for row in reid_rows}
#     merged: List[dict] = []
#     for yolo_row in yolo_rows:
#         batch_size = yolo_row["batch_size"]
#         reid_row = reid_map.get(batch_size)
#         if reid_row is None:
#             continue
#         merged.append({
#             "batch_size": batch_size,
#             "yolo_avg_batch_time_sec": yolo_row["avg_batch_time_sec"],
#             "reid_avg_batch_time_sec": reid_row["avg_batch_time_sec"],
#         })
#     return merged


# def save_plot(output_path: Path, combined_rows: Sequence[dict], title_suffix: str) -> None:
#     batch_sizes = [row["batch_size"] for row in combined_rows]
#     yolo_times_ms = [row["yolo_avg_batch_time_sec"] * 1000.0 for row in combined_rows]
#     reid_times_ms = [row["reid_avg_batch_time_sec"] * 1000.0 for row in combined_rows]

#     plt.figure(figsize=(11, 6.5))
#     plt.plot(batch_sizes, yolo_times_ms, marker="o", linewidth=2, label="YOLO")
#     plt.plot(batch_sizes, reid_times_ms, marker="s", linewidth=2, label="Aligned ReID")
#     plt.xlabel("Batch Size")
#     plt.ylabel("Average Batch Inference Time (ms)")
#     plt.title(f"YOLO vs Aligned ReID Inference Time by Batch Size\n{title_suffix}")
#     plt.grid(True, alpha=0.3)
#     plt.legend()
#     plt.tight_layout()
#     plt.savefig(output_path, dpi=180)
#     plt.close()


# def save_summary(output_path: Path, summary: dict) -> None:
#     with output_path.open("w", encoding="utf-8") as handle:
#         json.dump(summary, handle, indent=2)


# def main() -> None:
#     args = parse_args()
#     output_dir = Path(args.output_dir)
#     output_dir.mkdir(parents=True, exist_ok=True)
#     ensure_ultralytics_writable(output_dir)

#     config = load_config(Path(args.config))
#     device = get_device(args.device)
#     source = resolve_video_source(args.video_url)

#     frames = read_frames(source, args.frame_samples)
#     save_sample_grid(frames, output_dir / "sample_frames.png", args.sample_grid_size)

#     min_items_needed = max(1, args.max_batch_size)
#     frames_for_yolo = expand_to_min_count(frames, min_items_needed)

#     yolo_model = load_yolo_model(config, device)
#     reid_model = Aligned_Reid_class()

#     crops = collect_reid_crops(
#         yolo_model,
#         frames_for_yolo,
#         device=device,
#         max_crops=args.max_reid_crops,
#         extraction_batch_size=max(1, args.yolo_batch_cap),
#     )
#     if not crops:
#         raise RuntimeError("No person crops were found in the sampled frames, so REID timing cannot be measured.")

#     crops_for_reid = expand_to_min_count(crops, min_items_needed)

#     yolo_rows = benchmark_yolo(yolo_model, frames_for_yolo, device, args.warmup_batches, args.max_batch_size)
#     reid_rows = benchmark_reid(reid_model, crops_for_reid, device, args.warmup_batches, args.max_batch_size)
#     combined_rows = build_combined_rows(yolo_rows, reid_rows)

#     if not combined_rows:
#         raise RuntimeError("Combined YOLO/REID timing rows are empty.")

#     save_csv(output_dir / "yolo_benchmark.csv", yolo_rows)
#     save_csv(output_dir / "reid_benchmark.csv", reid_rows)
#     save_csv(output_dir / "combined_benchmark.csv", combined_rows)

#     title_suffix = f"Frames={len(frames)} | REID crops={len(crops)} | Device={device}"
#     save_plot(output_dir / "benchmark_plot.png", combined_rows, title_suffix)

#     summary = {
#         "video_url": args.video_url,
#         "resolved_video_source": source,
#         "device": device,
#         "frame_samples": len(frames),
#         "frames_used_for_yolo_benchmark": len(frames_for_yolo),
#         "reid_crops_found": len(crops),
#         "reid_crops_used_for_benchmark": len(crops_for_reid),
#         "max_batch_size": args.max_batch_size,
#         "warmup_batches": args.warmup_batches,
#         "outputs": {
#             "sample_frames": str((output_dir / "sample_frames.png").resolve()),
#             "plot": str((output_dir / "benchmark_plot.png").resolve()),
#             "yolo_csv": str((output_dir / "yolo_benchmark.csv").resolve()),
#             "reid_csv": str((output_dir / "reid_benchmark.csv").resolve()),
#             "combined_csv": str((output_dir / "combined_benchmark.csv").resolve()),
#         },
#     }
#     save_summary(output_dir / "benchmark_summary.json", summary)

#     print(json.dumps(summary, indent=2))


# if __name__ == "__main__":
#     main()



import argparse
import csv
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

ULTRALYTICS_SETTINGS_DIR = REPO_ROOT / "Performance" / "benchmark_outputs" / "ultralytics_settings"
ULTRALYTICS_SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("YOLO_CONFIG_DIR", str(ULTRALYTICS_SETTINGS_DIR))

import cv2
import matplotlib.pyplot as plt
import numpy as np
import torch
from PIL import Image
from ultralytics import YOLO

from servermodules.modifiedalignedreid import Aligned_Reid_class


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Benchmark YOLO and Aligned ReID inference time on frames sampled from "
            "a video URL or local path for batch sizes 1..N."
        )
    )
    parser.add_argument("--video-url", required=True, help="Video URL, stream URL, or local video path.")
    parser.add_argument("--output-dir", default="Performance/benchmark_outputs", help="Directory for CSV/JSON/plots.")
    parser.add_argument("--config", default="serverconfig.json", help="Path to server config JSON.")
    parser.add_argument("--max-batch-size", type=int, default=40, help="Maximum batch size to benchmark.")
    parser.add_argument("--frame-samples", type=int, default=240, help="Number of frames to sample for YOLO timing.")
    parser.add_argument("--max-reid-crops", type=int, default=720, help="Maximum person crops to collect for REID timing.")
    parser.add_argument("--warmup-batches", type=int, default=2, help="Warmup batch passes before timing.")
    parser.add_argument("--sample-grid-size", type=int, default=12, help="Number of frames to show in the sample grid.")
    parser.add_argument("--yolo-batch-cap", type=int, default=16, help="Batch size used while extracting REID crops.")
    parser.add_argument("--device", default=None, help="Force device: cpu or cuda. Default selects automatically.")
    return parser.parse_args()


def ensure_ultralytics_writable(output_dir: Path) -> None:
    settings_dir = output_dir / "ultralytics_settings"
    settings_dir.mkdir(parents=True, exist_ok=True)
    os.environ["YOLO_CONFIG_DIR"] = str(settings_dir.resolve())


def load_config(config_path: Path) -> dict:
    with config_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def resolve_video_source(video_url: str) -> str:
    path = Path(video_url)
    if path.exists():
        return str(path)

    capture = cv2.VideoCapture(video_url)
    if capture.isOpened():
        capture.release()
        return video_url
    capture.release()

    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError(
            "OpenCV could not open the source directly and yt-dlp is not installed. "
            "Use a direct video URL or install yt-dlp for YouTube-style URLs."
        ) from exc

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "format": "best[ext=mp4]/best",
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(video_url, download=False)
    if "url" not in info:
        raise RuntimeError("yt-dlp did not return a playable video URL.")
    return info["url"]


def sample_frame_indices(frame_count: int, sample_count: int) -> List[int]:
    if frame_count <= 0:
        raise RuntimeError("Unable to determine frame count for the video source.")
    sample_count = max(1, min(sample_count, frame_count))
    return np.linspace(0, frame_count - 1, num=sample_count, dtype=int).tolist()


def read_frames(video_source: str, sample_count: int) -> List[np.ndarray]:
    capture = cv2.VideoCapture(video_source)
    if not capture.isOpened():
        raise RuntimeError(f"Failed to open video source: {video_source}")

    frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    indices = sample_frame_indices(frame_count, sample_count)

    frames: List[np.ndarray] = []
    for idx in indices:
        capture.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = capture.read()
        if ok and frame is not None:
            frames.append(frame)
    capture.release()

    if not frames:
        raise RuntimeError("No frames could be read from the selected source.")
    return frames


def save_sample_grid(frames: Sequence[np.ndarray], output_path: Path, grid_items: int) -> None:
    selected = list(frames[: max(1, min(grid_items, len(frames)))])
    thumbs: List[np.ndarray] = []
    for frame in selected:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        thumbs.append(cv2.resize(rgb, (220, 124), interpolation=cv2.INTER_AREA))

    cols = min(4, len(thumbs))
    rows = math.ceil(len(thumbs) / cols)
    fig, axes = plt.subplots(rows, cols, figsize=(4 * cols, 2.6 * rows))
    axes_arr = np.atleast_1d(axes).reshape(rows, cols)

    for ax in axes_arr.flat:
        ax.axis("off")

    for ax, thumb in zip(axes_arr.flat, thumbs):
        ax.imshow(thumb)

    fig.suptitle("Sampled Frames", fontsize=14)
    fig.tight_layout()
    fig.savefig(output_path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def get_device(explicit_device: Optional[str]) -> str:
    if explicit_device:
        return explicit_device
    return "cuda" if torch.cuda.is_available() else "cpu"


def sync_device(device: str) -> None:
    if device == "cuda" and torch.cuda.is_available():
        torch.cuda.synchronize()


def load_yolo_model(config: dict, device: str) -> YOLO:
    yolo_path = config.get("yolo_model_path", "./yolov8n.pt")
    model = YOLO(yolo_path, task="predict", verbose=False)
    model.to(device)
    return model


def crop_to_pil(frame: np.ndarray, box: Sequence[float]) -> Optional[Image.Image]:
    x1, y1, x2, y2 = map(int, box)
    h, w = frame.shape[:2]
    x1 = max(0, min(x1, w - 1))
    x2 = max(0, min(x2, w))
    y1 = max(0, min(y1, h - 1))
    y2 = max(0, min(y2, h))
    if x2 <= x1 or y2 <= y1:
        return None
    crop = frame[y1:y2, x1:x2]
    crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    return Image.fromarray(crop)


def person_class_ids(model: YOLO) -> List[int]:
    ids: List[int] = []
    for idx, name in model.names.items():
        if str(name).lower() == "person":
            ids.append(int(idx))
    if not ids:
        raise RuntimeError("The YOLO model does not expose a 'person' class.")
    return ids


def collect_reid_crops(
    model: YOLO,
    frames: Sequence[np.ndarray],
    device: str,
    max_crops: int,
    extraction_batch_size: int,
) -> List[Image.Image]:
    crops: List[Image.Image] = []
    target_ids = set(person_class_ids(model))

    for start in range(0, len(frames), extraction_batch_size):
        batch = list(frames[start:start + extraction_batch_size])
        results = model(batch, device=device, verbose=False)
        sync_device(device)
        for frame, result in zip(batch, results):
            boxes = result.boxes
            if boxes is None or len(boxes) == 0:
                continue
            xyxy = boxes.xyxy.cpu().numpy()
            cls_ids = boxes.cls.cpu().numpy().astype(int)
            for box, cls_id in zip(xyxy, cls_ids):
                if cls_id not in target_ids:
                    continue
                pil_image = crop_to_pil(frame, box)
                if pil_image is not None:
                    crops.append(pil_image)
                    if len(crops) >= max_crops:
                        return crops
    return crops


def batch_slices(items: Sequence, batch_size: int) -> List[Sequence]:
    usable = (len(items) // batch_size) * batch_size
    return [items[i:i + batch_size] for i in range(0, usable, batch_size)]


def expand_to_min_count(items: Sequence, min_count: int) -> List:
    if not items:
        return []
    if len(items) >= min_count:
        return list(items)
    repeats = math.ceil(min_count / len(items))
    expanded = list(items) * repeats
    return expanded[:min_count]


def benchmark_yolo(model: YOLO, frames: Sequence[np.ndarray], device: str, warmup_batches: int, max_batch_size: int) -> List[dict]:
    rows: List[dict] = []
    for batch_size in range(1, max_batch_size + 1):
        batches = batch_slices(frames, batch_size)
        if not batches:
            break

        for batch in batches[:warmup_batches]:
            model(list(batch), device=device, verbose=False)
            sync_device(device)

        elapsed: List[float] = []
        for batch in batches:
            start = time.perf_counter()
            model(list(batch), device=device, verbose=False)
            sync_device(device)
            elapsed.append(time.perf_counter() - start)

        avg_batch = float(np.mean(elapsed))
        rows.append({"batch_size": batch_size, "avg_batch_time_sec": avg_batch})
    return rows


def benchmark_reid(reid_model: Aligned_Reid_class, crops: Sequence[Image.Image], device: str, warmup_batches: int, max_batch_size: int) -> List[dict]:
    rows: List[dict] = []
    for batch_size in range(1, max_batch_size + 1):
        batches = batch_slices(crops, batch_size)
        if not batches:
            break

        for batch in batches[:warmup_batches]:
            reid_model.inference(list(batch))
            sync_device(device)

        elapsed: List[float] = []
        for batch in batches:
            start = time.perf_counter()
            reid_model.inference(list(batch))
            sync_device(device)
            elapsed.append(time.perf_counter() - start)

        avg_batch = float(np.mean(elapsed))
        rows.append({"batch_size": batch_size, "avg_batch_time_sec": avg_batch})
    return rows


def save_csv(output_path: Path, rows: Sequence[dict]) -> None:
    if not rows:
        return
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def build_combined_rows(yolo_rows: Sequence[dict], reid_rows: Sequence[dict]) -> List[dict]:
    reid_map = {row["batch_size"]: row for row in reid_rows}
    merged: List[dict] = []
    for yolo_row in yolo_rows:
        batch_size = yolo_row["batch_size"]
        reid_row = reid_map.get(batch_size)
        if reid_row is None:
            continue
        merged.append({
            "batch_size": batch_size,
            "yolo_avg_batch_time_sec": yolo_row["avg_batch_time_sec"],
            "reid_avg_batch_time_sec": reid_row["avg_batch_time_sec"],
        })
    return merged


def save_plot(output_path: Path, combined_rows: Sequence[dict], title_suffix: str) -> None:
    batch_sizes = [row["batch_size"] for row in combined_rows]
    yolo_times_ms = [row["yolo_avg_batch_time_sec"] * 1000.0 for row in combined_rows]
    reid_times_ms = [row["reid_avg_batch_time_sec"] * 1000.0 for row in combined_rows]

    plt.figure(figsize=(11, 6.5))
    plt.plot(batch_sizes, yolo_times_ms, marker="o", linewidth=2, label="YOLO")
    plt.plot(batch_sizes, reid_times_ms, marker="s", linewidth=2, label="Aligned ReID")
    plt.xlabel("Batch Size")
    plt.ylabel("Average Batch Inference Time (ms)")
    plt.title(f"YOLO vs Aligned ReID Inference Time by Batch Size\n{title_suffix}")
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.tight_layout()
    plt.savefig(output_path, dpi=180)
    plt.close()


def save_per_image_plot(output_path: Path, combined_rows: Sequence[dict], title_suffix: str) -> None:
    batch_sizes = [row["batch_size"] for row in combined_rows]
    yolo_times_ms = [(row["yolo_avg_batch_time_sec"] / row["batch_size"]) * 1000.0 for row in combined_rows]
    reid_times_ms = [(row["reid_avg_batch_time_sec"] / row["batch_size"]) * 1000.0 for row in combined_rows]

    plt.figure(figsize=(11, 6.5))
    plt.plot(batch_sizes, yolo_times_ms, marker="o", linewidth=2, label="YOLO")
    plt.plot(batch_sizes, reid_times_ms, marker="s", linewidth=2, label="Aligned ReID")
    plt.xlabel("Batch Size")
    plt.ylabel("Average Time Per Image In Batch (ms)")
    plt.title(f"YOLO vs Aligned ReID Per-Image Time by Batch Size\n{title_suffix}")
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.tight_layout()
    plt.savefig(output_path, dpi=180)
    plt.close()


def save_summary(output_path: Path, summary: dict) -> None:
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)


def main() -> None:
    args = parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    ensure_ultralytics_writable(output_dir)

    config = load_config(Path(args.config))
    device = get_device(args.device)
    source = resolve_video_source(args.video_url)

    frames = read_frames(source, args.frame_samples)
    save_sample_grid(frames, output_dir / "sample_frames.png", args.sample_grid_size)

    min_items_needed = max(1, args.max_batch_size)
    frames_for_yolo = expand_to_min_count(frames, min_items_needed)

    yolo_model = load_yolo_model(config, device)
    reid_model = Aligned_Reid_class()

    crops = collect_reid_crops(
        yolo_model,
        frames_for_yolo,
        device=device,
        max_crops=args.max_reid_crops,
        extraction_batch_size=max(1, args.yolo_batch_cap),
    )
    if not crops:
        raise RuntimeError("No person crops were found in the sampled frames, so REID timing cannot be measured.")

    crops_for_reid = expand_to_min_count(crops, min_items_needed)

    yolo_rows = benchmark_yolo(yolo_model, frames_for_yolo, device, args.warmup_batches, args.max_batch_size)
    reid_rows = benchmark_reid(reid_model, crops_for_reid, device, args.warmup_batches, args.max_batch_size)
    combined_rows = build_combined_rows(yolo_rows, reid_rows)

    if not combined_rows:
        raise RuntimeError("Combined YOLO/REID timing rows are empty.")

    save_csv(output_dir / "yolo_benchmark.csv", yolo_rows)
    save_csv(output_dir / "reid_benchmark.csv", reid_rows)
    save_csv(output_dir / "combined_benchmark.csv", combined_rows)

    title_suffix = f"Frames={len(frames)} | REID crops={len(crops)} | Device={device}"
    save_plot(output_dir / "benchmark_plot.png", combined_rows, title_suffix)
    save_per_image_plot(output_dir / "benchmark_per_image_plot.png", combined_rows, title_suffix)

    summary = {
        "video_url": args.video_url,
        "resolved_video_source": source,
        "device": device,
        "frame_samples": len(frames),
        "frames_used_for_yolo_benchmark": len(frames_for_yolo),
        "reid_crops_found": len(crops),
        "reid_crops_used_for_benchmark": len(crops_for_reid),
        "max_batch_size": args.max_batch_size,
        "warmup_batches": args.warmup_batches,
        "outputs": {
            "sample_frames": str((output_dir / "sample_frames.png").resolve()),
            "plot_batch_time": str((output_dir / "benchmark_plot.png").resolve()),
            "plot_per_image_time": str((output_dir / "benchmark_per_image_plot.png").resolve()),
            "yolo_csv": str((output_dir / "yolo_benchmark.csv").resolve()),
            "reid_csv": str((output_dir / "reid_benchmark.csv").resolve()),
            "combined_csv": str((output_dir / "combined_benchmark.csv").resolve()),
        },
    }
    save_summary(output_dir / "benchmark_summary.json", summary)

    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
