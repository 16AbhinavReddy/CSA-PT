
import cv2
import zmq
import msgpack
import numpy as np
import time

# --------------------------------
# Initialize ZeroMQ
# --------------------------------

context = zmq.Context()
socket = context.socket(zmq.REP)

socket.bind("tcp://*:5555")

print("Server listening on port 5555...")
print("Waiting for video frames...\n")

# --------------------------------
# Statistics
# --------------------------------

frame_count = 0
fps_start = time.perf_counter()
server_fps = 0.0

# --------------------------------
# Receive and process video
# --------------------------------

try:

    while True:

        # Step 1: Receive raw ZeroMQ message
        data = socket.recv()

        # --------------------------------
        # Step 2: Acknowledge immediately
        # BEFORE MessagePack/JPEG decoding
        # --------------------------------

        socket.send(b"ACK")

        # --------------------------------
        # Step 3: Decode MessagePack
        # --------------------------------

        message = msgpack.unpackb(
            data,
            raw=False
        )

        # Handle termination
        if message["type"] == "end":
            break

        frame_id = message["frame_id"]
        frame_bytes = message["frame"]

        # --------------------------------
        # Step 4: JPEG decoding
        # --------------------------------

        np_array = np.frombuffer(
            frame_bytes,
            dtype=np.uint8
        )

        frame = cv2.imdecode(
            np_array,
            cv2.IMREAD_COLOR
        )

        if frame is None:
            continue

        # --------------------------------
        # Step 5: Calculate server FPS
        # --------------------------------

        frame_count += 1

        elapsed = time.perf_counter() - fps_start

        if elapsed >= 1.0:

            server_fps = frame_count / elapsed

            frame_count = 0
            fps_start = time.perf_counter()

        # --------------------------------
        # Step 6: Display FPS and frame ID
        # --------------------------------

        cv2.putText(
            frame,
            f"Server FPS: {server_fps:.2f}",
            (20, 40),
            cv2.FONT_HERSHEY_SIMPLEX,
            1,
            (0, 255, 0),
            2
        )

        cv2.putText(
            frame,
            f"Frame ID: {frame_id}",
            (20, 80),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 255, 0),
            2
        )

        cv2.imshow(
            "Received Video - Server",
            frame
        )

        cv2.waitKey(1)

finally:

    cv2.destroyAllWindows()
    socket.close()
    context.term()

print("\nServer stopped.")

