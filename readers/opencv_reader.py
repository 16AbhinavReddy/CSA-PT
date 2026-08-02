import cv2
import gc

cv2.setNumThreads(1)
cv2.ocl.setUseOpenCL(False)


class OpenCVReader:
    def __init__(self, cfg, w, h):
        self.files = cfg["video_files"]
        self.total = len(self.files)
        self.GRID = cfg["grid_rows"] * cfg["grid_cols"]
        self.FRAME_DROP_N = cfg.get("FRAME_DROP_N", 0)

        self.w = w
        self.h = h
        self.resize_dim = (w, h)

        # Per TILE state
        self.resume_frame = [0] * self.GRID
        self.frame_cnt = [0] * self.GRID

        self.caps = []
        self.display_map = []

        self.window_start = 0

        self.swap_window(0)

    # =====================================================
    # WINDOW SWAP
    # =====================================================
    def swap_window(self, start):

        old_caps = self.caps

        self.window_start = start
        self.caps = []
        self.display_map = []

        end = min(start + self.GRID, self.total)

        for tile_idx, cam_id in enumerate(range(start, end)):

            cap = cv2.VideoCapture(self.files[cam_id], cv2.CAP_FFMPEG)

            # 🔥 Reduce latency
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

            # Resume
            rf = self.resume_frame[tile_idx]
            if rf > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, rf)

            self.caps.append(cap)
            self.display_map.append(cam_id)

            self.resume_frame[tile_idx] = 0
            self.frame_cnt[tile_idx] = 0

        for c in old_caps:
            try:
                c.release()
            except:
                pass

        gc.collect()

        return len(self.caps), self.display_map.copy()

    # =====================================================
    # SWAP CAMERA
    # =====================================================
    def swap_with_external(self, visible_cam, new_cam):

        if visible_cam not in self.display_map:
            print("[SWAP] Visible cam not currently displayed.")
            return self.display_map.copy()

        if new_cam >= self.total:
            print("[SWAP] Invalid new camera ID.")
            return self.display_map.copy()

        tile_idx = self.display_map.index(visible_cam)
        rf = self.resume_frame[tile_idx]

        try:
            self.caps[tile_idx].release()
        except:
            pass

        cap = cv2.VideoCapture(self.files[new_cam], cv2.CAP_FFMPEG)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        if rf > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, rf)

        self.caps[tile_idx] = cap
        self.frame_cnt[tile_idx] = 0
        self.display_map[tile_idx] = new_cam

        print(f"[SWAP] Replaced Cam {visible_cam} → Cam {new_cam}")

        return self.display_map.copy()

    # =====================================================
    # RESET DISPLAY
    # =====================================================
    def reset_display(self):
        return self.swap_window(self.window_start)

    # =====================================================
    # READ FRAME (🔥 MAX SPEED)
    # =====================================================
    def read_frame(self, tile_idx):

        cap = self.caps[tile_idx]
        drop_n = self.FRAME_DROP_N

        # 🔥 Fast frame skip (decode-free)
        if drop_n > 1:
            for _ in range(drop_n - 1):
                if not cap.grab():
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    return None

        ret, frame = cap.read()

        if not ret:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            return None

        # Counters
        self.frame_cnt[tile_idx] += 1
        self.resume_frame[tile_idx] += drop_n if drop_n else 1

        # 🔥 BGR → RGB (FASTEST way)
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

        # Resize
        return cv2.resize(frame, self.resize_dim, interpolation=cv2.INTER_LINEAR)

    # =====================================================
    # READ ORIGINAL RESOLUTION
    # =====================================================
    def read_frame_original(self, tile_idx):

        cap = self.caps[tile_idx]
        drop_n = self.FRAME_DROP_N

        if drop_n > 1:
            for _ in range(drop_n - 1):
                if not cap.grab():
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    return None

        ret, frame = cap.read()

        if not ret:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            return None

        self.frame_cnt[tile_idx] += 1
        self.resume_frame[tile_idx] += drop_n if drop_n else 1

        # 🔥 Convert to RGB
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        return frame

    # =====================================================
    # CLOSE
    # =====================================================
    def close(self):
        for cap in self.caps:
            try:
                cap.release()
            except:
                pass