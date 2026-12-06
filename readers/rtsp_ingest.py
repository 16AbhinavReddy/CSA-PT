"""
Single-thread RTSP ingest for all cameras.

One background thread (asyncio, IOCP on Windows) holds every camera connection. For each
camera it runs RTSP over TCP (DESCRIBE / SETUP / PLAY, 3xx redirects, Basic/Digest auth,
keep-alive), depacketizes RTP into complete H.264/H.265 access units (frames), and reads RTCP
Sender Reports to get each frame's wall-clock capture time.

The consumer (RTSPReader, producer process) never touches sockets. It takes complete frames
from Session.queue (a deque: append/popleft are atomic, so no lock is needed for the queue).
Nothing here decodes; decoding happens in the consumer, only when a frame is about to be shown.

Thread-safety contract:
  * Session objects are created by the consumer, then owned by the ingest thread; the
    consumer only reads simple attributes (state, codec, latency stats) and pops the queue.
  * open()/close()/stop() may be called from any thread; they are marshalled onto the loop
    with call_soon_threadsafe.
  * New frames are announced through `RtspIngest.cv` (threading.Condition).
"""

import asyncio
import base64
import hashlib
import os
import re
import struct
import threading
import time
from collections import deque
from urllib.parse import urlparse, urlunparse, urljoin

NTP_UNIX_OFFSET = 2208988800
START_CODE = b"\x00\x00\x00\x01"
REDIRECT_CODES = (301, 302, 303, 305, 307)


class AccessUnit:
    """One complete encoded frame (Annex-B bytes)."""
    __slots__ = ("index", "data", "key", "rtp_ts", "capture", "arrival", "damaged", "media_t")

    def __init__(self, index, data, key, rtp_ts, capture, arrival, damaged):
        self.index = index        # per-session running number (gap = frames lost before us)
        self.data = data
        self.key = key            # IDR / IRAP: decoding can start here
        self.rtp_ts = rtp_ts
        self.capture = capture    # wall-clock capture time from RTCP SR (None until first SR)
        self.arrival = arrival    # wall-clock time the last packet of the frame arrived
        self.damaged = damaged
        self.media_t = None       # seconds on the camera's own (unwrapped RTP) timeline    # RTP sequence gap inside this frame


