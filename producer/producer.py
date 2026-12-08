# import time
# import struct
# import cv2
# from multiprocessing import shared_memory

# from core.constants import *
# from readers.pyav_reader import PyAVReader
# from readers.opencv_reader import OpenCVReader
# from readers.rtsp_reader import RTSPReader
# from producer.tracking import TrackingManager
# from producer.port_router import SuspectPortRouter
# from producer.zmq_transport import ZMQSuspectTransport
# from producer.http_transport import HTTPSuspectTransport
# from producer.websocket_transport import WebSocketSuspectTransport
# from .camerarecommender import CameraRecommender
# from concurrent.futures import ThreadPoolExecutor



# PUTTEXT = cv2.putText
# FONT = cv2.FONT_HERSHEY_SIMPLEX
# LINE = cv2.LINE_AA


# def producer(cfg):

#     rows, cols = cfg["grid_rows"], cfg["grid_cols"]
#     GRID = rows * cols
#     worker_threads = cfg.get("worker_threads", 1)
#     frames_dropped = cfg.get("FRAME_DROP_N", 0)
#     skips_count = 0

#     MEASURE = cfg.get("measure_metrics", False)
#     FRAME_LIMIT = cfg.get("metrics_frame_count", 100)
#     METRIC_FILE = cfg.get("metrics_output_file", "metrics.txt")

#     if MEASURE:
#         tat_total = 0.0
#         fps_total = 0
#         frames_measured = 0
#         measuring_active = False

#     executor = None
#     if worker_threads > 1:
#         executor = ThreadPoolExecutor(max_workers=worker_threads)
#         print(f"[PRODUCER] Frame reading using {worker_threads} threads")
#     else:
#         print("[PRODUCER] Frame reading single-threaded")


#     tracking_manager = TrackingManager()

#     # ---------------- CONTROL SHM ----------------
#     while True:
#         try:
#             control = shared_memory.SharedMemory(name=CONTROL_SHM_NAME)
#             break
#         except:
#             time.sleep(0.01)

#     while True:
#         w = struct.unpack_from("I", control.buf, TILE_W)[0]
#         h = struct.unpack_from("I", control.buf, TILE_H)[0]
#         if w and h:
#             break
#         time.sleep(0.01)

#     FRAME_BYTES = w * h * 3

#     shms, bufs = [], []
#     for i in range(GRID):
#         shm = shared_memory.SharedMemory(
#             name=f"video_shm_{i}",
#             create=True,
#             size=FRAME_BYTES
#         )
#         shms.append(shm)
#         bufs.append(shm.buf)

#     # ---------------- Reader ----------------
#     mode = cfg.get("ReaderMode", "pyav").lower()
#     if mode=="rtsp":
#         reader = RTSPReader(cfg, w, h)
#     elif mode=="pyav":
#         reader = PyAVReader(cfg, w, h)
#     else:
#         reader = OpenCVReader(cfg,w,h)
#     # reader = RTSPReader(cfg, w, h) if mode == "rtsp" else PyAVReader(cfg, w, h)
#     protocol = cfg.get("protocol", "zeromq").lower()
#     router = SuspectPortRouter(cfg["server_addresses"][protocol])

    
#     addresses = cfg["server_addresses"][protocol]

#     if protocol == "zeromq":
#         transport =  ZMQSuspectTransport(addresses)

#     elif protocol == "http":
#         transport =  HTTPSuspectTransport(addresses)

#     elif protocol == "websocket":
#         transport = WebSocketSuspectTransport(addresses)

#     # user_id -> {server_id, address}
#     user_to_server = {}

#     cam_recommender = CameraRecommender(
#         reader.total,
#         None,
#         cfg["NUMCAMSSUGGEST"],
#         cfg["RECOMMENDATIONWINDOWSWITCHTIME"]
#     )

#     window_start = 0
#     total_cams = reader.total
#     # active = reader.GRID
#     active, display_map = reader.swap_window(0)
#     tile_lookup = {cam: idx for idx, cam in enumerate(display_map)}
#     active_range = set(display_map)

#     frame_id = 0

#     FRAMES_PROCESSED = 0
#     FPS_TIME = time.time()
#     auto_swap_interval = cfg.get("SWAPPINGTIME", 0)
#     print("Swapping Interval: ",auto_swap_interval)
#     last_swap_time = time.time()
#     last_manual_swap_time = 0
#     last_auto_swap_time = time.time()
#     MIN_SWAP_INTERVAL = 4.0
#     last_recommender_signature = None
#     swap_happened = False
    


#     previous_missing_cameras = set()


#     try:
#         while not struct.unpack_from("I", control.buf, EXIT_FLAG)[0]:

#             if MEASURE and len(tracking_manager.suspects) > 0:
#                 measuring_active = True
#                 loop_start = time.time()
#             else:
#                 measuring_active = False

#             # -------------------------------------------------
#             # WINDOW SWAP HANDLING (CLEAN & RACE-FREE)
#             # -------------------------------------------------

#             swap_signal = struct.unpack_from("I", control.buf, SWAP_SIGNAL)[0]
#             now = time.time()

#             external_swap = struct.unpack_from("I", control.buf, SWAP_EXTERNAL_SIGNAL)[0]

#             if external_swap == SWAP_EXTERNAL_DO:

#                 cam_from = struct.unpack_from("I", control.buf, SWAP_FROM_CAM)[0]
#                 cam_to = struct.unpack_from("I", control.buf, SWAP_TO_CAM)[0]

#                 print(f"[WINDOW] External Swap {cam_from} → {cam_to}")

#                 # reader.swap_with_external(cam_from, cam_to)
#                 display_map = reader.swap_with_external(cam_from, cam_to)
#                 skips_count = 0
#                 active_range = set(display_map)

#                 tile_lookup = {cam: idx for idx, cam in enumerate(display_map)}

#                 swap_happened = True


#                 struct.pack_into("I", control.buf, SWAP_EXTERNAL_SIGNAL, SWAP_EXTERNAL_NONE)


#             # =================================================
#             # MANUAL SWAP HANDLING
#             # =================================================
#             if swap_signal in (SWAP_NEXT, SWAP_PREV):

#                 # Manual cooldown check
#                 if now - last_manual_swap_time >= MIN_SWAP_INTERVAL:

