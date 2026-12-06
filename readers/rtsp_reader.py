"""
RTSP reader: always the latest frame of every camera, temporally consistent across tiles.

    cameras --TCP--> [rtsp-ingest thread: RTSP/RTP -> complete frames + capture time]
                         | per-camera deque (lock-free append/popleft)
                         v
             decoding: background thread(s)  (background_decoders >= 1, default)
                    or in the producer pass  (background_decoders = 0, "lazy")
                         v
    producer loop: begin_cycle()  -> event-driven wait until tiles have new frames, then fixes
                                     the pass cut-off time
                   read_frame(i)  -> newest frame that arrived before the cut-off, converted once

Latest-frame rules
  * Every tile shows the newest frame that had arrived when the pass started (the cut-off), so
    all tiles of one pass show the same moment, however long reading the tiles takes.
  * FRAME_DROP_N does not apply: frames that arrived while the client was busy are superseded
    by newer ones. H.264/H.265 frames depend on earlier ones, so a backlog is decoded from its
    newest keyframe (older frames are discarded without decoding) or in order.
  * A gap (frames lost before decoding) waits for the next keyframe instead of showing garbage.
  * on_damage = "freeze" (default): a frame with lost packets, and everything that depends on it,
    is not shown (nor decoded); the tile keeps its last clean frame until the next keyframe.
    on_damage = "show" displays damaged frames like FFmpeg/VLC do (artifacts until a keyframe).

Decode modes
  background (default, background_decoders = 1): decoding overlaps the producer's waiting for the
      backend; read_frame only converts. Decodes every frame (keyframe jumps only if it falls behind).
  lazy (background_decoders = 0): decodes during read_frame; least total CPU when the producer is
      slow (keyframe jumps skip decoding), but the decoding adds to the pass time. Required by
      the "playout" policy.

Swaps open the new connections in parallel and return immediately; connections no longer
visible are torn down at once (TEARDOWN + socket close, queue, decoder and frames released).
A connection still visible after the swap is kept, not reopened.

Locks (per tile): dec_lock serialises decoder use (decode worker / lazy reader / release);
lock guards the small "latest frames" ring and is never held while decoding or converting.
Conversion uses a per-thread reformatter, so tiles (even the same frame) can be read from
several threads at once.
"""

import threading
import time
from collections import deque

import av
import av.logging
from av.video.reformatter import VideoReformatter
import cv2
import numpy as np

from readers.rtsp_ingest import RtspIngest
from sync.policies import make_policy

av.logging.set_level(av.logging.FATAL)   # damaged frames under packet loss are expected; errors still raise
cv2.setNumThreads(1)
cv2.ocl.setUseOpenCL(False)


class Tile:
    """One visible camera: its session (network) plus decoder state."""

    def __init__(self, cam_id, url, session):
        self.cam_id = cam_id
        self.url = url
        self.session = session
        self.dec_lock = threading.Lock()
        self.lock = threading.Lock()
        self.released = False
        self.ctx = None
        self.ctx_codec = None
        self.last_index = None          # index of the last frame fed to the decoder
        self.broken = False             # damaged frame seen: hold until the next clean keyframe
        self.ring = deque(maxlen=4)     # (seq, av.VideoFrame, info) newest decoded frames
        self.seq = 0
        self.shown_seq = 0
        self.last_frame = None          # last frame returned (for read_frame_original)
        self.info = None                # info of the last returned frame
        self.notice = "connecting"      # placeholder text to show once
        self.shown_state = None
        self.last_ready = None          # wall-clock time the newest frame was decoded
        # stats
        self.shown = 0
        self.decoded = 0
        self.skipped = 0

    def newest_seq(self):
        ring = self.ring
        try:
            return ring[-1][0]
        except IndexError:
            return 0

    def live(self):
        return self.session.state == "playing" and self.session.first_frame_at is not None

    def release(self):
        with self.dec_lock:
            self.released = True
            self.ctx = None
            with self.lock:
                self.ring.clear()
                self.last_frame = None
                self.info = None


