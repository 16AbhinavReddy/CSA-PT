import asyncio
import websockets
import msgpack
import msgpack_numpy as m
import json

from typing import List, Dict, Any
from concurrent.futures import ThreadPoolExecutor, Future
import numpy as np

m.patch()


def encode_batch_frames_fast(
    frames: List[np.ndarray],
    batch: Dict[str, Any],
    mode: str
) -> bytes:

    batch["mode"] = mode

    frame_list = [None] * len(frames)

    for i, frame in enumerate(frames):
        frame_list[i] = {
            "height": frame.shape[0],
            "width": frame.shape[1],
            "channels": frame.shape[2] if frame.ndim == 3 else 1,
            "dtype": str(frame.dtype),
            "data": frame.tobytes()
        }

    batch["frames"] = frame_list
    return msgpack.packb(batch, use_bin_type=True)


class WebSocketSuspectTransport:

    def __init__(self, urls: List[str]) -> None:
        self.urls = urls

        # 🔥 loop per process
        self.loop = asyncio.new_event_loop()

        # 🔥 connections initialized lazily
        self.connections: Dict[str, websockets.WebSocketClientProtocol] = {}

        # 🔥 lock per connection
        self.locks: Dict[str, asyncio.Lock] = {}

        # 🔥 executor for ZMQ-like behavior
        self.executor = ThreadPoolExecutor(max_workers=len(urls))

    async def _connect(self, url: str):
        ws = await websockets.connect(
            url,
            max_size=None,
            ping_interval=None
        )
        self.connections[url] = ws
        self.locks[url] = asyncio.Lock()

    async def _send(
        self,
        url: str,
        batch: Dict[str, Any],
        frames: List[np.ndarray],
        mode: str
    ) -> Dict[str, Any]:

        if url not in self.connections:
            await self._connect(url)

        ws = self.connections[url]

        if mode == "INITIATE_TRACKING":
            payload = {
                "mode": mode,
                "suspect_img_encoded": frames[0],
                "suspect_feat_img_encoded": frames[1:] if len(frames) > 1 else []
            }
            data = msgpack.packb(payload, use_bin_type=True)
        else:
            data = encode_batch_frames_fast(frames, batch, mode)

        async with self.locks[url]:
            await ws.send(data)
            raw = await ws.recv()

        resp = json.loads(raw)

        # 🔥 normalize (same as ZMQ)
        if "main_data" in resp:
            resp = resp["main_data"]

        if isinstance(resp, str):
            resp = json.loads(resp)

        if "main_data" in resp:
            resp = resp["main_data"]

        if isinstance(resp, str):
            resp = json.loads(resp)

        return resp

    def _run(
        self,
        url: str,
        batch: Dict[str, Any],
        frames: List[np.ndarray],
        mode: str
    ) -> Dict[str, Any]:

        return self.loop.run_until_complete(
            self._send(url, batch, frames, mode)
        )

    def send_async(
        self,
        url: str,
        batch: Dict[str, Any],
        frames: List[np.ndarray],
        mode: str
    ) -> Future:

        return self.executor.submit(
            self._run,
            url,
            batch,
            frames,
            mode
        )

    def close(self) -> None:
        async def _close_all():
            for ws in self.connections.values():
                await ws.close()

        try:
            self.loop.run_until_complete(_close_all())
        except Exception:
            pass

        self.executor.shutdown(wait=False)
        self.loop.close()