import av
import cv2
import time
import gc

cv2.setNumThreads(1)
cv2.ocl.setUseOpenCL(False)


class PyAVReader:
    def __init__(self, cfg, w, h):
        self.files = cfg["video_files"]
        self.total = len(self.files)
        self.GRID = cfg["grid_rows"] * cfg["grid_cols"]
        self.FRAME_DROP_N = cfg.get("FRAME_DROP_N", 0)

        self.w = w
        self.h = h

        # Per TILE state (not per camera globally)
        self.resume_pts = [0.0] * self.GRID
        self.frame_cnt = [0] * self.GRID

        self.containers = []
        self.streams = []
        self.demuxers = []

        # Mapping: tile_index -> global_camera_id
        self.display_map = []

        self.window_start = 0

        self.swap_window(0)

    # =====================================================
    # WINDOW SWAP (NORMAL PAGINATION)
    # =====================================================
    def swap_window(self, start):

        old_containers = self.containers

        self.window_start = start
        self.containers = []
        self.streams = []
        self.demuxers = []
        self.display_map = []

        end = min(start + self.GRID, self.total)
        cam_ids = list(range(start, end))

        for tile_idx, cam_id in enumerate(cam_ids):

            path = self.files[cam_id]
            c = av.open(path)
            s = c.streams.video[0]
            s.thread_type = "AUTO"
            # s.codec_context.thread_count = 4

            rpt = self.resume_pts[tile_idx]
            if rpt > 0:
                try:
                    target = int(rpt / s.time_base)
                    c.seek(target, stream=s, backward=True)

                    for pkt in c.demux(s):
                        for fr in pkt.decode():
                            if fr.pts is not None and fr.pts * s.time_base >= rpt:
                                break
                        else:
                            continue
                        break
                except av.AVError:
                    pass

            self.containers.append(c)
            self.streams.append(s)
            self.demuxers.append(c.demux(s))
            self.display_map.append(cam_id)

            self.resume_pts[tile_idx] = 0.0
            self.frame_cnt[tile_idx] = 0

        # Close old containers safely
        for c in old_containers:
            try:
                c.close()
            except:
                pass

        gc.collect()

        return len(self.containers), self.display_map.copy()

    # =====================================================
    # SWAP VISIBLE CAMERA WITH NON-VISIBLE CAMERA
    # =====================================================
    def swap_with_external(self, visible_cam, new_cam):

        if visible_cam not in self.display_map:
            print("[SWAP] Visible cam not currently displayed.")
            return self.display_map.copy()

        if new_cam >= self.total:
            print("[SWAP] Invalid new camera ID.")
            return self.display_map.copy()

        tile_idx = self.display_map.index(visible_cam)

        # Save current playback timestamp of this tile
        resume_time = self.resume_pts[tile_idx]

        # Close old container
        try:
            self.containers[tile_idx].close()
        except:
            pass

        # Open new container
        path = self.files[new_cam]
        c = av.open(path)
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        # s.codec_context.thread_count = 4

        # 🔥 SEEK TO SAME PLAYBACK TIME (LIKE swap_window)
        if resume_time > 0:
            try:
                target = int(resume_time / s.time_base)
                c.seek(target, stream=s, backward=True)

                for pkt in c.demux(s):
                    for fr in pkt.decode():
                        if fr.pts is not None and fr.pts * s.time_base >= resume_time:
                            break
                    else:
                        continue
                    break
            except av.AVError:
                pass

        # Assign new container
        self.containers[tile_idx] = c
        self.streams[tile_idx] = s
        self.demuxers[tile_idx] = c.demux(s)

        # Keep resume time (don't reset!)
        # self.resume_pts[tile_idx] = 0.0  ❌ REMOVE THIS
        self.frame_cnt[tile_idx] = 0

        self.display_map[tile_idx] = new_cam

        print(f"[SWAP] Replaced Cam {visible_cam} → Cam {new_cam}")

        return self.display_map.copy()


    # =====================================================
    # RESET DISPLAY TO CURRENT WINDOW
    # =====================================================
    def reset_display(self):
        return self.swap_window(self.window_start)

    # =====================================================
    # READ FRAME (RESIZED)
    # =====================================================
    def read_frame(self, tile_idx):

        while True:
            try:
                pkt = next(self.demuxers[tile_idx])
            except StopIteration:
                self.containers[tile_idx].seek(0)
                self.demuxers[tile_idx] = self.containers[tile_idx].demux(
                    self.streams[tile_idx]
                )
                return None

            for frame in pkt.decode():

                # self.frame_cnt[tile_idx] += 1

                # if self.FRAME_DROP_N and \
                #    self.frame_cnt[tile_idx] % (self.FRAME_DROP_N) != 1:
                #     continue
                self.frame_cnt[tile_idx] += 1

                if self.FRAME_DROP_N > 0 and \
                (self.frame_cnt[tile_idx] - 1) % (self.FRAME_DROP_N + 1) != 0:
                    continue

                if frame.pts is not None:
                    self.resume_pts[tile_idx] = (
                        frame.pts * self.streams[tile_idx].time_base
                    )

                frame = frame.reformat(self.w, self.h, "rgb24")
                return frame.to_ndarray()

    # =====================================================
    # READ FRAME ORIGINAL RESOLUTION
    # =====================================================
    def read_frame_original(self, tile_idx):

        while True:
            try:
                pkt = next(self.demuxers[tile_idx])
            except StopIteration:
                self.containers[tile_idx].seek(0)
                self.demuxers[tile_idx] = self.containers[tile_idx].demux(
                    self.streams[tile_idx]
                )
                return None

            for frame in pkt.decode():

                # self.frame_cnt[tile_idx] += 1

                # if self.FRAME_DROP_N and \
                #    self.frame_cnt[tile_idx] % (self.FRAME_DROP_N) != 1:
                #     continue
                self.frame_cnt[tile_idx] += 1

                if self.FRAME_DROP_N > 0 and \
                (self.frame_cnt[tile_idx] - 1) % (self.FRAME_DROP_N + 1) != 0:
                    continue

                if frame.pts is not None:
                    self.resume_pts[tile_idx] = (
                        frame.pts * self.streams[tile_idx].time_base
                    )

                frame = frame.reformat(format="rgb24")
                return frame.to_ndarray()

    # =====================================================
    # CLOSE EVERYTHING
    # =====================================================
    def close(self):
        for c in self.containers:
            try:
                c.close()
            except:
                pass
