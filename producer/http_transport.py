import requests
import msgpack
import msgpack_numpy as m
from concurrent.futures import ThreadPoolExecutor
import json
m.patch()


def encode_batch_frames_fast(frames, batch, mode):
    batch["mode"] = mode
    batch["frames"] = []

    for frame in frames:
        batch["frames"].append({
            "height": frame.shape[0],
            "width": frame.shape[1],
            "channels": frame.shape[2] if len(frame.shape) == 3 else 1,
            "dtype": str(frame.dtype),
            "data": frame.tobytes()  # 🔥 zero-copy
        })

    return msgpack.packb(batch, use_bin_type=True)


class HTTPSuspectTransport:

    def __init__(self, urls):
        self.sessions = {url: requests.Session() for url in urls}
        self.executor = ThreadPoolExecutor(max_workers=len(urls))

    def _send_blocking(self, url, batch, frames, mode):

        session = self.sessions[url]

        if mode == "INITIATE_TRACKING":
            payload = {
                "mode": mode,
                "suspect_img_encoded": frames[0],
                "suspect_feat_img_encoded": frames[1:] if len(frames) > 1 else []
            }
            data = msgpack.packb(payload, use_bin_type=True)
        else:
            data = encode_batch_frames_fast(frames, batch, mode)

        resp = session.post(
            url,
            data=data,
            headers={"Content-Type": "application/msgpack"},
            timeout=5
        )

        data = resp.json()
        # print(data)

        # 🔥 unwrap properly (match ZMQ)
        if "main_data" in data:
            data = data["main_data"]
        

        if isinstance(data, str):
            import json
            data = json.loads(data)
        if "main_data" in data:
            data = data["main_data"]
        if isinstance(data, str):
            import json
            data = json.loads(data)

        return data

    def send_async(self, url, batch, frames, mode):
        return self.executor.submit(self._send_blocking, url, batch, frames, mode)

    def close(self):
        self.executor.shutdown(False)
        for s in self.sessions.values():
            s.close()