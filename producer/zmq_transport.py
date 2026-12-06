import zmq
import json
import time
import threading
import msgpack
import msgpack_numpy as m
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
    """
    One DEALER socket per backend server, each owned by exactly one thread.

    * ZeroMQ sockets are not thread-safe: every socket is created, used and (at close) released
      by its server's single worker thread only. Requests to one server run one at a time
      (the server handles them one at a time anyway); different servers run in parallel.
    * Reply matching: a request is always followed by its own reply on that socket. If a reply
      does not arrive within timeout_ms, the socket is discarded and a new one is made, so a late
      reply can never be taken as the answer to a later request (it arrives on the dead socket).
      The request then returns None, which the producer already treats as "no answer".
    * close() lets queued requests (e.g. CLEAR on exit) finish, bounded by close_timeout_ms,
      before the sockets and context are closed: no socket is closed while in use.
    """

    def __init__(self, addresses, timeout_ms=10000, close_timeout_ms=2000):

        self.context = zmq.Context(io_threads=1)
        self.timeout = timeout_ms / 1000
        self.close_timeout = close_timeout_ms / 1000
        self.close_deadline = None
        self.sockets = {}
        self.executors = {
            addr: ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"zmq-{i}")
            for i, addr in enumerate(addresses)
        }

    # -- called only on the address's own worker thread --------------------------------
    def _socket(self, address):
        sock = self.sockets.get(address)
        if sock is None:
            sock = self.context.socket(zmq.DEALER)
            sock.setsockopt(zmq.RCVHWM, 100)
            sock.setsockopt(zmq.SNDHWM, 100)
            sock.setsockopt(zmq.LINGER, 0)
            sock.connect(address)
            self.sockets[address] = sock
        return sock

    def _discard(self, address):
        sock = self.sockets.pop(address, None)
        if sock is not None:
            sock.close(0)

    def _wait_reply(self, sock):
        deadline = time.monotonic() + self.timeout
        while True:
            if self.close_deadline is not None:
                deadline = min(deadline, self.close_deadline)
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            if sock.poll(min(left, 0.1) * 1000, zmq.POLLIN):
                return True

    def _send_blocking(self, address, batch, frames, mode):

        if self.close_deadline is not None and time.monotonic() > self.close_deadline:
            return None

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

        # -------------------------------------------------
        # TRACKING / REID / CLEAR
        # -------------------------------------------------
        else:
            data = encode_batch_frames(frames, batch, mode)

        sock = self._socket(address)
        try:
            sock.send(data)
            if not self._wait_reply(sock):
                if self.close_deadline is None:
                    print(f"[ZMQ] no reply from {address} within {self.timeout:g} s ({mode}); reconnecting")
                self._discard(address)
                return None
            raw = sock.recv()
        except zmq.ZMQError as e:
            print(f"[ZMQ] {address} ({mode}): {e}; reconnecting")
            self._discard(address)
            return None

        resp = json.loads(raw.decode())
        return resp["main_data"]

    def _close_socket(self, address):
        self._discard(address)

    # -- public --------------------------------------------------------------------------
    def send_async(self, address, batch, frames, mode):
        return self.executors[address].submit(
            self._send_blocking,
            address,
            batch,
            frames,
            mode,
        )

    def close(self):
        self.close_deadline = time.monotonic() + self.close_timeout
        # each socket is closed by its own thread, after that thread's queued requests
        closing = [ex.submit(self._close_socket, addr) for addr, ex in self.executors.items()]
        for ex in self.executors.values():
            ex.shutdown(wait=True)
        for f in closing:
            f.result()
        self.context.term()
