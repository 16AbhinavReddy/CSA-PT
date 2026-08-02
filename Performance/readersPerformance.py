import av
import cv2
import time
import numpy as np

# =========================
# CONFIG
# =========================
VIDEO_PATH = "D:/BTP_PERSONREID/TransferNow-20250815ofiFE5eD/0auto_converted.mp4"
NUM_FRAMES = 5000
FRAME_DROP_N = 2

cv2.setNumThreads(1)
cv2.ocl.setUseOpenCL(False)


# ============================================================
# OPENCV BENCHMARK (unchanged - already correct)
# ============================================================
def benchmark_opencv():

    cap = cv2.VideoCapture(VIDEO_PATH, cv2.CAP_FFMPEG)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    read_times = []
    drop_times = []

    produced = 0

    while produced < NUM_FRAMES:

        if FRAME_DROP_N > 1:
            t0 = time.perf_counter()

            for _ in range(FRAME_DROP_N - 1):
                if not cap.grab():
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    break

            t1 = time.perf_counter()
            drop_times.append(t1 - t0)

        t0 = time.perf_counter()

        ret, frame = cap.read()
        if not ret:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            continue

        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

        t1 = time.perf_counter()
        read_times.append(t1 - t0)

        produced += 1

    cap.release()

    return np.mean(read_times), np.mean(drop_times)


# ============================================================
# PYAV BENCHMARK (accurate decode attribution)
# ============================================================
def benchmark_pyav():

    container = av.open(VIDEO_PATH)
    stream = container.streams.video[0]
    stream.thread_type = "AUTO"

    demuxer = container.demux(stream)

    read_times = []
    drop_times = []

    frame_cnt = 0
    produced = 0

    last_time = time.perf_counter()

    while produced < NUM_FRAMES:

        try:
            pkt = next(demuxer)
        except StopIteration:
            container.seek(0)
            demuxer = container.demux(stream)
            continue

        for frame in pkt.decode():

            now = time.perf_counter()
            elapsed = now - last_time
            last_time = now

            frame_cnt += 1

            # ---------------- DROP (includes decode implicitly)
            if FRAME_DROP_N and frame_cnt % FRAME_DROP_N != 1:
                drop_times.append(elapsed)
                continue

            # ---------------- READ (add conversion cost on top)
            t0 = time.perf_counter()

            _ = frame.to_ndarray(format="rgb24")

            t1 = time.perf_counter()

            # total = decode portion (elapsed) + conversion portion
            read_times.append(elapsed + (t1 - t0))

            produced += 1

            if produced >= NUM_FRAMES:
                break

    container.close()

    return np.mean(read_times), np.mean(drop_times)


# ============================================================
# RUN
# ============================================================
if __name__ == "__main__":

    print("Running OpenCV benchmark...")
    ocv_read, ocv_drop = benchmark_opencv()

    print("Running PyAV benchmark...")
    av_read, av_drop = benchmark_pyav()

    print("\n========== RESULTS ==========")
    print(f"OpenCV  -> Read: {ocv_read*1000:.3f} ms | Drop: {ocv_drop*1000:.3f} ms")
    print(f"PyAV    -> Read: {av_read*1000:.3f} ms | Drop: {av_drop*1000:.3f} ms")