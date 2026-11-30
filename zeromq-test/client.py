
import cv2
import zmq
import msgpack
import time

# Server configuration
SERVER_IP = "127.0.0.1"  # Replace with server IP
PORT = 5555

VIDEO_PATH = "input.mp4"

# Initialize ZeroMQ
context = zmq.Context()
socket = context.socket(zmq.REQ)
socket.connect(f"tcp://{SERVER_IP}:{PORT}")

# Open video
cap = cv2.VideoCapture(VIDEO_PATH)

if not cap.isOpened():
    raise RuntimeError("Cannot open video file")

source_fps = cap.get(cv2.CAP_PROP_FPS)
frame_interval = 1.0 / source_fps if source_fps > 0 else 0

frame_id = 0
total_latency = 0.0
total_frames = 0

start_time = time.perf_counter()
fps_start = start_time
fps_count = 0

print("Streaming video to server...")

while True:
    frame_start = time.perf_counter()

    ret, frame = cap.read()

    if not ret:
        break

    # Encode frame as JPEG
    success, encoded_frame = cv2.imencode(
        ".jpg", frame,
        [cv2.IMWRITE_JPEG_QUALITY, 85]
    )

    if not success:
        continue

    # Create MessagePack payload
    message = {
        "type": "frame",
        "frame_id": frame_id,
        "frame": encoded_frame.tobytes()
    }

    packed_data = msgpack.packb(message, use_bin_type=True)

    # Measure round-trip time
    send_time = time.perf_counter()

    socket.send(packed_data)

    # Wait for server acknowledgement
    response = msgpack.unpackb(
        socket.recv(),
        raw=False
    )

    receive_time = time.perf_counter()

    latency_ms = (receive_time - send_time) * 1000

    total_latency += latency_ms
    total_frames += 1
    fps_count += 1
    frame_id += 1

    # Calculate client throughput FPS
    elapsed = time.perf_counter() - fps_start

    if elapsed >= 1.0:
        client_fps = fps_count / elapsed

        print(
            f"Frame: {frame_id} | "
            f"FPS: {client_fps:.2f} | "
            f"RTT: {latency_ms:.2f} ms"
        )

        fps_count = 0
        fps_start = time.perf_counter()

    # Maintain original video FPS
    processing_time = time.perf_counter() - frame_start
    time.sleep(max(0, frame_interval - processing_time))

# Send termination message
socket.send(msgpack.packb({"type": "end"}))
socket.recv()

# Final statistics
total_time = time.perf_counter() - start_time

print("\n------ Streaming Statistics ------")
print(f"Total Frames: {total_frames}")
print(f"Total Time: {total_time:.2f} seconds")
print(f"Average FPS: {total_frames / total_time:.2f}")
print(f"Average RTT Latency: {total_latency / total_frames:.2f} ms")

cap.release()
socket.close()
context.term()

