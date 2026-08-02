import zmq
import json
import msgpack
import msgpack_numpy as m
import base64
import cv2
from concurrent.futures import ThreadPoolExecutor

m.patch()


def encode_batch_frames(frames, batch, mode):

    batch["mode"] = mode
    batch["frames"] = []

    for frame in frames:
        frame_info = {
            "height": int(frame.shape[0]),
            "width": int(frame.shape[1]),
            "channels": int(frame.shape[2]) if len(frame.shape) == 3 else 1,
            "dtype": str(frame.dtype),
            "data": frame.tobytes(),
        }
        batch["frames"].append(frame_info)

    return msgpack.packb(batch, use_bin_type=True)


class ZMQSuspectTransport:

    def __init__(self, addresses):

        self.context = zmq.Context(io_threads=1)
        self.sockets = {}
        self.executor = ThreadPoolExecutor(max_workers=len(addresses))

        for addr in addresses:
            sock = self.context.socket(zmq.DEALER)
            sock.setsockopt(zmq.RCVHWM, 100)
            sock.setsockopt(zmq.SNDHWM, 100)
            sock.setsockopt(zmq.LINGER, 0)
            sock.connect(addr)
            self.sockets[addr] = sock

    def _send_blocking(self, address, batch, frames, mode):

        sock = self.sockets[address]

        # -------------------------------------------------
        # INITIATE_TRACKING (SERVER FORMAT)
        # -------------------------------------------------
        if mode == "INITIATE_TRACKING":

            suspect_img = frames[0]
            feature_imgs = frames[1:] if len(frames) > 1 else []

            payload = {
                "mode": "INITIATE_TRACKING",
                "suspect_img_encoded": suspect_img,
                "suspect_feat_img_encoded": feature_imgs
            }

            data = msgpack.packb(payload, use_bin_type=True)

            sock.send(data)
            raw = sock.recv()

            resp = json.loads(raw.decode())
            return resp["main_data"]

        # -------------------------------------------------
        # TRACKING / REID / CLEAR
        # -------------------------------------------------
        else:

            data = encode_batch_frames(frames, batch, mode)

            sock.send(data)
            raw = sock.recv()

            resp = json.loads(raw.decode())
            return resp["main_data"]


    def send_async(self, address, batch, frames, mode):
        return self.executor.submit(
            self._send_blocking,
            address,
            batch,
            frames,
            mode,
        )

    def close(self):
        self.executor.shutdown(wait=False)
        for sock in self.sockets.values():
            sock.close(0)
        self.context.term()
