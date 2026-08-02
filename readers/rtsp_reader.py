import av
import cv2
import time
import traceback
import av.logging

# Enable FFmpeg logs (remove or change to ERROR in production)
av.logging.set_level(av.logging.INFO)

cv2.setNumThreads(1)
cv2.ocl.setUseOpenCL(False)


class RTSPReader:
    def __init__(self, cfg, w, h):
        self.urls = cfg["rtsp_urls"]
        self.total = len(self.urls)
        self.GRID = cfg["grid_rows"] * cfg["grid_cols"]

        self.w = w
        self.h = h

        self.containers = []
        self.streams = []
        self.demuxers = []
        self.window_start = 0

        print("RTSPReader initializing...")
        self.swap_window(0)

    # -------------------------------------------------
    # Open stream (Cloud-compatible)
    # -------------------------------------------------
    def _open_stream(self, url):
        print(f"Opening RTSP stream: {url}")

        try:
            container = av.open(
                url,
                options={
                    "rtsp_transport": "tcp",      # stable for internet
                    "stimeout": "5000000",        # 5 sec socket timeout
                    "probesize": "500000",        # allow codec probing
                    "analyzeduration": "2000000", # 2 sec probe window
                    "buffer_size": "1048576"
                }
            )

            print("RTSP connected successfully")
            return container

        except Exception:
            print("RTSP open failed:")
            traceback.print_exc()
            return None

    # -------------------------------------------------
    # Swap active cameras
    # -------------------------------------------------
    def swap_window(self, start):
        print("Swapping RTSP window...")
        self.close()

        self.window_start = start
        self.containers = []
        self.streams = []
        self.demuxers = []

        for idx, url in enumerate(self.urls[start:start + self.GRID]):
            container = self._open_stream(url)

            if container is None:
                self.containers.append(None)
                self.streams.append(None)
                self.demuxers.append(None)
                continue

            try:
                stream = container.streams.video[0]
                stream.thread_type = "AUTO"

                self.containers.append(container)
                self.streams.append(stream)
                self.demuxers.append(container.demux(stream))

                print(f"Camera {idx} stream ready")

            except Exception:
                print("Stream setup error:")
                traceback.print_exc()
                self.containers.append(None)
                self.streams.append(None)
                self.demuxers.append(None)

        return len(self.containers)

    # -------------------------------------------------
    # Read frame (Live stream — no frame drop logic)
    # -------------------------------------------------
    def read_frame(self, i):
        if self.containers[i] is None:
            return None

        try:
            packet = next(self.demuxers[i])
        except StopIteration:
            return None
        except Exception as e:
            print(f"Demux error cam {i}: {e}")
            return None

        for frame in packet.decode():
            try:
                frame = frame.reformat(self.w, self.h, "rgb24")
                return frame.to_ndarray()
            except Exception:
                print("Frame decode error:")
                traceback.print_exc()
                return None

        return None

    # -------------------------------------------------
    # Graceful shutdown
    # -------------------------------------------------
    def close(self):
        print("Closing RTSP streams...")

        for container in self.containers:
            if container:
                try:
                    container.close()
                except:
                    pass
