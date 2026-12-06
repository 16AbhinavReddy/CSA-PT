"""
Frame-selection policies for live (RTSP) cameras.

Each pass of the producer loop the reader hands a policy the frames that arrived for a camera
since the last read (oldest first) and asks which one to show. Frames after the chosen one stay
queued for the next pass; frames before it are decoded only if needed as references.

Built-in:
  latest  (default) always the newest complete frame. No waiting, no frame-drop setting: frames
          that arrived while the client was busy are simply superseded.
  smooth  per-camera jitter buffer: each camera's frames are shown at an even pace on that
          camera's own timeline, delayed just enough to cover its recent network jitter
          (smooth_margin_ms, smooth_max_delay_ms, smooth_decay_ms_per_s). A healthy camera
          gets ~margin of extra delay; a jittery one gets more delay instead of bursts/jumps.
  playout align all cameras on capture time: every tile shows the newest frame captured at or
          before (now - D), where D adapts to the slowest camera (bounded by max_delay_ms).

Custom: set "sync_policy": "my_package.my_module:MyPolicy" in clientconfig.json "rtsp" options.
A policy subclasses SyncPolicy and implements select() (and optionally begin_cycle()).
"""

import importlib


class SyncPolicy:
    name = "base"

    def __init__(self, opts):
        self.opts = opts

    def begin_cycle(self, tiles, now):
        """Called once per producer pass before any tile is read. `tiles` expose `.session`."""

    def select(self, tile, aus, now):
        """Return the index in `aus` (oldest -> newest) of the frame to show, or -1 for none."""
        raise NotImplementedError

    def due(self, tile, now):
        """True when this tile has a frame that select() would show now."""
        return len(tile.session.queue) > 0

    def is_late(self, tile, frame_time, now):
        """frame_time: capture time (or arrival time without RTCP) of the frame being shown."""
        return False


class LatestPolicy(SyncPolicy):
    """Newest frame that had arrived when the pass started (same cut-off for every tile)."""
    name = "latest"

    def __init__(self, opts):
        super().__init__(opts)
        self.cut = None

    def begin_cycle(self, tiles, now):
        self.cut = now

    def select(self, tile, aus, now):
        cut = self.cut if self.cut is not None else now
        for i in range(len(aus) - 1, -1, -1):
            if aus[i].arrival <= cut:
                return i
        return -1


class PlayoutPolicy(SyncPolicy):
    """Common playout clock for all cameras (a shared jitter buffer). With background decoding
    the reader releases a frame for decoding only once it is due (capture <= now - D), so all
    tiles show the same capture instant and nothing waits in decoded form."""
    name = "playout"
    gates_decode = True

    def due_time(self, session, au):
        ref = au.capture if au.capture is not None else au.arrival
        return ref + self.delay

    def __init__(self, opts):
        super().__init__(opts)
        self.min_delay = opts.get("min_delay_ms", 50) / 1000
        self.max_delay = opts.get("max_delay_ms", 1500) / 1000
        self.margin = opts.get("margin_ms", 20) / 1000
        self.decay = opts.get("delay_decay_ms_per_s", 100) / 1000   # how fast D may shrink
        self.delay = self.min_delay
        self.target = None
        self._last = None

    def begin_cycle(self, tiles, now):
        worst = 0.0
        for t in tiles:
            s = t.session
            if s is not None and s.lat_mean is not None and s.state == "playing":
                worst = max(worst, s.lat_mean + 2 * s.lat_dev)
        want = min(self.max_delay, max(self.min_delay, worst + self.margin))
        if want >= self.delay or self._last is None:
            self.delay = want                                       # grow at once
        else:
            self.delay = max(want, self.delay - self.decay * (now - self._last))
        self._last = now
        self.target = now - self.delay

    def select(self, tile, aus, now):
        target = self.target if self.target is not None else now
        best = -1
        for i, au in enumerate(aus):
            if (au.capture if au.capture is not None else au.arrival) <= target:
                best = i
            else:
                break
        return best

    def due(self, tile, now):
        q = tile.session.queue
        try:
            au = q[0]
        except IndexError:
            return False
        ref = au.capture if au.capture is not None else au.arrival
        return ref <= now - self.delay

    def is_late(self, tile, frame_time, now):
        return self.target is not None and self.target - frame_time > 0.1


class SmoothPolicy(LatestPolicy):
    """Per-camera jitter buffer. The reader releases a frame for decoding only when it is due
    (works with background decoding), so frames reach the screen evenly spaced."""
    name = "smooth"
    gates_decode = True

    @staticmethod
    def due_time(session, au):
        base = session.jb_base
        if base is None or au.media_t is None:
            return au.arrival
        return au.media_t + base + session.jb_delay

    def select(self, tile, aus, now):
        s, best = tile.session, -1
        for i, au in enumerate(aus):
            if self.due_time(s, au) <= now:
                best = i
            else:
                break
        return best

    def due(self, tile, now):
        try:
            au = tile.session.queue[0]
        except IndexError:
            return False
        return self.due_time(tile.session, au) <= now


BUILTIN = {"latest": LatestPolicy, "smooth": SmoothPolicy, "playout": PlayoutPolicy}


def make_policy(opts):
    name = opts.get("sync_policy", "latest")
    if name in BUILTIN:
        return BUILTIN[name](opts)
    module, _, cls = name.partition(":")
    if not cls:
        raise ValueError(f"unknown sync_policy {name!r}: use {sorted(BUILTIN)} or 'module:Class'")
    policy_cls = getattr(importlib.import_module(module), cls)
    if not issubclass(policy_cls, SyncPolicy):
        raise TypeError(f"{name} must subclass sync.policies.SyncPolicy")
    return policy_cls(opts)