class Session:
    """One camera. Created by the consumer; driven by the ingest thread."""

    def __init__(self, url, opts):
        self.url = url                  # as configured (may contain user:pass@)
        self.current_url = url          # after redirects
        self.queue = deque()
        self.max_aus = max(30, int(opts.get("buffer_seconds", 3) * 120))
        self.state = "connecting"       # connecting | playing | retrying | closed
        self.error = None
        self.codec = None               # "h264" | "hevc"
        self.clock_rate = 90000
        self.sr = None                  # (ntp_wall_seconds, rtp_ts)
        self.au_count = 0
        self.lat_mean = None            # EWMA of (arrival - capture), seconds
        self.lat_dev = 0.0
        self.opened_at = time.time()
        self.first_frame_at = None
        self.last_arrival = None        # wall-clock arrival of the newest frame
        self.frame_interval = None      # EWMA of the nominal frame spacing (RTP timestamps), s
        self._last_rtp = None
        # jitter buffer estimate (used by the "smooth" policy): a frame is due for display at
        #   media_t + jb_base + jb_delay
        # jb_base = smallest transit (arrival - media_t) seen = the camera's "on time";
        # jb_delay = how late frames have recently been beyond that, plus a margin. It grows at
        # once when frames arrive later, and shrinks slowly (jb_decay s per s) when they don't.
        self.jb_margin = opts.get("smooth_margin_ms", 15) / 1000
        self.jb_max = opts.get("smooth_max_delay_ms", 2500) / 1000
        self.jb_decay = opts.get("smooth_decay_ms_per_s", 50) / 1000
        self.jb_base = None
        self.jb_delay = self.jb_margin
        self._jb_media = 0.0
        self._jb_last = None
        self.closed = False
        # ingest-thread private
        self._transport = None
        self._retry = 0
        self._redirects = 0
        self._pending_redirect = False
        self._timer = None

    # called on the ingest thread
    def push(self, au, cv):
        q = self.queue
        q.append(au)
        if len(q) > self.max_aus:       # consumer stalled for a long time: keep the newest
            try:
                q.popleft()
            except IndexError:
                pass
        if au.capture is not None:
            lat = au.arrival - au.capture
            if self.lat_mean is None:
                self.lat_mean = lat
            else:
                d = lat - self.lat_mean
                self.lat_mean += 0.05 * d
                self.lat_dev += 0.05 * (abs(d) - self.lat_dev)
        if self.first_frame_at is None:
            self.first_frame_at = au.arrival
        if self._last_rtp is not None and self.clock_rate:
            d = ((au.rtp_ts - self._last_rtp) & 0xFFFFFFFF) / self.clock_rate
            if 0 < d < 1:
                fi = self.frame_interval
                self.frame_interval = d if fi is None else fi + 0.1 * (d - fi)
            if d >= 2147483648 / self.clock_rate:
                d -= 4294967296 / self.clock_rate        # signed difference
            if not -2.0 < d < 2.0:                       # reconnect / new timeline: re-anchor
                d = self.frame_interval or 0.0
                self.jb_base = None
            self._jb_media += d
        self._last_rtp = au.rtp_ts
        au.media_t = self._jb_media
        transit = au.arrival - au.media_t
        if self.jb_base is None or transit < self.jb_base:
            self.jb_base = transit
        elif self._jb_last is not None:
            self.jb_base += 0.0005 * (au.arrival - self._jb_last)   # follow clock drift (500 ppm)
        want = transit - self.jb_base + self.jb_margin
        if self._jb_last is not None:
            self.jb_delay = max(self.jb_margin, self.jb_delay - self.jb_decay * (au.arrival - self._jb_last))
        self.jb_delay = min(self.jb_max, max(self.jb_delay, want))
        self._jb_last = au.arrival
        self.last_arrival = au.arrival
        with cv:
            cv.notify_all()

    def capture_time(self, rtp_ts):
        sr = self.sr
        if sr is None:
            return None
        d = (rtp_ts - sr[1]) & 0xFFFFFFFF
        if d >= 0x80000000:
            d -= 0x100000000
        return sr[0] + d / self.clock_rate


# ---------------------------------------------------------------------------------------------
# SDP / auth helpers
# ---------------------------------------------------------------------------------------------
def parse_sdp(sdp):
    """Return the first video media: {pt, codec, clock_rate, control, params:[nal bytes]}."""
    media, session_lines, cur = [], [], None
    for line in sdp.splitlines():
        line = line.strip()
        if line.startswith("m="):
            cur = {"m": line, "lines": []}
            media.append(cur)
        elif cur is not None:
            cur["lines"].append(line)
        else:
            session_lines.append(line)
    for m in media:
        parts = m["m"][2:].split()
        if parts[0] != "video":
            continue
        pt = int(parts[3])
        info = {"pt": pt, "codec": None, "clock_rate": 90000, "control": None, "params": []}
        for line in m["lines"]:
            if line.startswith("a=rtpmap:"):
                num, _, enc = line[9:].partition(" ")
                if int(num) == pt:
                    name, _, rate = enc.partition("/")
                    info["codec"] = {"H264": "h264", "H265": "hevc"}.get(name.upper())
                    info["clock_rate"] = int(rate.split("/")[0] or 90000)
            elif line.startswith("a=control:"):
                info["control"] = line[10:].strip()
            elif line.startswith("a=fmtp:"):
                num, _, fmtp = line[7:].partition(" ")
                if int(num) != pt:
                    continue
                kv = dict(p.strip().partition("=")[::2] for p in fmtp.split(";") if "=" in p)
                keys = ("sprop-parameter-sets",) if "sprop-parameter-sets" in kv else \
                    ("sprop-vps", "sprop-sps", "sprop-pps")
                for k in keys:
                    for b64 in kv.get(k, "").split(","):
                        if b64:
                            try:
                                info["params"].append(base64.b64decode(b64 + "=" * (-len(b64) % 4)))
                            except ValueError:
                                pass
        return info
    return None


def split_credentials(url):
    u = urlparse(url)
    if u.username is None:
        return url, None, None
    netloc = u.hostname + (f":{u.port}" if u.port else "")
    return urlunparse(u._replace(netloc=netloc)), u.username, u.password or ""