#                     if swap_signal == SWAP_NEXT:

#                         new_start = window_start + active
#                         if new_start >= total_cams:
#                             new_start = 0

#                     else:  # SWAP_PREV

#                         if window_start != 0:
#                             new_start = window_start - reader.GRID
#                             if new_start < 0:
#                                 new_start = 0
#                         else:
#                             new_start = window_start

#                     if new_start != window_start:
#                         direction = "→" if swap_signal == SWAP_NEXT else "←"
#                         print(f"[WINDOW] Manual {direction} {new_start} → {new_start + active - 1}")
#                         window_start = new_start
#                         # active = reader.swap_window(window_start)
#                         active, display_map = reader.swap_window(window_start)
#                         skips_count = 0
#                         active_range = set(display_map)

#                         tile_lookup = {cam: idx for idx, cam in enumerate(display_map)}

#                         swap_happened = True


#                     # Reset BOTH timers properly
#                     last_manual_swap_time = time.time()
#                     last_auto_swap_time = time.time()   # 🔥 important

#                 else:
#                     print("[WINDOW] Manual blocked by cooldown")

#                 struct.pack_into("I", control.buf, SWAP_SIGNAL, SWAP_NONE)


#             # =================================================
#             # AUTO SWAP (COMPLETELY INDEPENDENT)
#             # =================================================
#             elif (auto_swap_interval > 0) and (tracking_manager.can_swap):
#                 # if not tracking_manager.can_swap

#                 if now - last_auto_swap_time >= auto_swap_interval:

#                     new_start = window_start + active
#                     if new_start >= total_cams:
#                         new_start = 0

#                     if new_start != window_start:
#                         print(f"[WINDOW] Auto → {new_start} → {new_start + active - 1}")
#                         window_start = new_start
#                         # active = reader.swap_window(window_start)
#                         active, display_map = reader.swap_window(window_start)
#                         skips_count = 0
#                         active_range = set(display_map)

#                         tile_lookup = {cam: idx for idx, cam in enumerate(display_map)}



#                     last_auto_swap_time = time.time()
#                     last_manual_swap_time = time.time()
#             else:
#                 last_auto_swap_time = time.time()


#             # -------------------------------------------------
#             # ROI + STOP HANDLING
#             # -------------------------------------------------
#             tracking_manager.handle_signal(display_map, control, reader, active)
#             track_signal = struct.unpack_from("I", control.buf, TRACK_SIGNAL)[0]

#             # -------- STOP ONE --------
#             if track_signal == TRACK_STOP_ONE:

#                 user_id = struct.unpack_from("I", control.buf, TRACK_SUSPECT)[0]
#                 mapping = user_to_server.get(user_id)

#                 if mapping:
#                     transport.send_async(
#                         mapping["address"],
#                         {
#                             "suspect_ids": [mapping["server_id"]],
#                             "camera_ids": []
#                         },
#                         [],
#                         "CLEAR"
#                     )

#                     router.release(user_id)
#                     user_to_server.pop(user_id, None)
#                     tracking_manager.suspects.pop(user_id, None)
#                 struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)

#             # -------- STOP ALL --------
#             elif track_signal == TRACK_STOP_ALL:

#                 for addr in cfg["server_addresses"][protocol]:
#                     transport.send_async(
#                         addr,
#                         {
#                             "suspect_ids": [],
#                             "camera_ids": []
#                         },
#                         [],
#                         "CLEAR"
#                     )

#                 router.clear_all()
#                 user_to_server.clear()
#                 tracking_manager.suspects.clear()
#                 struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)

#             # -------------------------------------------------
#             # INITIATE_TRACKING
#             # -------------------------------------------------
#             for user_id, info in list(tracking_manager.suspects.items()):

#                 if info.get("initiated", False):
#                     continue

#                 cam_id = info["camera_id"]

#                 # if not (window_start <= cam_id < window_start + active):
#                 if cam_id not in display_map:
#                     continue

#                 suspect_crop = info.get("roi_image")

#                 if suspect_crop is None or suspect_crop.size == 0:
#                     continue


#                 if suspect_crop.size == 0:
#                     continue

#                 addr = router.assign(user_id)

#                 future = transport.send_async(
#                     addr,
#                     {},
#                     [suspect_crop],
#                     "INITIATE_TRACKING"
#                 )

#                 response = future.result()
#                 info["roi_image"] = None


#                 if response and "suspect_id" in response:

#                     server_id = response["suspect_id"]

#                     user_to_server[user_id] = {
#                         "server_id": server_id,
#                         "address": addr
#                     }

#                     print(f"[CLIENT] User {user_id} → Server {server_id} @ {addr}")

#                     info["initiated"] = True

#                 else:
#                     print(f"[CLIENT] INITIATE failed for suspect {user_id}")
#                     print(response)
#                     router.release(user_id)
#                     tracking_manager.suspects.pop(user_id, None)

#             # -------------------------------------------------
#             # BUILD REQUESTS
#             # -------------------------------------------------
#             backend_required = set()
#             suspect_requests = {}

#             for user_id, info in tracking_manager.suspects.items():

#                 if not info.get("initiated", False):
#                     continue

#                 mapping = user_to_server.get(user_id)
#                 if not mapping:
#                     continue

#                 addr = mapping["address"]
#                 server_id = mapping["server_id"]
#                 cam_id = info["camera_id"]

#                 if info["mode"] == MODE_TRACK:
#                     cams = [cam_id]
#                     mode_str = "TRACKING"
#                 else:
#                     cams = cam_recommender.get_nearest_cameras(
#                         user_id,
#                         cam_id,
#                         # range(window_start, window_start + active)
#                         display_map
#                     )
#                     mode_str = "REID"

#                 suspect_requests[user_id] = {
#                     "server_id": server_id,
#                     "initial_mode": mode_str,
#                     "address": addr,
#                     "camera_ids": cams
#                 }

#                 print(cams)
#                 backend_required.update(cams)

#             current_recommender_signature = tuple(
#                 sorted([
#                     cam
#                     for req in suspect_requests.values()
#                     if req["initial_mode"] == "REID"
#                     for cam in req["camera_ids"]
#                 ])
#             )


