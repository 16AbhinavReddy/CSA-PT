
import cv2
import zmq
import msgpack
import numpy as np
import time

# Initialize ZeroMQ
context = zmq.Context()
socket = context.socket(zmq.REP)
socket.bind("tcp://*:5555")

print("Server listening on port 5555...")

frame_count = 0
fps_start = time.perf_counter()
display_fps = 0.0

while True:
    # Receive MessagePack data
    data = socket.recv()

    # Decode MessagePack
    message = msgpack.unpackb(data, raw=False)

    # Handle termination
    if message["type"] == "end":
        socket.send(msgpack.packb({"status": "done"}))
        break

    frame_id = message["frame_id"]
    frame_bytes = message["frame"]

    # Decode JPEG frame
    np_array = np.frombuffer(frame_bytes, dtype=np.uint8)
    frame = cv2.imdecode(np_array, cv2.IMREAD_COLOR)

    if frame is None:
        socket.send(msgpack.packb({
            "frame_id": frame_id,
            "status": "decode_error"
        }))
        continue

    # Calculate display FPS
    frame_count += 1
    elapsed = time.perf_counter() - fps_start

    if elapsed >= 1.0:
        display_fps = frame_count / elapsed
        frame_count = 0
        fps_start = time.perf_counter()

    # Display FPS on video
    cv2.putText(
        frame,
        f"Server FPS: {display_fps:.2f}",
        (20, 40),
        cv2.FONT_HERSHEY_SIMPLEX,
        1,
        (0, 255, 0),
        2
    )

    cv2.imshow("Received Video - Server", frame)
    cv2.waitKey(1)

    # Acknowledge frame reception
    socket.send(msgpack.packb({
        "frame_id": frame_id,
        "status": "received"
    }))

cv2.destroyAllWindows()
socket.close()
context.term()

print("Server stopped.")