def auth_header(challenge, method, uri, user, password, nc):
    if challenge.lower().startswith("digest"):
        fields = dict(re.findall(r'(\w+)="?([^",]*)"?', challenge[6:]))
        realm, nonce = fields.get("realm", ""), fields.get("nonce", "")
        ha1 = hashlib.md5(f"{user}:{realm}:{password}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        qop = fields.get("qop", "")
        if "auth" in qop.split(","):
            cnonce = os.urandom(8).hex()
            resp = hashlib.md5(f"{ha1}:{nonce}:{nc:08x}:{cnonce}:auth:{ha2}".encode()).hexdigest()
            return (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", '
                    f'response="{resp}", qop=auth, nc={nc:08x}, cnonce="{cnonce}"'
                    + (f', opaque="{fields["opaque"]}"' if "opaque" in fields else ""))
        resp = hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode()).hexdigest()
        return (f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", '
                f'response="{resp}"' + (f', opaque="{fields["opaque"]}"' if "opaque" in fields else ""))
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return f"Basic {token}"


# ---------------------------------------------------------------------------------------------
# Protocol: one TCP connection for one session
# ---------------------------------------------------------------------------------------------
class RtspProtocol(asyncio.Protocol):

    def __init__(self, ingest, session):
        self.ing = ingest
        self.s = session
        self.url, self.user, self.password = split_credentials(session.current_url)
        self.tr = None
        self.buf = bytearray()
        self.cseq = 0
        self.pending = {}             # cseq -> (method, url, extra_headers)
        self.auth_challenge = None
        self.auth_nc = 0
        self.session_id = None
        self.session_timeout = 60
        self.base = self.url
        self.setup_url = None
        self.pt = None
        self.codec = None
        self.params = []
        self.ch_rtp, self.ch_rtcp = 0, 1
        self.playing = False
        self.last_data = time.monotonic()
        self.keepalive = None
        # depacketizer state
        self.nals = []
        self.frag = None
        self.cur_ts = None
        self.last_seq = None
        self.damaged = False
        # +1 leaves a gap in the frame numbers on every (re)connect, so the consumer resets its
        # decoder chain and waits for a keyframe instead of decoding across two connections
        self.au_index = session.au_count + 1

    # ---- transport events -------------------------------------------------------------
    def connection_made(self, transport):
        self.tr = transport
        self.s._transport = transport
        self.request("DESCRIBE", self.url, ["Accept: application/sdp"])

    def connection_lost(self, exc):
        if self.keepalive:
            self.keepalive.cancel()
        if self.s._transport is self.tr:
            self.s._transport = None
        self.ing._on_lost(self.s, exc)

    def data_received(self, data):
        self.last_data = time.monotonic()
        buf = self.buf
        buf += data
        n, i = len(buf), 0
        while i < n:
            if buf[i] == 0x24:                                 # '$' interleaved binary frame
                if i + 4 > n:
                    break
                ch = buf[i + 1]
                ln = (buf[i + 2] << 8) | buf[i + 3]
                if i + 4 + ln > n:
                    break
                pkt = bytes(buf[i + 4:i + 4 + ln])
                i += 4 + ln
                if ch == self.ch_rtp:
                    self.on_rtp(pkt)
                elif ch == self.ch_rtcp:
                    self.on_rtcp(pkt)
            else:                                              # RTSP message (response/request)
                end = buf.find(b"\r\n\r\n", i)
                if end < 0:
                    if n - i > 65536:                          # garbage: resync on next '$'
                        j = buf.find(b"$", i + 1)
                        i = j if j >= 0 else n
                        continue
                    break
                head = bytes(buf[i:end]).decode("latin-1")
                m = re.search(r"^content-length:\s*(\d+)", head, re.I | re.M)
                clen = int(m.group(1)) if m else 0
                if end + 4 + clen > n:
                    break
                body = bytes(buf[end + 4:end + 4 + clen]).decode("utf-8", "replace")
                i = end + 4 + clen
                if head.startswith("RTSP/"):
                    self.on_response(head, body)
                # server-to-client requests (rare) are ignored
        if i:
            del buf[:i]

    # ---- requests -----------------------------------------------------------------------
    def request(self, method, url, headers=()):
        self.cseq += 1
        lines = [f"{method} {url} RTSP/1.0", f"CSeq: {self.cseq}", "User-Agent: csa-pt-ingest"]
        if self.session_id:
            lines.append(f"Session: {self.session_id}")
        if self.auth_challenge and self.user is not None:
            self.auth_nc += 1
            lines.append("Authorization: " + auth_header(self.auth_challenge, method, url,
                                                         self.user, self.password, self.auth_nc))
        lines.extend(headers)
        self.pending[self.cseq] = (method, url, list(headers))
        self.tr.write(("\r\n".join(lines) + "\r\n\r\n").encode())

    def on_response(self, head, body):
        lines = head.split("\r\n")
        try:
            code = int(lines[0].split()[1])
        except (IndexError, ValueError):
            return
        hdr = {}
        for line in lines[1:]:
            k, _, v = line.partition(":")
            hdr[k.strip().lower()] = v.strip()
        try:
            cseq = int(hdr.get("cseq", "-1"))
        except ValueError:
            cseq = -1
        method, url, headers = self.pending.pop(cseq, (None, None, None))
        if method is None:
            return

        if code == 401 and self.user is not None and not self.auth_challenge:
            ch = [v for k, v in hdr.items() if k == "www-authenticate"]
            m = re.findall(r"^www-authenticate:\s*(.+)$", head, re.I | re.M)
            prefs = sorted(m or ch, key=lambda c: not c.lower().startswith("digest"))
            if prefs:
                self.auth_challenge = prefs[0]
                self.request(method, url, headers)
                return
        if code in REDIRECT_CODES and "location" in hdr:
            self.ing._redirect(self.s, hdr["location"])
            self.tr.close()
            return
        if code != 200:
            if method in ("OPTIONS", "GET_PARAMETER") and self.playing:
                return                                          # keep-alive not supported: fine
            self.fail(f"{method} -> {code} {' '.join(lines[0].split()[2:])}")
            return

        if method == "DESCRIBE":
            info = parse_sdp(body)
            if not info or not info["codec"]:
                self.fail("no H.264/H.265 video track in SDP")
                return
            self.pt, self.codec, self.params = info["pt"], info["codec"], info["params"]
            self.s.codec, self.s.clock_rate = info["codec"], info["clock_rate"]
            self.base = hdr.get("content-base") or hdr.get("content-location") or self.url
            ctrl = info["control"]
            if not ctrl or ctrl == "*":
                self.setup_url = self.base
            elif ctrl.startswith("rtsp://") or ctrl.startswith("rtsps://"):
                self.setup_url = ctrl
            else:
                self.setup_url = urljoin(self.base if self.base.endswith("/") else self.base + "/", ctrl)
            self.request("SETUP", self.setup_url,
                         [f"Transport: RTP/AVP/TCP;unicast;interleaved={self.ch_rtp}-{self.ch_rtcp}"])
        elif method == "SETUP":
            sess = hdr.get("session", "")
            self.session_id = sess.split(";")[0].strip()
            m = re.search(r"timeout=(\d+)", sess)
            if m:
                self.session_timeout = max(5, int(m.group(1)))
            m = re.search(r"interleaved=(\d+)-(\d+)", hdr.get("transport", ""))
            if m:
                self.ch_rtp, self.ch_rtcp = int(m.group(1)), int(m.group(2))
            self.request("PLAY", self.base, ["Range: npt=0.000-"])
        elif method == "PLAY":
            self.playing = True
            self.s.state = "playing"
            self.s.error = None
            self.s._retry = 0
            self.s._redirects = 0
            self._schedule_keepalive()

    def _schedule_keepalive(self):
        self.keepalive = self.ing.loop.call_later(self.session_timeout / 2, self._keepalive)

    def _keepalive(self):
        if self.tr and not self.tr.is_closing():
            self.request("OPTIONS", self.url)
            self._schedule_keepalive()

    def fail(self, msg):
        self.s.error = msg
        if self.tr:
            self.tr.close()

    def teardown(self):
        if self.tr and not self.tr.is_closing():
            if self.session_id:
                try:
                    self.request("TEARDOWN", self.base)
                except Exception:      # noqa: BLE001
                    pass
            self.tr.close()

    # ---- RTP / RTCP -------------------------------------------------------------------
    def on_rtcp(self, data):
        i, n = 0, len(data)
        while i + 4 <= n:
            pt = data[i + 1]
            ln = (((data[i + 2] << 8) | data[i + 3]) + 1) * 4
            if pt == 200 and i + 20 <= n:
                msw, lsw, rts = struct.unpack_from(">III", data, i + 8)
                self.s.sr = (msw - NTP_UNIX_OFFSET + lsw / 4294967296.0, rts)
            i += ln

    def on_rtp(self, p):
        n = len(p)
        if n < 13 or (p[0] >> 6) != 2 or (p[1] & 0x7F) != self.pt:
            return
        off = 12 + 4 * (p[0] & 0x0F)
        if p[0] & 0x10:                                        # header extension
            if n < off + 4:
                return
            off += 4 + 4 * ((p[off + 2] << 8) | p[off + 3])
        end = n - p[-1] if p[0] & 0x20 else n                  # padding
        if off >= end:
            return
        seq = (p[2] << 8) | p[3]
        ts = (p[4] << 24) | (p[5] << 16) | (p[6] << 8) | p[7]
        gap = self.last_seq is not None and seq != ((self.last_seq + 1) & 0xFFFF)
        self.last_seq = seq
        if self.cur_ts is not None and ts != self.cur_ts:
            if gap:
                self.damaged = True          # the previous frame may have lost its tail
            self.flush()
        if gap:
            self.damaged = True              # ... and this one its head
            self.frag = None
        self.cur_ts = ts
        if self.codec == "h264":
            self.depack_h264(p, off, end)
        else:
            self.depack_h265(p, off, end)
        if p[1] & 0x80:                                        # marker: last packet of frame
            self.flush()

    def depack_h264(self, p, off, end):
        t = p[off] & 0x1F
        if 1 <= t <= 23:
            self.nals.append(p[off:end])
        elif t == 24:                                          # STAP-A
            i = off + 1
            while i + 2 <= end:
                sz = (p[i] << 8) | p[i + 1]
                i += 2
                if sz and i + sz <= end:
                    self.nals.append(p[i:i + sz])
                i += sz
        elif t == 28 and end - off > 2:                        # FU-A
            fh = p[off + 1]
            if fh & 0x80:
                self.frag = [bytes(((p[off] & 0xE0) | (fh & 0x1F),)), p[off + 2:end]]
            elif self.frag is not None:
                self.frag.append(p[off + 2:end])
            if fh & 0x40 and self.frag is not None:
                self.nals.append(b"".join(self.frag))
                self.frag = None

    def depack_h265(self, p, off, end):
        if end - off < 3:
            return
        t = (p[off] >> 1) & 0x3F
        if t < 48:
            self.nals.append(p[off:end])
        elif t == 48:                                          # aggregation packet
            i = off + 2
            while i + 2 <= end:
                sz = (p[i] << 8) | p[i + 1]
                i += 2
                if sz and i + sz <= end:
                    self.nals.append(p[i:i + sz])
                i += sz
        elif t == 49 and end - off > 3:                        # fragmentation unit
            fh = p[off + 2]
            if fh & 0x80:
                hdr = bytes(((p[off] & 0x81) | ((fh & 0x3F) << 1), p[off + 1]))
                self.frag = [hdr, p[off + 3:end]]
            elif self.frag is not None:
                self.frag.append(p[off + 3:end])
            if fh & 0x40 and self.frag is not None:
                self.nals.append(b"".join(self.frag))
                self.frag = None

    def flush(self):
        nals = self.nals
        if not nals:
            if self.damaged:
                # every packet of this frame was unusable (a single-slice frame that lost a
                # fragment): leave a gap in the frame numbers so the consumer knows a frame is
                # missing instead of decoding the next ones against it
                self.au_index += 1
                self.s.au_count = self.au_index
            self.damaged = False
            return
        self.nals = []
        if self.codec == "h264":
            types = {n[0] & 0x1F for n in nals}
            key = 5 in types
            has_params = 7 in types
        else:
            types = {(n[0] >> 1) & 0x3F for n in nals}
            key = any(16 <= t <= 21 for t in types)
            has_params = 33 in types
        if key and not has_params and self.params:
            nals = self.params + nals
        data = START_CODE + START_CODE.join(nals)
        s = self.s
        self.au_index += 1
        s.au_count = self.au_index
        au = AccessUnit(self.au_index, data, key, self.cur_ts, s.capture_time(self.cur_ts),
                        time.time(), self.damaged)
        self.damaged = False
        s.push(au, self.ing.cv)