#             # active_range = set(display_map)
#             # active_range = set(range(window_start, window_start + active))
#             trigger_message = False

#             # 🔹 Swap trigger (manual OR external)
#             if swap_happened:
#                 trigger_message = True

#             # 🔹 Recommender change trigger
#             if current_recommender_signature != last_recommender_signature:
#                 if current_recommender_signature:   # only if non-empty
#                     trigger_message = True

#             # 🔹 Execute check only if event occurred
#             if trigger_message:

#                 # active_range = set(display_map)
#                 missing_cameras = {
#                     cam for cam in backend_required
#                     if cam not in active_range
#                 }

#                 if missing_cameras:
#                     print("[UI MESSAGE] Missing backend cameras:", missing_cameras)

#                     struct.pack_into("I", control.buf, BACKEND_MISSING_FLAG, 1)
#                     struct.pack_into("I", control.buf, BACKEND_MISSING_COUNT, len(missing_cameras))

#                     for idx, cam in enumerate(list(missing_cameras)[:10]):
#                         struct.pack_into("I",
#                                         control.buf,
#                                         BACKEND_MISSING_LIST + idx * 4,
#                                         cam)
#                 else:
#                     struct.pack_into("I", control.buf, BACKEND_MISSING_FLAG, 0)

#             # 🔹 Update trackers
#             last_recommender_signature = current_recommender_signature
#             swap_happened = False



#             # -------------------------------------------------
#             # STEP 1: READ ORIGINAL FRAMES (backend only)
#             # -------------------------------------------------
#             original_frames = {}
#             def read_backend(cam_id):
#                 if cam_id in display_map:
#                     # local = display_map.index(cam_id)
#                     local = tile_lookup[cam_id]
#                     frame = reader.read_frame_original(local)

#                     return cam_id, frame
#                 return cam_id, None

#             if executor:
#                 futures = [executor.submit(read_backend, cam_id)
#                         for cam_id in backend_required]

#                 for f in futures:
#                     cam_id, frame = f.result()
#                     if frame is not None:
#                         original_frames[cam_id] = frame
#             else:
#                 for cam_id in backend_required:
#                     cam_id, frame = read_backend(cam_id)
#                     if frame is not None:
#                         original_frames[cam_id] = frame

#             # -------------------------------------------------
#             # STEP 2: SEND ASYNC REQUESTS
#             # -------------------------------------------------
#             pending = []

#             for user_id, req in suspect_requests.items():

#                 frames = []
#                 valid_cams = []

#                 for cam_id in req["camera_ids"]:
#                     if cam_id in original_frames:
#                         frames.append(original_frames[cam_id])
#                         valid_cams.append(cam_id)

#                 if not frames:
#                     continue

#                 batch = {
#                     "suspect_ids": [req["server_id"]],
#                     "camera_ids": valid_cams
#                 }

#                 future = transport.send_async(
#                     req["address"],
#                     batch,
#                     frames,
#                     req["initial_mode"]
#                 )

#                 pending.append((user_id, future))

#             t1 = time.time()
#             # -------------------------------------------------
#             # STEP 3: READ NON-BACKEND CAMS (lightweight)
#             # -------------------------------------------------
#             display_frames = {}
#             def read_display(i):
#                 # cam_id = window_start + i
#                 cam_id = display_map[i]
#                 if cam_id not in backend_required:
#                     frame = reader.read_frame(i)
#                     return i, frame
#                 return i, None

#             if executor:
#                 futures = [executor.submit(read_display, i)
#                         for i in range(active)]
#                 ################### Here you can skip passing already read frames to executor outside itself

#                 for f in futures:
#                     i, frame = f.result()
#                     if frame is not None:
#                         display_frames[i] = frame
#             else:
#                 for i in range(active):
#                     i, frame = read_display(i)
#                     if frame is not None:
#                         display_frames[i] = frame
#             t2 = time.time()
#             # -------------------------------------------------
#             # STEP 4: WAIT FOR RESPONSES
#             # -------------------------------------------------
#             annotations = {}

#             for user_id, future in pending:

#                 response = future.result()
#                 if not response:
#                     continue

#                 mapping = user_to_server.get(user_id)
#                 if not mapping:
#                     continue

#                 server_id = mapping["server_id"]

#                 if str(server_id) not in response:
#                     continue

#                 result = response[str(server_id)]

#                 if "error" in result:
#                     print(f"[CLIENT] Server error for user {user_id}: {result['error']}")
#                     router.release(user_id)
#                     tracking_manager.suspects.pop(user_id, None)
#                     user_to_server.pop(user_id, None)
#                     continue

#                 if "coords" in result:
#                     cam = result["camera_id"]
#                     annotations.setdefault(cam, []).append({
#                         "suspect_id": user_id,
#                         "coords": result["coords"]
#                     })
#                     tracking_manager.suspects[user_id]["mode"] = MODE_TRACK
#                     tracking_manager.suspects[user_id]["camera_id"] = result["camera_id"]

#                 if "ReidStatus" in result:
#                     tracking_manager.suspects[user_id]["mode"] = MODE_REID

#                 if "message" in result:
#                     router.release(user_id)
#                     tracking_manager.suspects.pop(user_id, None)
#                     user_to_server.pop(user_id, None)

#             t3 = time.time()
#             # print("Reading Time:",t2-t1)
#             # print("TAT:",t3-t1)
#             # -------------------------------------------------
#             # STEP 5: ANNOTATE + RESIZE + WRITE SHM
#             # -------------------------------------------------
#             for i in range(active):

#                 # cam_id = window_start + i
#                 cam_id = display_map[i]


#                 if cam_id in original_frames:

#                     frame = original_frames[cam_id]

#                     if cam_id in annotations:
#                         for item in annotations[cam_id]:
#                             x1, y1, x2, y2 = map(int, item["coords"])
#                             user_id = item["suspect_id"]
#                             color = COLORS[user_id % len(COLORS)]

#                             cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)

#                             cv2.putText(frame,
#                                         f"ID {user_id}",
#                                         (x1, y1 - 10),
#                                         FONT, 0.6,
#                                         color, 2, LINE)


#                     frame = cv2.resize(frame, (w, h))
#                     PUTTEXT(frame, f"Cam {cam_id}",
#                         (10, 30), FONT, 0.7,
#                         (255, 255, 255), 2, LINE)

