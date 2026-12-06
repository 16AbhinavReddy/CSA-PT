import struct
import sys
import cv2
import threading
from core.constants import *


def _bring_to_front(title):
    """Windows: raise the OpenCV window and give it keyboard focus (no-op elsewhere)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        u32 = ctypes.windll.user32
        hwnd = u32.FindWindowW(None, title)
        if hwnd:
            u32.ShowWindow(hwnd, 5)            # SW_SHOW
            u32.SetForegroundWindow(hwnd)      # allowed: the renderer granted it on click
    except Exception:
        pass


class TrackingManager:

    def __init__(self):
        self.suspects = {}

        # ROI threading state
        self.roi_thread = None
        self.roi_running = False
        self.roi_result = None
        self.roi_lock = threading.Lock()

    # =====================================================
    # 🔥 NEW PROPERTY (DOES NOT ALTER ANYTHING ELSE)
    # =====================================================
    @property
    def can_swap(self):
        """
        Swapping allowed only when:
        - No ROI selection running
        - No active suspects
        """
        return (not self.roi_running) and (len(self.suspects) == 0)

    # =====================================================
    # MAIN ENTRY
    # =====================================================
    def handle_signal(self, window_start, control, reader, active):

        track_signal = struct.unpack_from("I", control.buf, TRACK_SIGNAL)[0]

        if track_signal == TRACK_NONE:
            self._check_roi_completion()
            return

        if track_signal == TRACK_REQUEST_ROI:
            self._handle_roi_request(window_start, control, reader, active)

        elif track_signal == TRACK_STOP_ONE:
            self._handle_stop_one(control)

        elif track_signal == TRACK_STOP_ALL:
            self._handle_stop_all(control)

        # Always check ROI completion
        self._check_roi_completion()

    # =====================================================
    # ROI REQUEST (ASYNC START)
    # =====================================================
    def _handle_roi_request(self, display_map, control, reader, active):

        if self.roi_running:
            print("[TRACK] A 'Select ROI' window is already open: finish or cancel it first")
            struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)
            return

        cam = struct.unpack_from("I", control.buf, TRACK_CAM)[0]
        suspect = struct.unpack_from("I", control.buf, TRACK_SUSPECT)[0]
        mode = struct.unpack_from("I", control.buf, TRACK_MODE)[0]

        # if not (window_start <= cam < window_start + active):
        if cam not in display_map:
            print(f"[TRACK] Cam {cam} not visible (showing {list(display_map)}). Ignored.")
            struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)
            return

        if suspect in self.suspects:
            print(f"[TRACK] Suspect {suspect} already exists.")
            struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)
            return

        # local_cam = cam - window_start
        local_cam = display_map.index(cam)

        frame = None

        # for i in range(active):
        for i in range(len(display_map)):
            if i == local_cam:
                frame = reader.read_frame_original(i)
            else:
                _ = reader.read_frame(i)

        if frame is None:
            print(f"[TRACK] No frame available for Cam {cam}")
            struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)
            return

        self.roi_running = True

        self.roi_thread = threading.Thread(
            target=self._roi_worker,
            args=(frame.copy(), cam, suspect, mode),
            daemon=True
        )
        self.roi_thread.start()

        struct.pack_into("I", control.buf, TRACK_SIGNAL, TRACK_NONE)

    # =====================================================
    # ROI THREAD WORKER
    # =====================================================
    def _roi_worker(self, frame, cam, suspect, mode):

        frame_bgr = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)

        # The window is created by this (background) process while the user is in the
        # maximized renderer window, so Windows would open it *behind* that window.
        # Keep it on top and give it keyboard focus.
        name = f"Select ROI - Cam {cam}"
        cv2.namedWindow(name, cv2.WINDOW_AUTOSIZE)
        try:
            cv2.setWindowProperty(name, cv2.WND_PROP_TOPMOST, 1)
        except cv2.error:
            pass
        _bring_to_front(name)

        roi = cv2.selectROI(
            name,
            frame_bgr,
            fromCenter=False,
            showCrosshair=True
        )

        cv2.destroyAllWindows()

        x, y, w, h = roi

        if w > 0 and h > 0:
            cropped = frame[y:y+h, x:x+w].copy()
            result = (suspect, cam, (x, y, w, h), mode, cropped)
        else:
            result = (suspect, cam, None, mode, None)

        with self.roi_lock:
            self.roi_result = result

    # =====================================================
    # ROI COMPLETION CHECK
    # =====================================================
    def _check_roi_completion(self):

        if self.roi_running and self.roi_thread is not None:
            if not self.roi_thread.is_alive():

                with self.roi_lock:
                    result = self.roi_result

                self.roi_running = False
                self.roi_thread = None
                self.roi_result = None

                if result is None:
                    return

                suspect, cam, roi, mode, cropped = result

                if roi is not None and cropped is not None:

                    x, y, w, h = roi

                    self.suspects[suspect] = {
                        "camera_id": cam,
                        "roi": (int(x), int(y), int(w), int(h)),
                        "roi_image": cropped,
                        "mode": mode,
                        "search_cameras": set(),
                        "last_seen_frame": 0
                    }

                    print(f"[TRACK] Suspect {suspect} REGISTERED on Cam {cam}")

                else:
                    print(f"[TRACK] ROI cancelled for Suspect {suspect}")

    # =====================================================
    # STOP ONE
    # =====================================================
    def _handle_stop_one(self, control):

        suspect = struct.unpack_from("I", control.buf, TRACK_SUSPECT)[0]

        if suspect in self.suspects:
            self.suspects.pop(suspect)
            print(f"[TRACK] Suspect {suspect} STOPPED")
        else:
            print(f"[TRACK] Suspect {suspect} not found")

    # =====================================================
    # STOP ALL
    # =====================================================
    def _handle_stop_all(self, control):

        if self.suspects:
            print(f"[TRACK] Stopping ALL suspects ({len(self.suspects)})")
        else:
            print("[TRACK] No suspects to stop")

        self.suspects.clear()