# ---------------------------------------------------------------------------------------------
# Ingest thread
# ---------------------------------------------------------------------------------------------
class RtspIngest:

    def __init__(self, opts=None):
        self.opts = opts or {}
        self.connect_timeout = float(self.opts.get("connect_timeout_s", 5))
        self.stall_timeout = float(self.opts.get("stall_timeout_s", 5))
        self.retry_max = float(self.opts.get("reconnect_max_s", 5))
        self.cv = threading.Condition()
        self.sessions = set()          # ingest-thread only
        self.loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self.thread = threading.Thread(target=self._run, name="rtsp-ingest", daemon=True)
        self.thread.start()
        self._ready.wait()

    # ---- public (any thread) ------------------------------------------------------------
    def open(self, url):
        s = Session(url, self.opts)
        self.loop.call_soon_threadsafe(self._start, s)
        return s

    def close(self, session):
        session.closed = True
        session.state = "closed"
        self.loop.call_soon_threadsafe(self._close, session)

    def stop(self):
        if not self.thread.is_alive():
            return
        fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop)
        try:
            fut.result(timeout=3)
        except Exception:      # noqa: BLE001
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=3)

    # ---- ingest thread ------------------------------------------------------------------
    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.call_soon(self._ready.set)
        self.loop.call_later(1.0, self._watchdog)
        self.loop.run_forever()
        self.loop.close()

    def _start(self, s):
        if s.closed:
            return
        self.sessions.add(s)
        self.loop.create_task(self._connect(s))

    async def _connect(self, s):
        if s.closed:
            return
        url, _, _ = split_credentials(s.current_url)
        u = urlparse(url)
        try:
            await asyncio.wait_for(
                self.loop.create_connection(lambda: RtspProtocol(self, s), u.hostname, u.port or 554),
                self.connect_timeout)
        except Exception as e:      # noqa: BLE001
            s.error = f"connect: {e or type(e).__name__}"
            self._retry_later(s)
            return
        if s.closed and s._transport:      # closed while connecting
            s._transport.close()

    def _redirect(self, s, location):
        s._redirects += 1
        _, user, pw = split_credentials(s.current_url)
        if user is not None and urlparse(location).username is None:
            u = urlparse(location)
            location = urlunparse(u._replace(netloc=f"{user}:{pw}@{u.netloc}"))
        s.current_url = location
        s._pending_redirect = s._redirects <= 5

    def _on_lost(self, s, exc):
        if s.closed:
            self.sessions.discard(s)
            return
        if getattr(s, "_pending_redirect", False):
            s._pending_redirect = False
            self.loop.create_task(self._connect(s))
            return
        if s.error is None:
            s.error = f"connection lost{': ' + str(exc) if exc else ''}"
        self._retry_later(s)

    def _retry_later(self, s):
        if s.closed:
            self.sessions.discard(s)
            return
        s.state = "retrying"
        s.current_url = s.url
        delay = min(self.retry_max, 0.5 * (2 ** s._retry))
        s._retry += 1
        s._timer = self.loop.call_later(delay, lambda: self.loop.create_task(self._connect(s)))

    def _close(self, s):
        if s._timer:
            s._timer.cancel()
            s._timer = None
        tr = s._transport
        if tr is not None:
            proto = tr.get_protocol()
            if isinstance(proto, RtspProtocol):
                proto.teardown()
            else:
                tr.close()
        else:
            self.sessions.discard(s)
        s.queue.clear()

    def _watchdog(self):
        now = time.monotonic()
        for s in list(self.sessions):
            tr = s._transport
            if tr is None or s.closed:
                continue
            proto = tr.get_protocol()
            if isinstance(proto, RtspProtocol) and now - proto.last_data > self.stall_timeout:
                s.error = f"no data for {self.stall_timeout:g}s"
                tr.abort()
        self.loop.call_later(1.0, self._watchdog)

    async def _shutdown(self):
        for s in list(self.sessions):
            s.closed = True
            s.state = "closed"
            self._close(s)
        await asyncio.sleep(0.05)
        for s in list(self.sessions):
            if s._transport is not None:
                s._transport.abort()