#                     bufs[i][:] = frame.reshape(-1)

#                 else:
#                     if skips_count%cfg.get("SKIPS_COUNT",0)==0:

#                         frame = display_frames.get(i)
#                         if frame is None:
#                             continue
#                         PUTTEXT(frame, f"Cam {cam_id}",
#                         (10, 30), FONT, 0.7,
#                         (255, 255, 255), 2, LINE)

#                         bufs[i][:] = frame.reshape(-1)
#                         skips_count+=1
#                         for i in range(active, GRID):
#                             bufs[i][:] = b"\x00" * FRAME_BYTES
#                     else:
#                         skips_count +=1



            
#             # -------------------------------------------------
#             # FPS
#             # -------------------------------------------------
#             FRAMES_PROCESSED += 1
#             now = time.time()

#             if now - FPS_TIME >= 1:
#                 fps = FRAMES_PROCESSED / (now - FPS_TIME)
#                 fps = fps*(1+frames_dropped)
#                 struct.pack_into("f", control.buf, FPS_PRODUCER, fps)
#                 FPS_TIME = now
#                 FRAMES_PROCESSED = 0
#             # if MEASURE and measuring_active:
#             #     current_fps = fps
#             if MEASURE and measuring_active:
#                 loop_end = time.time()
#                 tat_total += (loop_end - loop_start)
#                 frames_measured += 1
#                 fps_total += fps

#             if MEASURE and measuring_active and frames_measured >= FRAME_LIMIT:

#                 avg_tat = tat_total / frames_measured
#                 avg_fps = fps_total /frames_measured

#                 with open(METRIC_FILE, "a") as f:
#                     f.write("\n===== METRICS =====\n")
#                     f.write(f"Frames: {frames_measured}\n")
#                     f.write(f"Avg Turnaround Time (Full Pipeline): {avg_tat:.6f}s\n")
#                     f.write(f"Visible FPS: {avg_fps:.2f}\n")
#                     f.write("===================\n")

#                 print("[METRICS] Written")

#                 # RESET
#                 tat_total = 0.0
#                 frames_measured = 0
#                 measuring_active = False

#             struct.pack_into("I", control.buf, FRAME_IDX, frame_id & 1)
#             frame_id += 1

#     finally:
#         print("[PRODUCER] Sending CLEAR ALL to backend servers...")

#         try:
#             for addr in cfg["server_addresses"][protocol]:
#                 transport.send_async(
#                     addr,
#                     {
#                         "suspect_ids": [],
#                         "camera_ids": []
#                     },
#                     [],
#                     "CLEAR"
#                 )
#         except Exception as e:
#             print("[PRODUCER] Error sending CLEAR:", e)

#         transport.close()
#         reader.close()

#         if executor:
#             executor.shutdown(wait=False)

#         for shm in shms:
#             try:
#                 shm.unlink()
#             except:
#                 pass
#             shm.close()

#         control.close()

#         print("[PRODUCER] Shutdown complete.")



import time
import struct
import os
import cv2
from multiprocessing import shared_memory

from core.constants import *
from readers.pyav_reader import PyAVReader
from readers.opencv_reader import OpenCVReader
from readers.rtsp_reader import RTSPReader
from producer.tracking import TrackingManager
from producer.port_router import SuspectPortRouter
from producer.zmq_transport import ZMQSuspectTransport
from producer.http_transport import HTTPSuspectTransport
from producer.websocket_transport import WebSocketSuspectTransport
from producer.saturation_metrics import SaturationMetricsWriter
from .camerarecommender import CameraRecommender
from sync import overlay as ts_overlay
from concurrent.futures import ThreadPoolExecutor



PUTTEXT = cv2.putText
FONT = cv2.FONT_HERSHEY_SIMPLEX
LINE = cv2.LINE_AA


