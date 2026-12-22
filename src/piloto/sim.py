"""A simulated Jumping Sumo that speaks the same wire protocol, on this computer's loopback.

For `piloto serve --simulate` and the tests. It keeps where the drone would be, roughly, and a
log of what it was told. It was written from Parrot's definitions, as link.py was, so it shows
that piloto keeps to them, not that a real drone does.
"""
import json
import math
import socket
import struct
import threading
import time
from pathlib import Path

from piloto import link as wire

PICTURE = Path(__file__).with_name("sim.jpg")
FRAGMENT = 1000


class Simulator:
    def __init__(self, refuse=False, drop_acks=0):
        self.refuse, self.drop_acks = refuse, drop_acks
        self.log = []          # (time, name, values) of each command
        self.x = self.y = 0.0  # metres
        self.heading = 0.0     # radians, clockwise from the start
        self.pcmd = (0, 0, 0)
        self.battery = 87
        self.streaming = False
        self.muted = False     # says nothing at all, as a drone that was switched off
        self.video_acks = []
        self.pongs = 0
        self._peer, self._seq, self._last = None, {}, None
        self._closed = threading.Event()
        self._tcp = socket.create_server(("127.0.0.1", 0))
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._udp.bind(("127.0.0.1", 0))
        self._udp.settimeout(0.1)
        self.host, self.port = self._tcp.getsockname()
        for work in (self._accept, self._listen, self._tick):
            threading.Thread(target=work, daemon=True).start()

    def close(self):
        self._closed.set()
        self._tcp.close()
        self._udp.close()

    def told(self, name):
        return [values for _, n, values in list(self.log) if n == name]

    def _accept(self):
        while not self._closed.is_set():
            try:
                s, at = self._tcp.accept()
            except OSError:
                return
            with s:
                said = b""
                while b"\0" not in said:
                    more = s.recv(4096)
                    if not more:
                        break
                    said += more
                hello = json.loads(said.rstrip(b"\0"))
                if self.refuse:
                    s.sendall(b'{"status": -3, "c2d_port": 0}\0')
                    continue
                self._peer, self._last = (at[0], hello["d2c_port"]), None
                s.sendall(json.dumps({"status": 0, "c2d_port": self._udp.getsockname()[1],
                                      "arstream_fragment_size": FRAGMENT,
                                      "arstream_fragment_maximum_number": 128,
                                      "arstream_max_ack_interval": 0}).encode() + b"\0")

    def _put(self, kind, ident, payload):
        if self._peer is None or self.muted:
            return
        seq = self._seq[ident] = (self._seq.get(ident, -1) + 1) & 0xFF
        try:
            self._udp.sendto(struct.pack("<BBBI", kind, ident, seq, 7 + len(payload)) + payload, self._peer)
        except OSError:
            pass

    def event(self, project, cls, cmd, fmt="", *values):
        self._put(wire.DATA_WITH_ACK, wire.EVENT, struct.pack("<BBH" + fmt, project, cls, cmd, *values))

    def _listen(self):
        while not self._closed.is_set():
            try:
                datagram, _ = self._udp.recvfrom(65535)
            except (TimeoutError, ConnectionError):
                continue
            except OSError:
                return
            if self.muted:
                continue
            for kind, ident, seq, payload in wire.frames(datagram):
                if ident == wire.PONG:
                    self.pongs += 1
                elif ident == wire.C2D_VIDEO_ACK:
                    self.video_acks.append(payload)
                elif ident in (wire.C2D, wire.C2D_ACK) and kind != wire.ACK:
                    if kind == wire.DATA_WITH_ACK:
                        if self.drop_acks > 0:
                            self.drop_acks -= 1
                        else:
                            self._put(wire.ACK, ident + wire.ACK_OF, bytes([seq]))
                        if self._last == seq:
                            continue
                        self._last = seq
                    self._do(payload)

    def _do(self, p):
        which, body = struct.unpack_from("<BBH", p), p[4:]

        def one(fmt="<I"):
            return struct.unpack(fmt, body)[0]

        def note(name, *values):
            self.log.append((time.monotonic(), name, values))

        if which == (3, 0, 0):
            self.pcmd = struct.unpack("<Bbb", body)
            note("pcmd", *self.pcmd)
        elif which == (3, 0, 1):
            note("posture", one())
            self.event(3, 1, 0, "I", one())
        elif which == (3, 0, 2):
            note("turn", one("<f"))
            self.heading += one("<f")
        elif which == (3, 2, 0):
            note("jumpstop")
        elif which == (3, 2, 3):
            note("jump", one())
            self.event(3, 3, 0, "I", 3)
            self.x += math.cos(self.heading) * (0.8 if one() == 0 else 0)
            self.y += math.sin(self.heading) * (0.8 if one() == 0 else 0)
            self.event(3, 3, 0, "I", 1)
        elif which == (3, 2, 4):
            note("animation", one())
        elif which == (3, 18, 0):
            note("video", one("<B"))
            self.streaming = bool(one("<B"))
            self.event(3, 19, 0, "I", 0 if self.streaming else 1)
        elif which == (0, 2, 0):
            note("allsettings")
            self.event(0, 3, 2, f"{len(b'JumpingSumo-sim') + 1}s", b"JumpingSumo-sim")
            self.event(0, 3, 3, "8s", b"sim\0sim\0")
        elif which == (0, 4, 0):
            note("allstates")
            self.event(3, 1, 0, "I", 0)
            self.event(3, 1, 1, "I", 0)
            self.event(3, 3, 0, "I", 1)
            self.event(3, 3, 2, "I", 0)
            self.event(0, 5, 1, "B", self.battery)
        else:
            note("unknown", which)

    def _tick(self):
        beat = frame = 0
        picture = PICTURE.read_bytes()
        while not self._closed.wait(0.05):
            beat += 1
            _, speed, turn = self.pcmd
            self.heading += turn / 100 * 3.0 * 0.05
            self.x += math.cos(self.heading) * speed / 100 * 2.0 * 0.05
            self.y += math.sin(self.heading) * speed / 100 * 2.0 * 0.05
            if beat % 10 == 0:
                self._put(wire.DATA, wire.PING, struct.pack("<II", int(time.monotonic()), 0))
                self._put(wire.DATA, wire.NAVDATA, struct.pack("<BBHbh", 3, 1, 2, speed, speed * 2))
            if self.streaming and beat % 2 == 0:
                frame += 1
                parts = [picture[i:i + FRAGMENT] for i in range(0, len(picture), FRAGMENT)]
                for i, part in enumerate(parts):
                    self._put(wire.LOW_LATENCY, wire.VIDEO,
                              struct.pack("<HBBB", frame & 0xFFFF, 0, i, len(parts)) + part)