class RTSPReader:

    def __init__(self, cfg, w, h):
        self.urls = cfg["rtsp_urls"]
        self.total = len(self.urls)
        self.GRID = cfg["grid_rows"] * cfg["grid_cols"]
        self.w, self.h = w, h
        opts = cfg.get("rtsp", {})
        self.opts = opts
        self.decoder_threads = int(opts.get("decoder_threads", 1))
        self.max_wait = opts.get("max_wait_ms", 1000) / 1000
        # after the first new frame, wait up to gather_ms for the other live tiles too, so one
        # pass refreshes the whole grid (one repaint per camera frame, not one per tile frame)
        self.gather = opts.get("gather_ms", 40) / 1000
        self.freeze_on_damage = opts.get("on_damage", "freeze") == "freeze"
        self.policy = make_policy(opts)
        n_bg = int(opts.get("background_decoders", 1))
        self.gate = getattr(self.policy, "due_time", None) if getattr(self.policy, "gates_decode", False) else None
        if n_bg and self.policy.name != "latest" and self.gate is None:
            print(f"[RTSP] policy '{self.policy.name}' needs lazy decoding: background_decoders -> 0")
            n_bg = 0
        self.ingest = RtspIngest(opts)
        self.ready_cv = threading.Condition()
        self.lock = threading.RLock()
        self.tiles = []
        self.display_map = []
        self.window_start = 0
        self.cut = None
        self._tls = threading.local()       # per-thread pixel-format converter
        self._stop = False
        self.workers = [threading.Thread(target=self._decode_worker, name=f"rtsp-decode-{k}", daemon=True)
                        for k in range(n_bg)]
        for t in self.workers:
            t.start()
        print(f"[RTSP] reader ready: policy={self.policy.name}, "
              f"decode={'background x%d' % n_bg if n_bg else 'lazy'}, {self.total} cameras")
        self.swap_window(0)

    # ------------------------------------------------------------------------------------
    # Window management
    # ------------------------------------------------------------------------------------
    def _assign(self, cam_ids):
        """Build tiles for cam_ids, reusing open sessions for URLs that stay visible."""
        reusable = {}
        for t in self.tiles:
            reusable.setdefault(t.url, []).append(t)
        tiles = []
        for cam in cam_ids:
            url = self.urls[cam]
            pool = reusable.get(url)
            if pool:
                t = pool.pop(0)
                t.cam_id = cam
            else:
                t = Tile(cam, url, self.ingest.open(url))
            tiles.append(t)
        self.tiles = tiles                       # workers see the new list from here on
        self.display_map = list(cam_ids)
        for pool in reusable.values():           # no longer visible: release now
            for t in pool:
                self.ingest.close(t.session)
                t.release()

    def swap_window(self, start):
        with self.lock:
            self.window_start = start
            end = min(start + self.GRID, self.total)
            self._assign(range(start, end))
            return len(self.tiles), self.display_map.copy()

    def swap_with_external(self, visible_cam, new_cam):
        with self.lock:
            if visible_cam not in self.display_map:
                print("[SWAP] Visible cam not currently displayed.")
                return self.display_map.copy()
            if not 0 <= new_cam < self.total:
                print("[SWAP] Invalid new camera ID.")
                return self.display_map.copy()
            cams = list(self.display_map)
            cams[cams.index(visible_cam)] = new_cam
            self._assign(cams)
            print(f"[SWAP] Replaced Cam {visible_cam} -> Cam {new_cam}")
            return self.display_map.copy()

    def reset_display(self):
        return self.swap_window(self.window_start)

    # ------------------------------------------------------------------------------------
    # Per-pass synchronisation
    # ------------------------------------------------------------------------------------
    def _has_new(self, t, now):
        if t.notice is not None:
            return True
        if self.workers:
            return t.newest_seq() > t.shown_seq
        return self.policy.due(t, now)

    @staticmethod
    def _on_schedule(t, now):
        """True if this camera's next frame is due about now (its last one arrived within ~2
        frame intervals). A camera that is stalled or far behind is not waited for."""
        iv, last = t.session.frame_interval, t.last_ready
        return iv is not None and last is not None and now - last < 2.0 * iv + 0.005

    def begin_cycle(self):
        """Wait (event-driven, no spinning) until there is something new to show, then fix the
        cut-off time for this pass. Returns at once when the producer is the slow side."""
        tiles = self.tiles
        if tiles:
            cv = self.ready_cv if self.workers else self.ingest.cv
            t0 = time.monotonic()
            with cv:
                while not any(self._has_new(t, time.time()) for t in tiles):
                    rem = self.max_wait - (time.monotonic() - t0)
                    if rem <= 0:
                        break
                    # playout: frames already queued become due with time, not with a wake-up
                    queued = not self.workers and any(len(t.session.queue) for t in tiles)
                    cv.wait(min(rem, 0.005) if queued else rem)
                if self.gather > 0:
                    t1 = time.monotonic()
                    # wait only for cameras that are keeping up: one lagging camera must not
                    # slow the others down
                    while not all(self._has_new(t, now) or not t.live() or not self._on_schedule(t, now)
                                  for now in (time.time(),) for t in tiles):
                        rem = self.gather - (time.monotonic() - t1)
                        if rem <= 0:
                            break
                        # background decoding notifies on every frame; lazy/playout must poll
                        cv.wait(rem if self.workers else min(rem, 0.005))
        self.cut = time.time()
        self.policy.begin_cycle(tiles, self.cut)

    # ------------------------------------------------------------------------------------
    # Decoding
    # ------------------------------------------------------------------------------------
    def _decoder(self, t, codec):
        if t.ctx is None or t.ctx_codec != codec:
            t.ctx = av.CodecContext.create(codec, "r")
            t.ctx.thread_count = self.decoder_threads
            if self.decoder_threads > 1:
                t.ctx.thread_type = "SLICE"      # frame threading would add latency
            t.ctx_codec = codec
            t.last_index = None
        return t.ctx

    def _decode(self, t, use):
        """Decode `use` (oldest -> newest); push decoded frames to the ring. Needs dec_lock."""
        start = None
        for j in range(len(use) - 1, -1, -1):    # newest keyframe -> skip everything before it
            if use[j].key and not (self.freeze_on_damage and use[j].damaged):
                start = j
                break
        if start is None:
            if t.last_index is None or use[0].index != t.last_index + 1:
                t.skipped += len(use)            # gap and no keyframe yet: wait for one
                return False
            start = 0
        t.skipped += start
        ctx = self._decoder(t, t.session.codec)
        got = False
        for au in use[start:]:
            if self.freeze_on_damage:
                if au.damaged or (t.last_index is not None and au.index != t.last_index + 1):
                    t.broken = True              # lost packets, or a whole frame missing
                if t.broken:
                    if au.key and not au.damaged:
                        t.broken = False         # clean keyframe: the picture is whole again
                    else:
                        t.skipped += 1           # not decoded: the tile keeps its last clean frame
                        t.last_index = au.index
                        continue
            try:
                frames = ctx.decode(av.Packet(au.data))
            except av.FFmpegError:
                frames = ()
            t.decoded += 1
            t.last_index = au.index
            if frames:
                info = {"capture": au.capture, "arrival": au.arrival, "late": False}
                with t.lock:
                    t.seq += 1
                    t.ring.append((t.seq, frames[-1], info))
                    t.last_ready = time.time()
                got = True
        return got

    @staticmethod
    def _drain(q):
        aus = []
        while True:
            try:
                aus.append(q.popleft())
            except IndexError:
                return aus

    def _take_due(self, t, now):
        """Pop the frames of t that are due for display (jitter-buffer policy)."""
        q, s, due, aus = t.session.queue, t.session, self.gate, []
        while True:
            try:
                au = q[0]
            except IndexError:
                return aus
            if due(s, au) > now:
                return aus
            aus.append(q.popleft())

    def _next_due(self, now):
        nxt = None
        for t in self.tiles:
            try:
                d = self.gate(t.session, t.session.queue[0])
            except IndexError:
                continue
            nxt = d if nxt is None else min(nxt, d)
        return nxt

    def _decode_worker(self):
        icv = self.ingest.cv
        while not self._stop:
            with icv:
                if self.gate is None:
                    if not any(len(t.session.queue) for t in self.tiles):
                        icv.wait(0.5)
                else:
                    now = time.time()
                    nxt = self._next_due(now)
                    if nxt is None or nxt > now:      # wake on arrival or when the next is due
                        icv.wait(0.5 if nxt is None else min(0.5, nxt - now))
            did = False
            now = time.time()
            for t in self.tiles:
                if not len(t.session.queue) or not t.dec_lock.acquire(blocking=False):
                    continue
                try:
                    if t.released:
                        continue
                    aus = self._drain(t.session.queue) if self.gate is None else self._take_due(t, now)
                    if aus and self._decode(t, aus):
                        did = True
                finally:
                    t.dec_lock.release()
            if did:
                with self.ready_cv:
                    self.ready_cv.notify_all()

    # ------------------------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------------------------
    def read_frame(self, i):
        return self._read(i, scaled=True, allow_stale=False)

    def read_frame_original(self, i):
        # Tracking / backend need a frame even if nothing new arrived since the last pass.
        return self._read(i, scaled=False, allow_stale=True)

    def frame_info(self, i):
        tiles = self.tiles
        return tiles[i].info if i < len(tiles) else None

    def _pick(self, t):
        """Newest decoded frame that arrived before the cut-off and was not shown yet."""
        cut = self.cut if self.cut is not None else time.time()
        with t.lock:
            ring = t.ring
            if not ring:
                return None
            pick = None
            for entry in reversed(ring):
                if entry[2]["arrival"] <= cut:
                    pick = entry
                    break
            if pick is None:
                pick = ring[0]          # all decoded frames are newer than the cut: closest one
            if pick[0] <= t.shown_seq:
                return None
            t.shown_seq = pick[0]
            return pick[1], pick[2]

    def _read(self, i, scaled, allow_stale):
        tiles = self.tiles
        if i >= len(tiles):
            return None
        t = tiles[i]
        if not self.workers:                     # lazy: decode this tile's backlog now
            with t.dec_lock:
                if not t.released:
                    aus = self._drain(t.session.queue)
                    if aus:
                        k = self.policy.select(t, aus, self.cut or time.time())
                        if k < len(aus) - 1:     # newer frames stay queued for the next pass
                            t.session.queue.extendleft(reversed(aus[k + 1:]))
                        if k >= 0:
                            self._decode(t, aus[:k + 1])
        picked = self._pick(t)
        if picked is not None:
            frame, info = picked
            if not self.workers:
                ref = info["capture"] if info["capture"] is not None else info["arrival"]
                info["late"] = self.policy.is_late(t, ref, time.time())
            t.last_frame, t.info = frame, info
            t.notice = None
            t.shown += 1
            return self._convert(frame, scaled)

        s = t.session
        if scaled and (t.last_frame is None or s.state != "playing"):
            state = (s.state, s.error)
            if t.notice or (s.state != "playing" and state != t.shown_state):
                t.shown_state = state
                text = t.notice or f"{s.state}: {s.error or ''}"
                t.notice = None
                return self._placeholder(text)
        if allow_stale and t.last_frame is not None:
            return self._convert(t.last_frame, scaled)
        return None

    def _convert(self, frame, scaled):
        # frame.reformat() caches one swscale context on the frame object, so two threads
        # converting the same frame at once would share it and crash. Each thread uses its
        # own reformatter instead: no lock, and decoded frames are only ever read.
        rf = getattr(self._tls, "rf", None)
        if rf is None:
            rf = self._tls.rf = VideoReformatter()
        if scaled:
            return rf.reformat(frame, width=self.w, height=self.h, format="rgb24").to_ndarray()
        return rf.reformat(frame, format="rgb24").to_ndarray()

    def _placeholder(self, text):
        img = np.full((self.h, self.w, 3), 24, np.uint8)
        cv2.putText(img, text[:60], (10, self.h // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (200, 200, 200), 1, cv2.LINE_AA)
        return img

    # ------------------------------------------------------------------------------------
    def stats(self):
        out = []
        for t in self.tiles:
            s = t.session
            out.append({"cam": t.cam_id, "state": s.state, "error": s.error, "shown": t.shown,
                        "decoded": t.decoded, "skipped": t.skipped, "received": s.au_count,
                        "lat_mean_ms": None if s.lat_mean is None else s.lat_mean * 1000,
                        "opened_at": s.opened_at, "first_frame_at": s.first_frame_at})
        return out

    def close(self):
        print("[RTSP] closing streams...")
        self._stop = True
        with self.ingest.cv:
            self.ingest.cv.notify_all()
        for w in self.workers:
            w.join(timeout=2)
        with self.lock:
            for t in self.tiles:
                self.ingest.close(t.session)
                t.release()
            self.tiles = []
        self.ingest.stop()