def producer(cfg):

    rows, cols = cfg["grid_rows"], cfg["grid_cols"]
    GRID = rows * cols
    worker_threads = cfg.get("worker_threads", 1)
    frames_dropped = cfg.get("FRAME_DROP_N", 0)
    skips_count = 0
    CPU_UTILIZE = cfg.get("CPUUtilize", 1)

    saturation_dir = os.environ.get("CSA_PT_SATURATION_DIR")
    saturation_writer = None
    if saturation_dir:
        saturation_writer = SaturationMetricsWriter(
            os.path.join(saturation_dir, "tracking.csv")
        )
        print(f"[SATURATION] Writing tracking metrics to {saturation_dir}")

    # The experiment runner uses actual manually selected POIs. Disable the
    # legacy synthetic-suspect benchmark so it cannot add load or clear them.
    MEASURE = cfg.get("measure_metrics", False) and not saturation_dir
    FRAME_LIMIT = cfg.get("metrics_frame_count", 100)
    METRIC_FILE = cfg.get("metrics_output_file", "metrics.txt")
    PERFORMANCE_MEASURING = cfg.get("PerformanceMeasuring", False) and not saturation_dir
    METRICS_SUSPECT_IMAGE = cfg.get("MetricsSuspectImage", "")
    METRICS_CAMERA_ID = cfg.get("MetricsCameraId", 9)
    METRICS_FRAME_COUNT = cfg.get("MetricsFrameCount", 2000)
    METRICS_SUSPECT_ID = cfg.get("MetricsSuspectId", 9999)

    if MEASURE:
        tat_total = 0.0
        fps_total = 0
        frames_measured = 0
        measuring_active = False

    performance_state = {
        "enabled": PERFORMANCE_MEASURING,
        "started": False,
        "completed": False,
        "start_time": None,
        "tat_total": 0.0,
        "fps_total": 0.0,
        "frames_measured": 0,
    }

    executor = None
    if worker_threads > 1:
        executor = ThreadPoolExecutor(max_workers=worker_threads)
        print(f"[PRODUCER] Frame reading using {worker_threads} threads")
    else:
        print("[PRODUCER] Frame reading single-threaded")


    tracking_manager = TrackingManager()

    # ---------------- CONTROL SHM ----------------
    while True:
        try:
            control = shared_memory.SharedMemory(name=CONTROL_SHM_NAME)
            break
        except:
            time.sleep(0.01)

    while True:
        w = struct.unpack_from("I", control.buf, TILE_W)[0]
        h = struct.unpack_from("I", control.buf, TILE_H)[0]
        if w and h:
            break
        time.sleep(0.01)

    FRAME_BYTES = w * h * 3

    shms, bufs = [], []
    for i in range(GRID):
        shm = shared_memory.SharedMemory(
            name=f"video_shm_{i}",
            create=True,
            size=FRAME_BYTES
        )
        shms.append(shm)
        bufs.append(shm.buf)

    # ---------------- Reader ----------------
    mode = cfg.get("ReaderMode", "pyav").lower()
    if mode=="rtsp":
        reader = RTSPReader(cfg, w, h)
    elif mode=="pyav":
        reader = PyAVReader(cfg, w, h)
    else:
        reader = OpenCVReader(cfg,w,h)
    # reader = RTSPReader(cfg, w, h) if mode == "rtsp" else PyAVReader(cfg, w, h)
    is_rtsp = mode == "rtsp"
    if is_rtsp:
        # Live streams always show the latest frame; FRAME_DROP_N does not apply, so the
        # visible-FPS multiplier below must not inflate the reported rate.
        frames_dropped = 0
    SHOW_TS = bool(cfg.get("ShowTimestamps", False))
    TS_VIDEO_FPS = cfg.get("ORIGINAL_VIDEOFPS", 30)
    protocol = cfg.get("protocol", "zeromq").lower()
    router = SuspectPortRouter(cfg["server_addresses"][protocol])

    
    addresses = cfg["server_addresses"][protocol]

    if protocol == "zeromq":
        transport =  ZMQSuspectTransport(addresses, timeout_ms=cfg.get("backend_timeout_ms", 10000))

    elif protocol == "http":
        transport =  HTTPSuspectTransport(addresses)

    elif protocol == "websocket":
        transport = WebSocketSuspectTransport(addresses)

    # user_id -> {server_id, address}
    user_to_server = {}

    cam_recommender = CameraRecommender(
        reader.total,
        None,
        cfg["NUMCAMSSUGGEST"],
        cfg["RECOMMENDATIONWINDOWSWITCHTIME"]
    )

    window_start = 0
    total_cams = reader.total
    # active = reader.GRID
    active, display_map = reader.swap_window(0)
    tile_lookup = {cam: idx for idx, cam in enumerate(display_map)}
    active_range = set(display_map)

    frame_id = 0

    FRAMES_PROCESSED = 0
    FPS_TIME = time.time()
    auto_swap_interval = cfg.get("SWAPPINGTIME", 0)
    print("Swapping Interval: ",auto_swap_interval)
    last_swap_time = time.time()
    last_manual_swap_time = 0
    last_auto_swap_time = time.time()
    MIN_SWAP_INTERVAL = 4.0
    last_recommender_signature = None
    swap_happened = False
    current_visible_fps = 0.0
    


    previous_missing_cameras = set()

    if performance_state["enabled"]:
        suspect_image = cv2.imread(METRICS_SUSPECT_IMAGE)
        if suspect_image is None:
            print(f"[PERF] Could not read MetricsSuspectImage: {METRICS_SUSPECT_IMAGE}")
            performance_state["enabled"] = False
        elif METRICS_CAMERA_ID >= reader.total:
            print(f"[PERF] MetricsCameraId {METRICS_CAMERA_ID} is out of range for {reader.total} cameras")
            performance_state["enabled"] = False
        elif METRICS_SUSPECT_ID in tracking_manager.suspects:
            print(f"[PERF] MetricsSuspectId {METRICS_SUSPECT_ID} already exists. Auto mode disabled.")
            performance_state["enabled"] = False
        else:
            suspect_image = cv2.cvtColor(suspect_image, cv2.COLOR_BGR2RGB)
            tracking_manager.suspects[METRICS_SUSPECT_ID] = {
                "camera_id": METRICS_CAMERA_ID,
                "roi": None,
                "roi_image": suspect_image,
                "mode": MODE_TRACK,
                "search_cameras": set(),
                "last_seen_frame": 0
            }
            print(
                f"[PERF] Auto metrics suspect registered: "
                f"id={METRICS_SUSPECT_ID}, cam={METRICS_CAMERA_ID}, "
                f"target_frames={METRICS_FRAME_COUNT}"
            )


    try:
        while not struct.unpack_from("I", control.buf, EXIT_FLAG)[0]:
            cycle_started = time.perf_counter()

            if performance_state["enabled"] and not performance_state["completed"]:
                measuring_active = performance_state["started"]
                if measuring_active:
                    loop_start = time.time()
            elif MEASURE and len(tracking_manager.suspects) > 0:
                measuring_active = True
                loop_start = time.time()
            else:
                measuring_active = False

            # -------------------------------------------------
            # WINDOW SWAP HANDLING (CLEAN & RACE-FREE)
            # -------------------------------------------------

            swap_signal = struct.unpack_from("I", control.buf, SWAP_SIGNAL)[0]
            now = time.time()

            external_swap = struct.unpack_from("I", control.buf, SWAP_EXTERNAL_SIGNAL)[0]

            if external_swap == SWAP_EXTERNAL_DO:

                cam_from = struct.unpack_from("I", control.buf, SWAP_FROM_CAM)[0]
                cam_to = struct.unpack_from("I", control.buf, SWAP_TO_CAM)[0]

                print(f"[WINDOW] External Swap {cam_from} → {cam_to}")

                # reader.swap_with_external(cam_from, cam_to)
                display_map = reader.swap_with_external(cam_from, cam_to)
                skips_count = 0
                active_range = set(display_map)

                tile_lookup = {cam: idx for idx, cam in enumerate(display_map)}

                swap_happened = True


                struct.pack_into("I", control.buf, SWAP_EXTERNAL_SIGNAL, SWAP_EXTERNAL_NONE)


            # =================================================
            # MANUAL SWAP HANDLING
            # =================================================
            if swap_signal in (SWAP_NEXT, SWAP_PREV):

                # Manual cooldown check
                if now - last_manual_swap_time >= MIN_SWAP_INTERVAL:

                    if swap_signal == SWAP_NEXT:

                        new_start = window_start + active
                        if new_start >= total_cams:
                            new_start = 0

                    else:  # SWAP_PREV

                        if window_start != 0:
                            new_start = window_start - reader.GRID
                            if new_start < 0:
                                new_start = 0
                        else:
                            new_start = window_start

                    if new_start != window_start:
                        direction = "→" if swap_signal == SWAP_NEXT else "←"
                        print(f"[WINDOW] Manual {direction} {new_start} → {new_start + active - 1}")
                        window_start = new_start
                        # active = reader.swap_window(window_start)
                        active, display_map = reader.swap_window(window_start)
                        skips_count = 0
                        active_range = set(display_map)

                        tile_lookup = {cam: idx for idx, cam in enumerate(display_map)}

                        swap_happened = True


                    # Reset BOTH timers properly
                    last_manual_swap_time = time.time()
                    last_auto_swap_time = time.time()   # 🔥 important

                else:
                    print("[WINDOW] Manual blocked by cooldown")

                struct.pack_into("I", control.buf, SWAP_SIGNAL, SWAP_NONE)


            # =================================================
            # AUTO SWAP (COMPLETELY INDEPENDENT)
            # =================================================
            elif (auto_swap_interval > 0) and (tracking_manager.can_swap):
                # if not tracking_manager.can_swap

                if now - last_auto_swap_time >= auto_swap_interval:

                    new_start = window_start + active
                    if new_start >= total_cams:
                        new_start = 0

                    if new_start != window_start:
                        print(f"[WINDOW] Auto → {new_start} → {new_start + active - 1}")
                        window_start = new_start
                        # active = reader.swap_window(window_start)
                        active, display_map = reader.swap_window(window_start)
                        skips_count = 0
                        active_range = set(display_map)

                        tile_lookup = {cam: idx for idx, cam in enumerate(display_map)}



                    last_auto_swap_time = time.time()
                    last_manual_swap_time = time.time()
            else:
                last_auto_swap_time = time.time()


            # -------------------------------------------------
            # ROI + STOP HANDLING
            # -------------------------------------------------
            tracking_manager.handle_signal(display_map, control, reader, active)
            track_signal = struct.unpack_from("I", control.buf, TRACK_SIGNAL)[0]

            # -------- STOP ONE --------
            if track_signal == TRACK_STOP_ONE:

                user_id = struct.unpack_from("I", control.buf, TRACK_SUSPECT)[0]
                mapping = user_to_server.get(user_id)

                if mapping:
                    transport.send_async(
                        mapping["address"],
                        {
                            "suspect_ids": [mapping["server_id"]],
                            "camera_ids": []
                        },
                        [],
                        "CLEAR"
                    )

                    router.release(user_id)
                    user_to_server.pop(user_id, None)
                    tracking_manager.suspects.pop(user_id, None)
                struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)

            # -------- STOP ALL --------
            elif track_signal == TRACK_STOP_ALL:

                for addr in cfg["server_addresses"][protocol]:
                    transport.send_async(
                        addr,
                        {
                            "suspect_ids": [],
                            "camera_ids": []
                        },
                        [],
                        "CLEAR"
                    )

                router.clear_all()
                user_to_server.clear()
                tracking_manager.suspects.clear()
                struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)

            # -------------------------------------------------
            # INITIATE_TRACKING
            # -------------------------------------------------
            for user_id, info in list(tracking_manager.suspects.items()):

                if info.get("initiated", False):
                    continue

                cam_id = info["camera_id"]

                # if not (window_start <= cam_id < window_start + active):
                if cam_id not in display_map:
                    continue

                suspect_crop = info.get("roi_image")

                if suspect_crop is None or suspect_crop.size == 0:
                    continue


                if suspect_crop.size == 0:
                    continue

                addr = router.assign(user_id)

                future = transport.send_async(
                    addr,
                    {},
                    [suspect_crop],
                    "INITIATE_TRACKING"
                )

                response = future.result()
                info["roi_image"] = None


                if response and "suspect_id" in response:

                    server_id = response["suspect_id"]

                    user_to_server[user_id] = {
                        "server_id": server_id,
                        "address": addr
                    }

                    print(f"[CLIENT] User {user_id} → Server {server_id} @ {addr}")

                    info["initiated"] = True

                    if performance_state["enabled"] and user_id == METRICS_SUSPECT_ID and not performance_state["started"]:
                        performance_state["started"] = True
                        print(
                            f"[PERF] Measurement started on camera {METRICS_CAMERA_ID} "
                            f"for {METRICS_FRAME_COUNT} frames"
                        )

                else:
                    print(f"[CLIENT] INITIATE failed for suspect {user_id}")
                    print(response)
                    router.release(user_id)
                    tracking_manager.suspects.pop(user_id, None)

            # -------------------------------------------------
            # BUILD REQUESTS
            # -------------------------------------------------
            # Scheduling latency: request planning for this cycle (per-POI
            # mode/camera selection incl. recommender, missing-camera check).
            scheduling_started = time.perf_counter()
            recommender_ms = []
            backend_required = set()
            suspect_requests = {}

            for user_id, info in tracking_manager.suspects.items():

                if not info.get("initiated", False):
                    continue

                mapping = user_to_server.get(user_id)
                if not mapping:
                    continue

                addr = mapping["address"]
                server_id = mapping["server_id"]
                cam_id = info["camera_id"]

                if info["mode"] == MODE_TRACK:
                    cams = [cam_id]
                    mode_str = "TRACKING"
                else:
                    recommender_started = time.perf_counter()
                    cams = cam_recommender.get_nearest_cameras(
                        user_id,
                        cam_id,
                        # range(window_start, window_start + active)
                        display_map
                    )
                    recommender_ms.append((time.perf_counter() - recommender_started) * 1000.0)
                    mode_str = "REID"

                suspect_requests[user_id] = {
                    "server_id": server_id,
                    "initial_mode": mode_str,
                    "address": addr,
                    "camera_ids": cams
                }

                backend_required.update(cams)

            current_recommender_signature = tuple(
                sorted([
                    cam
                    for req in suspect_requests.values()
                    if req["initial_mode"] == "REID"
                    for cam in req["camera_ids"]
                ])
            )


            # active_range = set(display_map)
            # active_range = set(range(window_start, window_start + active))
            trigger_message = False

            # 🔹 Swap trigger (manual OR external)
            if swap_happened:
                trigger_message = True

            # 🔹 Recommender change trigger
            if current_recommender_signature != last_recommender_signature:
                if current_recommender_signature:   # only if non-empty
                    trigger_message = True

            # 🔹 Execute check only if event occurred
            if trigger_message:

                # active_range = set(display_map)
                missing_cameras = {
                    cam for cam in backend_required
                    if cam not in active_range
                }

                if missing_cameras:
                    print("[UI MESSAGE] Missing backend cameras:", missing_cameras)

                    struct.pack_into("I", control.buf, BACKEND_MISSING_FLAG, 1)
                    struct.pack_into("I", control.buf, BACKEND_MISSING_COUNT, len(missing_cameras))

                    for idx, cam in enumerate(list(missing_cameras)[:10]):
                        struct.pack_into("I",
                                        control.buf,
                                        BACKEND_MISSING_LIST + idx * 4,
                                        cam)
                else:
                    struct.pack_into("I", control.buf, BACKEND_MISSING_FLAG, 0)

            # 🔹 Update trackers
            last_recommender_signature = current_recommender_signature
            swap_happened = False
            scheduling_ms = (time.perf_counter() - scheduling_started) * 1000.0



            # -------------------------------------------------
            # STEP 1: READ ORIGINAL FRAMES (backend only)
            # -------------------------------------------------
            original_frames = {}
            if is_rtsp:
                # wait until the cameras have new frames (no busy loop) and fix this pass's
                # cut-off time, so every tile shows the same moment
                reader.begin_cycle()
            # Active stream processing starts after the RTSP frame wait.
            stream_started = time.perf_counter()
            def read_backend(cam_id):
                if cam_id in display_map:
                    # local = display_map.index(cam_id)
                    local = tile_lookup[cam_id]
                    frame = reader.read_frame_original(local)

                    return cam_id, frame
                return cam_id, None

            if executor:
                futures = [executor.submit(read_backend, cam_id)
                        for cam_id in backend_required]

                for f in futures:
                    cam_id, frame = f.result()
                    if frame is not None:
                        original_frames[cam_id] = frame
            else:
                for cam_id in backend_required:
                    cam_id, frame = read_backend(cam_id)
                    if frame is not None:
                        original_frames[cam_id] = frame

            # -------------------------------------------------
            # STEP 2: DISPLAY READ / SEND ORDER
            # CPU_UTILIZE = 1  -> overlap send with display reads
            # CPU_UTILIZE = 0  -> read all frames first, then send
            # -------------------------------------------------
            pending = []
            display_frames = {}

            def read_display(i):
                cam_id = display_map[i]
                if cam_id not in backend_required:
                    frame = reader.read_frame(i)
                    return i, frame
                return i, None

            def collect_pending_requests():
                local_pending = []

                for user_id, req in suspect_requests.items():

                    frames = []
                    valid_cams = []

                    for cam_id in req["camera_ids"]:
                        if cam_id in original_frames:
                            frames.append(original_frames[cam_id])
                            valid_cams.append(cam_id)

                    if not frames:
                        continue

                    batch = {
                        "suspect_ids": [req["server_id"]],
                        "camera_ids": valid_cams
                    }

                    future = transport.send_async(
                        req["address"],
                        batch,
                        frames,
                        req["initial_mode"]
                    )

                    local_pending.append((user_id, future))

                return local_pending

            t1 = time.perf_counter()

            if CPU_UTILIZE == 1:
                pending = collect_pending_requests()

                # -------------------------------------------------
                # STEP 3: READ NON-BACKEND CAMS (lightweight)
                # -------------------------------------------------
                if executor:
                    futures = [executor.submit(read_display, i)
                            for i in range(active)]

                    for f in futures:
                        i, frame = f.result()
                        if frame is not None:
                            display_frames[i] = frame
                else:
                    for i in range(active):
                        i, frame = read_display(i)
                        if frame is not None:
                            display_frames[i] = frame
            else:
                # Sequential baseline for performance comparison:
                # read everything first, then send requests, then wait.
                if executor:
                    futures = [executor.submit(read_display, i)
                            for i in range(active)]

                    for f in futures:
                        i, frame = f.result()
                        if frame is not None:
                            display_frames[i] = frame
                else:
                    for i in range(active):
                        i, frame = read_display(i)
                        if frame is not None:
                            display_frames[i] = frame

                pending = collect_pending_requests()

            t2 = time.perf_counter()
            # -------------------------------------------------
            # STEP 4: WAIT FOR RESPONSES
            # -------------------------------------------------
            annotations = {}

            for user_id, future in pending:

                response = future.result()
                if not response:
                    continue

                mapping = user_to_server.get(user_id)
                if not mapping:
                    continue

                server_id = mapping["server_id"]

                if str(server_id) not in response:
                    continue

                result = response[str(server_id)]

                if "error" in result:
                    print(f"[CLIENT] Server error for user {user_id}: {result['error']}")
                    router.release(user_id)
                    tracking_manager.suspects.pop(user_id, None)
                    user_to_server.pop(user_id, None)
                    continue

                if "coords" in result:
                    cam = result["camera_id"]
                    annotations.setdefault(cam, []).append({
                        "suspect_id": user_id,
                        "coords": result["coords"]
                    })
                    tracking_manager.suspects[user_id]["mode"] = MODE_TRACK
                    tracking_manager.suspects[user_id]["camera_id"] = result["camera_id"]

                if "ReidStatus" in result:
                    tracking_manager.suspects[user_id]["mode"] = MODE_REID

                if "message" in result:
                    router.release(user_id)
                    tracking_manager.suspects.pop(user_id, None)
                    user_to_server.pop(user_id, None)

            t3 = time.perf_counter()
            # print("Reading Time:",t2-t1)
            # print("TAT:",t3-t1)
            # -------------------------------------------------
            # STEP 5: ANNOTATE + RESIZE + WRITE SHM
            # -------------------------------------------------
            for i in range(active):

                # cam_id = window_start + i
                cam_id = display_map[i]


                if cam_id in original_frames:

                    frame = original_frames[cam_id]

                    if cam_id in annotations:
                        for item in annotations[cam_id]:
                            x1, y1, x2, y2 = map(int, item["coords"])
                            user_id = item["suspect_id"]
                            color = COLORS[user_id % len(COLORS)]

                            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)

                            cv2.putText(frame,
                                        f"ID {user_id}",
                                        (x1, y1 - 10),
                                        FONT, 0.6,
                                        color, 2, LINE)


                    frame = cv2.resize(frame, (w, h))
                    PUTTEXT(frame, f"Cam {cam_id}",
                        (10, 30), FONT, 0.7,
                        (255, 255, 255), 2, LINE)
                    if SHOW_TS:
                        ts_overlay.draw(frame, ts_overlay.tile_text(reader, i, cfg, TS_VIDEO_FPS))

                    bufs[i][:] = frame.reshape(-1)

                else:
                    if skips_count%cfg.get("SKIPS_COUNT",0)==0:

                        frame = display_frames.get(i)
                        if frame is None:
                            continue
                        PUTTEXT(frame, f"Cam {cam_id}",
                        (10, 30), FONT, 0.7,
                        (255, 255, 255), 2, LINE)
                        if SHOW_TS:
                            ts_overlay.draw(frame, ts_overlay.tile_text(reader, i, cfg, TS_VIDEO_FPS))

                        bufs[i][:] = frame.reshape(-1)
                        skips_count+=1
                        for i in range(active, GRID):
                            bufs[i][:] = b"\x00" * FRAME_BYTES
                    else:
                        skips_count +=1

            t4 = time.perf_counter()
            # reads + dispatch (stream_started..t2) and display output (t3..t4);
            # the backend response wait (t2..t3) is excluded.
            active_stream_ms = ((t2 - stream_started) + (t4 - t3)) * 1000.0


            # -------------------------------------------------
            # FPS
            # -------------------------------------------------
            FRAMES_PROCESSED += 1
            now = time.time()

            if now - FPS_TIME >= 1:
                fps = FRAMES_PROCESSED / (now - FPS_TIME)
                fps = fps*(1+frames_dropped)
                current_visible_fps = fps
                struct.pack_into("f", control.buf, FPS_PRODUCER, fps)
                FPS_TIME = now
                FRAMES_PROCESSED = 0
            # if MEASURE and measuring_active:
            #     current_fps = fps
            if performance_state["enabled"] and measuring_active and not performance_state["completed"]:
                loop_end = time.time()
                performance_state["tat_total"] += (loop_end - loop_start)
                performance_state["frames_measured"] += 1
                performance_state["fps_total"] += current_visible_fps

                if performance_state["frames_measured"] >= METRICS_FRAME_COUNT:

                    avg_tat = performance_state["tat_total"] / max(performance_state["frames_measured"], 1)
                    avg_fps = performance_state["fps_total"] / max(performance_state["frames_measured"], 1)

                    with open(METRIC_FILE, "a") as f:
                        f.write("\n===== METRICS =====\n")
                        f.write(f"Frames: {performance_state['frames_measured']}\n")
                        f.write(f"Avg Turnaround Time (Full Pipeline): {avg_tat:.6f}s\n")
                        f.write(f"Visible FPS: {avg_fps:.2f}\n")
                        f.write("===================\n")

                    print("[PERF] ===== METRICS =====")
                    print(f"[PERF] Frames: {performance_state['frames_measured']}")
                    print(f"[PERF] Avg Turnaround Time (Full Pipeline): {avg_tat:.6f}s")
                    print(f"[PERF] Visible FPS: {avg_fps:.2f}")
                    print("[PERF] ===================")

                    for addr in cfg["server_addresses"][protocol]:
                        transport.send_async(
                            addr,
                            {
                                "suspect_ids": [],
                                "camera_ids": []
                            },
                            [],
                            "CLEAR"
                        )

                    router.clear_all()
                    user_to_server.clear()
                    tracking_manager.suspects.clear()
                    performance_state["completed"] = True
                    print("[PERF] CLEAR sent after timed measurement")

            elif MEASURE and measuring_active:
                loop_end = time.time()
                tat_total += (loop_end - loop_start)
                frames_measured += 1
                fps_total += current_visible_fps

            if MEASURE and measuring_active and frames_measured >= FRAME_LIMIT:

                avg_tat = tat_total / frames_measured
                avg_fps = fps_total /frames_measured

                with open(METRIC_FILE, "a") as f:
                    f.write("\n===== METRICS =====\n")
                    f.write(f"Frames: {frames_measured}\n")
                    f.write(f"Avg Turnaround Time (Full Pipeline): {avg_tat:.6f}s\n")
                    f.write(f"Visible FPS: {avg_fps:.2f}\n")
                    f.write("===================\n")

                print("[METRICS] Written")

                # RESET
                tat_total = 0.0
                frames_measured = 0
                measuring_active = False

            if saturation_writer:
                poi_count = sum(
                    suspect_id != METRICS_SUSPECT_ID
                    for suspect_id in tracking_manager.suspects
                )
                saturation_writer.record(
                    loop_ms=(time.perf_counter() - cycle_started) * 1000.0,
                    backend_ms=(t3 - t1) * 1000.0 if pending else None,
                    display_fps=current_visible_fps,
                    poi_count=poi_count,
                    active_cameras=len(display_map),
                    backend_cameras=len(backend_required),
                    scheduling_ms=scheduling_ms,
                    active_stream_ms=active_stream_ms,
                    recommender_ms=recommender_ms,
                )

            struct.pack_into("I", control.buf, FRAME_IDX, frame_id & 1)
            frame_id += 1

    finally:
        print("[PRODUCER] Sending CLEAR ALL to backend servers...")

        if saturation_writer:
            saturation_writer.close()

        try:
            for addr in cfg["server_addresses"][protocol]:
                transport.send_async(
                    addr,
                    {
                        "suspect_ids": [],
                        "camera_ids": []
                    },
                    [],
                    "CLEAR"
                )
        except Exception as e:
            print("[PRODUCER] Error sending CLEAR:", e)

        transport.close()
        reader.close()

        if executor:
            executor.shutdown(wait=False)

        for shm in shms:
            try:
                shm.unlink()
            except:
                pass
            shm.close()

        control.close()

        print("[PRODUCER] Shutdown complete.")

