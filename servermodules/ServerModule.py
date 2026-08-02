import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import cv2.legacy
import numpy as np
import torch
import torchvision.ops.boxes as bops
from PIL import Image
from ultralytics import YOLO

from servermodules.modifiedalignedreid import Aligned_Reid_class
from .SuspectRegistry import Registry
from .helperFunctions import (
    batch_distance_cal_nonnumba,
    batch_distance_cal_numba,
    distance_cal_nonnumba,
    distance_cal_numba,
)


class Server:
    SINGLE_REID_THRESHOLD = 60
    JOINT_REID_THRESHOLD = 35
    JOINT_FEATURE_THRESHOLD = 60
    TRACK_IOU_THRESHOLD = 30
    OCCLUSION_IOU_THRESHOLD = 10
    EXIT_FRAME_THRESHOLD = 2

    def __init__(self, serverconfiguration, metricslogger=None):
        self.logger = logging.getLogger(__name__)
        self.serverconfig = serverconfiguration
        self.metricslogger = metricslogger
        self.debugmode = int(self.serverconfig["debugmode"])
        self.trackername = self.serverconfig["tracker"]
        self.trust_level = int(self.serverconfig["trust_level"])
        self.reid_trust_level = int(self.serverconfig["reid_trust_level"])
        self.max_reid_frames = int(self.serverconfig["max_reid_frames"])
        self.maxsuspects = int(self.serverconfig["maxsuspects"])
        self.yoloversion = int(self.serverconfig["yolo-version"])
        self.device = "cuda" if torch.cuda.is_available() else "cpu"

        self.logger.info(f"DEVICE : {self.device}")
        self.logger.info(f"MAX SUSPECTS SET: {self.maxsuspects}")

        self.trackerinitializer = None
        self.setuptracker()

        self.model = None
        self.setupyolo()

        self.class_map = self.model.names
        self.target_class_ids = self.get_target_class_ids()

        self.REID = Aligned_Reid_class()
        self.register = Registry(self.maxsuspects)

        if int(serverconfiguration["numbaOptimization"]) == 1:
            self.distance_cal = distance_cal_numba
            self.batch_distance_cal = batch_distance_cal_numba
        else:
            self.distance_cal = distance_cal_nonnumba
            self.batch_distance_cal = batch_distance_cal_nonnumba

        self.REIDDICT = {}
        self.INTRAREIDDICT = {}
        self.EXITCOUNTDICT = {}
        self.HASSUSPECTEXIT = {}
        self.REIDFramesCount = {}
        self.frame_counter = {}
        self.reid_state = {}
        self.tracker = {}
        self.init_bounding_box = {}
        self.camera_id = {}
        self.noofsuspectfeatures = {}
        self.frame_data = {}
        self.currently_selected_src = {}
        self.position = {}

        self.func_timings = {}
        self.lock = threading.Lock()
        self.executor = ThreadPoolExecutor(max_workers=30)

    def setupyolo(self):
        path = self.serverconfig.get("yolo_model_path", "yolov5n.pt")
        self.model = YOLO(path, task="predict", verbose=False)
        self.model.to(self.device)
        self.logger.info(f"YOLO VERSION USED: v{self.yoloversion}")

    def setuptracker(self):
        trackers = {
            "kcf": cv2.legacy.TrackerKCF_create,
            "csrt": cv2.legacy.TrackerCSRT_create,
            "mosse": cv2.legacy.TrackerMOSSE_create,
            "boosting": cv2.legacy.TrackerBoosting_create,
            "mil": cv2.legacy.TrackerMIL_create,
            "tld": cv2.legacy.TrackerTLD_create,
            "medianflow": cv2.legacy.TrackerMedianFlow_create,
        }
        self.trackerinitializer = trackers.get(self.trackername)
        if self.trackerinitializer is None:
            self.trackername = "kcf"
            self.trackerinitializer = cv2.legacy.TrackerKCF_create
        self.logger.info(f"TRACKER USED: {self.trackername}")

    def get_target_class_ids(self):
        objects = set(self.serverconfig["objects_to_consider_as_features"])
        class_ids = [idx for idx, name in self.class_map.items() if name in objects]
        return np.array(class_ids).astype(int)

    def response(self, main_data):
        return json.dumps({
            "main_data": main_data,
            "currentsuspectscount": self.register.total_suspects(),
        })

    def sync_cuda(self):
        if torch.cuda.is_available():
            torch.cuda.synchronize()

    def log_metric(self, name, value):
        if self.serverconfig["Logging"] == 1 and self.metricslogger is not None:
            self.metricslogger.log(name, value)

    def xyxytoxywh(self, coordinates):
        coords = list(coordinates)
        coords[2] = coords[2] - coords[0]
        coords[3] = coords[3] - coords[1]
        return coords

    def xywhtoxyxy(self, coordinates):
        coords = list(coordinates)
        coords[2] = coords[2] + coords[0]
        coords[3] = coords[3] + coords[1]
        return coords

    def iou_check(self, predictions=None, tracker_box=None):
        if predictions is None or tracker_box is None or len(predictions) == 0:
            return np.array([]), None

        x, y, w, h = tracker_box
        box2 = torch.tensor([[x, y, x + w, y + h]], dtype=torch.float, device=self.device)
        box1 = torch.tensor(np.asarray(predictions)[:, :4], dtype=torch.float, device=self.device)
        ious = bops.box_iou(box1, box2) * 100
        return ious.squeeze(1).int().cpu().numpy(), box2

    def iou_check2(self, yolo_bbox, other_bbox):
        box1 = torch.tensor([list(yolo_bbox)], dtype=torch.float)
        box2 = torch.tensor([list(other_bbox)], dtype=torch.float)
        return bops.box_iou(box1, box2)

    def fetch_inference_results(self, predictions):
        predictions = np.asarray(predictions)
        if predictions.size == 0:
            return np.empty((0, 4)), np.empty((0,))
        class_ids = predictions[:, 5].astype(int)
        mask = np.isin(class_ids, self.target_class_ids)
        filtered_predictions = predictions[mask]
        return filtered_predictions[:, :4], filtered_predictions[:, 5]

    def get_predictions(self, yolo_result):
        boxes = yolo_result.boxes
        if boxes is None or len(boxes) == 0:
            return np.empty((0, 6))
        return np.hstack((
            boxes.xyxy.cpu().numpy(),
            boxes.conf.cpu().numpy().reshape(-1, 1),
            boxes.cls.cpu().numpy().reshape(-1, 1),
        ))

    def run_yolo(self, images, metric_name):
        start = time.perf_counter()
        results = self.model(images, device=self.device, verbose=False)
        end = time.perf_counter()
        self.log_metric(metric_name, end - start)
        return results

    def crop_to_pil(self, frame, box):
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

    def get_frame_data(self, frame, predictions):
        frame_data = []
        for box in predictions:
            pil_image = self.crop_to_pil(frame, box)
            if pil_image is not None:
                frame_data.append([np.asarray(box).copy(), pil_image])
        return frame_data

    def extract_reid_features(self, pil_images, metric_name):
        if not pil_images:
            return []
        start = time.perf_counter()
        features = self.REID.inference(pil_images)
        self.sync_cuda()
        end = time.perf_counter()
        self.log_metric(metric_name, end - start)
        return [feat.to(self.device) for feat in features]

    def feature_batch_distance(self, anchor_feature, candidate_features, metric_name):
        if not candidate_features:
            return np.array([])
        anchor_np = anchor_feature.detach().cpu().numpy().astype(np.float64)
        features_np = np.stack([
            feat.detach().cpu().numpy().astype(np.float32)
            for feat in candidate_features
        ])
        start = time.perf_counter()
        distances = self.batch_distance_cal(anchor_np, features_np)
        end = time.perf_counter()
        self.log_metric(metric_name, end - start)
        return distances

    def single_distance(self, feature_a, feature_b):
        a_np = feature_a.detach().cpu().numpy().astype(np.float64)
        b_np = feature_b.detach().cpu().numpy().astype(np.float64)
        return self.distance_cal(a_np, b_np)

    def joint_reid(self, frame_data, base_distance, candidate_box, candidate_features, suspect_features):
        if len(suspect_features) <= 1 or base_distance * 100 >= self.SINGLE_REID_THRESHOLD:
            return []

        scores = []
        for other_idx, (other_box, _) in enumerate(frame_data):
            iou = float(self.iou_check2(other_box, candidate_box).item())
            if iou * 100 <= 0 or iou == 1:
                continue
            for suspect_feature in suspect_features[1:]:
                distance = self.single_distance(suspect_feature, candidate_features[other_idx])
                if distance * 100 < self.JOINT_FEATURE_THRESHOLD:
                    scores.append(distance)
        return scores

    def score_candidates(self, frame, predictions, suspect_features, metric_prefix):
        frame_data = self.get_frame_data(frame, predictions)
        if not frame_data:
            return []

        pil_images = [item[1] for item in frame_data]
        candidate_features = self.extract_reid_features(pil_images, f"{metric_prefix}_REID_Inference")
        distances = self.feature_batch_distance(
            suspect_features[0],
            candidate_features,
            f"Distance_Cal_Time_{metric_prefix}",
        )

        candidates = []
        for idx, (box, _) in enumerate(frame_data):
            score = distances[idx]
            joint_scores = self.joint_reid(frame_data, score, box, candidate_features, suspect_features)
            if joint_scores:
                score = score * float(np.min(joint_scores))

            matched = False
            if len(suspect_features) > 1 and score * 100 <= self.JOINT_REID_THRESHOLD:
                matched = True
            elif len(suspect_features) == 1 and score * 100 <= self.SINGLE_REID_THRESHOLD:
                matched = True

            candidates.append({
                "matched": matched,
                "box": np.asarray(box).copy(),
                "score": float(score),
            })
        return candidates

    def best_match(self, candidates):
        matched = [candidate for candidate in candidates if candidate["matched"]]
        if not matched:
            return None
        return min(matched, key=lambda candidate: candidate["score"])

    def best_candidate(self, candidates):
        if not candidates:
            return None
        return min(candidates, key=lambda candidate: candidate["score"])

    def init_tracker_from_xyxy(self, suspect_id, frame, box_xyxy):
        bbox_xywh = self.xyxytoxywh(box_xyxy.copy())
        tracker = self.trackerinitializer()
        tracker.init(frame, tuple(bbox_xywh))
        self.tracker[suspect_id] = tracker
        self.init_bounding_box[suspect_id] = tuple(bbox_xywh)

    def mark_global_reid(self, suspect_id):
        self.tracker[suspect_id] = None
        self.REIDDICT[suspect_id] = True
        self.INTRAREIDDICT[suspect_id] = False
        self.init_bounding_box[suspect_id] = None
        self.HASSUSPECTEXIT[suspect_id] = True
        self.EXITCOUNTDICT[suspect_id] = 0

    def mark_intra_reid(self, suspect_id):
        self.INTRAREIDDICT[suspect_id] = True

    def has_person_exit(self, iou_vector, count):
        if np.all(np.asarray(iou_vector) == 0):
            return True, count + 1
        return False, count

    def detect_occlusion(self, iou_vector):
        if len(iou_vector) == 0:
            return 0
        max_iou_idx = int(np.argmax(iou_vector))
        count = sum(
            1 for idx, iou_score in enumerate(iou_vector)
            if idx != max_iou_idx and iou_score >= self.OCCLUSION_IOU_THRESHOLD
        )
        if count > 1:
            print("Occlusion Detected!!!")
        return count

    def initialize_suspect_state(self, suspect_id, suspect_features):
        self.REIDDICT[suspect_id] = False
        self.INTRAREIDDICT[suspect_id] = False
        self.EXITCOUNTDICT[suspect_id] = 0
        self.HASSUSPECTEXIT[suspect_id] = False
        self.tracker[suspect_id] = None
        self.init_bounding_box[suspect_id] = []
        self.camera_id[suspect_id] = -1
        self.noofsuspectfeatures[suspect_id] = len(suspect_features)
        self.REIDFramesCount[suspect_id] = 0
        self.frame_counter[suspect_id] = 0
        self.reid_state[suspect_id] = {
            "coords": None,
            "camera_ids": [],
            "frame_count": 0,
        }

    def helperFunctionReInitiate(self, suspect_img_encoded, suspect_feat_img_encoded):
        main_image = Image.fromarray(cv2.cvtColor(suspect_img_encoded, cv2.COLOR_BGR2RGB))
        feature_images = [
            Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
            for img in suspect_feat_img_encoded
            if img is not None and getattr(img, "size", 0) != 0
        ]
        images_for_reid = [main_image] + feature_images
        features = self.REID.inference2(images_for_reid)
        self.sync_cuda()
        suspect_features = [feat.to(self.device) for feat in features]

        suspect_id = self.register.add_suspect_features(suspect_features)
        if suspect_id is None:
            return None, None, images_for_reid

        self.initialize_suspect_state(suspect_id, suspect_features)
        return suspect_id, suspect_features, images_for_reid

    def predict_initiate_tracking(self, data):
        suspect_id, _, _ = self.helperFunctionReInitiate(
            data["suspect_img_encoded"],
            data.get("suspect_feat_img_encoded", []),
        )
        if suspect_id is None:
            return self.response({"error": "Max suspects limit reached"})
        return self.response({"suspect_id": suspect_id})

    def should_run_full_tracking(self, suspect_id):
        self.frame_counter[suspect_id] += 1
        return self.trust_level == 0 or self.frame_counter[suspect_id] % self.trust_level == 0

    def fast_track(self, suspect_id, frame, camera_id):
        results = {}
        tracker = self.tracker.get(suspect_id)
        if tracker is None:
            results[suspect_id] = {"ReidStatus": True, "camera_id": camera_id}
            return results

        success, coords = tracker.update(frame)
        if success:
            results[suspect_id] = {
                "coords": self.xywhtoxyxy(list(coords)),
                "camera_id": camera_id,
                "fast_track": True,
            }
            return results

        self.frame_counter[suspect_id] = self.trust_level
        self.mark_global_reid(suspect_id)
        results[suspect_id] = {"ReidStatus": True, "camera_id": camera_id}
        return results

    def recover_in_current_frame(self, suspect_id, frame, predictions, suspect_features):
        candidates = self.score_candidates(frame, predictions, suspect_features, "Tracking")
        match = self.best_match(candidates)
        if match is None:
            return None
        self.init_tracker_from_xyxy(suspect_id, frame, match["box"])
        self.INTRAREIDDICT[suspect_id] = False
        return match["box"]

    def should_try_intra_reid(self, suspect_id):
        return self.INTRAREIDDICT.get(suspect_id, False) or self.tracker.get(suspect_id) is None

    def predict_tracking(self, data):
        suspect_id = data["suspect_ids"][0]
        camera_id = data["camera_ids"][0]
        frame = data["frames"][0]

        if suspect_id not in self.frame_counter:
            return self.response({suspect_id: {"message": "stop requests"}})

        if not self.should_run_full_tracking(suspect_id):
            return self.response(self.fast_track(suspect_id, frame, camera_id))

        suspect_data = self.register.get_suspect_features(suspect_id)
        if suspect_data is None:
            return self.response({suspect_id: {"message": "stop requests"}})

        if self.REIDDICT.get(suspect_id, True):
            return self.response({suspect_id: {"ReidStatus": True, "camera_id": camera_id}})

        yolo_result = self.run_yolo([frame], "Tracking_YOLO")[0]
        predictions, _ = self.fetch_inference_results(self.get_predictions(yolo_result))
        if len(predictions) == 0:
            self.mark_global_reid(suspect_id)
            return self.response({suspect_id: {"ReidStatus": True, "camera_id": camera_id}})

        if self.should_try_intra_reid(suspect_id):
            recovered_box = self.recover_in_current_frame(
                suspect_id,
                frame,
                predictions,
                suspect_data["features"],
            )
            if recovered_box is None:
                self.INTRAREIDDICT[suspect_id] = False
                if self.tracker.get(suspect_id) is None:
                    self.mark_global_reid(suspect_id)
                    return self.response({suspect_id: {"ReidStatus": True, "camera_id": camera_id}})

        start = time.perf_counter()
        success, coords = self.tracker[suspect_id].update(frame)
        end = time.perf_counter()
        self.log_metric("Tracking_Tracker_Time", end - start)

        if not success:
            recovered_box = self.recover_in_current_frame(
                suspect_id,
                frame,
                predictions,
                suspect_data["features"],
            )
            if recovered_box is not None:
                return self.response({
                    suspect_id: {
                        "coords": list(np.asarray(recovered_box).astype(float)),
                        "camera_id": camera_id,
                    }
                })
            self.mark_global_reid(suspect_id)
            return self.response({suspect_id: {"ReidStatus": True, "camera_id": camera_id}})

        iou_vector, _ = self.iou_check(predictions, coords)
        if len(iou_vector) == 0:
            self.mark_global_reid(suspect_id)
            return self.response({suspect_id: {"ReidStatus": True, "camera_id": camera_id}})

        max_iou_idx = int(np.argmax(iou_vector))
        max_iou = iou_vector[max_iou_idx]

        if max_iou >= self.TRACK_IOU_THRESHOLD:
            if self.detect_occlusion(iou_vector) > 1:
                self.mark_intra_reid(suspect_id)
                return self.response({
                    suspect_id: {
                        "coords": self.xywhtoxyxy(list(coords)),
                        "camera_id": camera_id,
                        "occlusion": True,
                    }
                })

            new_box_xyxy = predictions[max_iou_idx]
            self.init_tracker_from_xyxy(suspect_id, frame, new_box_xyxy.copy())
            self.EXITCOUNTDICT[suspect_id] = 0
            return self.response({
                suspect_id: {
                    "coords": list(np.asarray(new_box_xyxy).astype(float)),
                    "camera_id": camera_id,
                }
            })

        is_missing, self.EXITCOUNTDICT[suspect_id] = self.has_person_exit(
            iou_vector,
            self.EXITCOUNTDICT[suspect_id],
        )
        if is_missing and self.EXITCOUNTDICT[suspect_id] >= self.EXIT_FRAME_THRESHOLD:
            self.mark_global_reid(suspect_id)
            return self.response({suspect_id: {"ReidStatus": True, "camera_id": camera_id}})

        coords_xyxy = self.xywhtoxyxy(list(coords))
        if max_iou != 0:
            self.mark_intra_reid(suspect_id)
        return self.response({suspect_id: {"coords": coords_xyxy, "camera_id": camera_id}})

    def should_run_full_reid(self, suspect_id, camera_ids):
        if suspect_id not in self.reid_state:
            self.reid_state[suspect_id] = {
                "coords": None,
                "camera_ids": [],
                "frame_count": 0,
            }

        state = self.reid_state[suspect_id]
        state["frame_count"] += 1

        if sorted(state["camera_ids"]) != sorted(camera_ids):
            state["camera_ids"] = list(camera_ids)
            state["frame_count"] = 0
            return True

        return self.reid_trust_level == 0 or state["frame_count"] % self.reid_trust_level == 0

    def remove_suspect_state(self, suspect_id):
        self.register.remove_suspect(suspect_id)
        self.REIDDICT.pop(suspect_id, None)
        self.INTRAREIDDICT.pop(suspect_id, None)
        self.EXITCOUNTDICT.pop(suspect_id, None)
        self.HASSUSPECTEXIT.pop(suspect_id, None)
        self.tracker.pop(suspect_id, None)
        self.init_bounding_box.pop(suspect_id, None)
        self.camera_id.pop(suspect_id, None)
        self.noofsuspectfeatures.pop(suspect_id, None)
        self.REIDFramesCount.pop(suspect_id, None)
        self.frame_counter.pop(suspect_id, None)
        self.reid_state.pop(suspect_id, None)

    def predictREID(self, data):
        suspect_id = data["suspect_ids"][0]
        camera_ids = data["camera_ids"]
        frames = data["frames"]
        first_camera_id = camera_ids[0]

        if suspect_id not in self.REIDFramesCount:
            return self.response({suspect_id: {"message": "stop requests"}})

        if not self.should_run_full_reid(suspect_id, camera_ids):
            self.REIDFramesCount[suspect_id] += 1
            self.REIDDICT[suspect_id] = True
            self.init_bounding_box[suspect_id] = None
            self.HASSUSPECTEXIT[suspect_id] = True
            return self.response({suspect_id: {"ReidStatus": True, "camera_id": first_camera_id}})

        suspect_data = self.register.get_suspect_features(suspect_id)
        if suspect_data is None:
            return self.response({suspect_id: {"message": "stop requests"}})

        if int(self.serverconfig["batching"]) == 1:
            yolo_results = self.run_yolo(frames, "REID_YOLO")
        else:
            yolo_results = []
            for frame in frames:
                yolo_results.append(self.run_yolo(frame, "REID_YOLO")[0])

        best = None
        best_frame_idx = None
        for frame_idx, yolo_result in enumerate(yolo_results):
            predictions, _ = self.fetch_inference_results(self.get_predictions(yolo_result))
            if len(predictions) == 0:
                continue

            candidates = self.score_candidates(
                frames[frame_idx],
                predictions,
                suspect_data["features"],
                "REID",
            )
            match = self.best_match(candidates)
            if match is not None and (best is None or match["score"] < best["score"]):
                best = match
                best_frame_idx = frame_idx

        if best is not None:
            self.init_tracker_from_xyxy(suspect_id, frames[best_frame_idx], best["box"].copy())
            camidnew = camera_ids[best_frame_idx]
            self.camera_id[suspect_id] = camidnew
            self.REIDDICT[suspect_id] = False
            self.INTRAREIDDICT[suspect_id] = False
            self.HASSUSPECTEXIT[suspect_id] = False
            self.EXITCOUNTDICT[suspect_id] = 0
            self.REIDFramesCount[suspect_id] = 0
            return self.response({
                suspect_id: {
                    "coords": best["box"].tolist(),
                    "camera_id": camidnew,
                }
            })

        self.REIDFramesCount[suspect_id] += 1
        if self.REIDFramesCount[suspect_id] >= self.max_reid_frames:
            self.remove_suspect_state(suspect_id)
            return self.response({suspect_id: {"message": "stop requests"}})

        self.REIDDICT[suspect_id] = True
        self.init_bounding_box[suspect_id] = None
        self.HASSUSPECTEXIT[suspect_id] = True
        return self.response({suspect_id: {"ReidStatus": True, "camera_id": first_camera_id}})

    def clear_registry(self, data):
        self.register.clear()
        self.REIDDICT.clear()
        self.INTRAREIDDICT.clear()
        self.EXITCOUNTDICT.clear()
        self.HASSUSPECTEXIT.clear()
        self.tracker.clear()
        self.init_bounding_box.clear()
        self.camera_id.clear()
        self.noofsuspectfeatures.clear()
        self.REIDFramesCount.clear()
        self.frame_counter.clear()
        self.reid_state.clear()
        self.frame_data.clear()
        self.currently_selected_src.clear()
        self.position.clear()
        print("registry cleared")
        return self.response({"message": "Registry cleared"})
