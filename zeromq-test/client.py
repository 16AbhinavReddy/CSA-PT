
import cv2
import zmq
import msgpack
import time

# --------------------------------
# Configuration
# --------------------------------

SERVER_IP = "192.168.1.105"  # Replace with server IP
PORT = 5555

VIDEO_PATH = "input.mp4"
JPEG_QUALITY = 85

# --------------------------------
# Initialize ZeroMQ
# --------------------------------

context = zmq.Context()
socket = context.socket(zmq.REQ)

socket.connect(f"tcp://{SERVER_IP}:{PORT}")

# --------------------------------
# Open video
# --------------------------------

cap = cv2.VideoCapture(VIDEO_PATH)

if not cap.isOpened():
    raise RuntimeError("Cannot open video file")

source_fps = cap.get(cv2.CAP_PROP_FPS)
frame_interval = 1.0 / source_fps if source_fps > 0 else 0

print(f"Source Video FPS: {source_fps:.2f}")
print("Starting video transmission...\n")

# --------------------------------
# Statistics
# --------------------------------

frame_id = 0
total_latency = 0.0
min_latency = float("inf")
max_latency = 0.0

fps_count = 0
fps_start = time.perf_counter()

total_start = time.perf_counter()

# --------------------------------
# Video transmission
# --------------------------------

try:

    while True:

        frame_start = time.perf_counter()

        ret, frame = cap.read()

        if not ret:
            break

        # Step 1: JPEG encoding
        success, encoded_frame = cv2.imencode(
            ".jpg",
            frame,
            [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY]
        )

        if not success:
            continue

        # Step 2: MessagePack serialization
        message = {
            "type": "frame",
            "frame_id": frame_id,
            "frame": encoded_frame.tobytes()
        }

        packed_data = msgpack.packb(
            message,
            use_bin_type=True
        )

        # --------------------------------
        # Step 3: Measure network RTT
        # Encoding and serialization are excluded
        # --------------------------------

        send_time = time.perf_counter()

        socket.send(packed_data)

        # Wait for server acknowledgement
        response_data = socket.recv()

        receive_time = time.perf_counter()

        latency_ms = (receive_time - send_time) * 1000

        # --------------------------------
        # Update latency statistics
        # --------------------------------

        total_latency += latency_ms
        min_latency = min(min_latency, latency_ms)
        max_latency = max(max_latency, latency_ms)

        fps_count += 1
        frame_id += 1

        # --------------------------------
        # Calculate FPS
        # --------------------------------

        elapsed = time.perf_counter() - fps_start

        if elapsed >= 1.0:

            client_fps = fps_count / elapsed

            print(
                f"Frame: {frame_id} | "
                f"Client FPS: {client_fps:.2f} | "
                f"Network RTT: {latency_ms:.2f} ms"
            )

            fps_count = 0
            fps_start = time.perf_counter()

        # Maintain original video FPS
        processing_time = time.perf_counter() - frame_start

        sleep_time = frame_interval - processing_time

        if sleep_time > 0:
            time.sleep(sleep_time)

    # --------------------------------
    # Send termination message
    # --------------------------------

    socket.send(
        msgpack.packb({"type": "end"}, use_bin_type=True)
    )

    socket.recv()

finally:

    cap.release()
    socket.close()
    context.term()

# --------------------------------
# Final statistics
# --------------------------------

total_time = time.perf_counter() - total_start

print("\n========== CLIENT STATISTICS ==========")

print(f"Total Frames Sent: {frame_id}")
print(f"Total Transmission Time: {total_time:.2f} seconds")

if frame_id > 0:

    print(f"Average FPS: {frame_id / total_time:.2f}")

    print(f"Average Network RTT: {total_latency / frame_id:.2f} ms")
    print(f"Minimum Network RTT: {min_latency:.2f} ms")
    print(f"Maximum Network RTT: {max_latency:.2f} ms")

    print(
        f"Approx. One-way Latency: "
        f"{(total_latency / frame_id) / 2:.2f} ms"
    )

print("=======================================")

