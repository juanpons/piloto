"""The wire to a Parrot Jumping Sumo: ARSDK 3 over Wi-Fi.

A TCP exchange of JSON on port 44444 agrees the UDP ports. From then on each datagram holds one
or more frames, little-endian: type u8, buffer id u8, sequence u8, size u32 (these 7 bytes
included), payload. The ids and the commands are Parrot's own, from libARDiscovery
(ARDISCOVERY_DEVICE_Wifi.c), libARStream and arsdk-xml's legacy-branch (common.xml, jpsumo.xml).

This module moves nothing by itself: while linked it sends the speed and turn it was last given,
and each of those has an end, after which it sends zeros. So a caller that dies, hangs or
loses its client cannot leave the drone driving.
"""
import json
import socket
import struct
import threading
import time

HOST, DISCOVERY_PORT, D2C_PORT = "192.168.2.1", 44444, 54321

ACK, DATA, LOW_LATENCY, DATA_WITH_ACK = 1, 2, 3, 4
HEADER = struct.Struct("<BBBI")
PING, PONG = 0, 1
C2D, C2D_ACK, C2D_VIDEO_ACK = 10, 11, 13
VIDEO, EVENT, NAVDATA = 125, 126, 127
ACK_OF = 128  # what an acknowledgement's id adds to the id of the buffer it answers

COMMON, SUMO = 0, 3
PILOT_EVERY = 0.025
ACK_TIMEOUT, TRIES = 0.5, 4
LOST_AFTER = 3.0  # a linked drone pings about twice a second

POSTURES = ("standing", "jumper", "kicker")
JUMPS = ("long", "high")
ANIMATIONS = ("stop", "spin", "tap", "slowshake", "metronome", "ondulation", "spinjump",
              "spintoposture", "spiral", "slalom")

# (project, class, command): (what it tells, its struct format or "z" for strings, its enum)
EVENTS = {
    (SUMO, 1, 0): (("posture",), "I", (*POSTURES, "stuck", "unknown")),
    (SUMO, 1, 1): (("alert",), "I", ("none", "critical_battery", "low_battery")),
    (SUMO, 1, 2): (("speed", "speedCmPerS"), "bh", None),
    (SUMO, 3, 0): (("jumpLoad",), "I", ("unknown", "unloaded", "loaded", "busy",
                                        "low_battery_unloaded", "low_battery_loaded")),
    (SUMO, 3, 2): (("jumpMotor",), "I", ("none", "blocked", "over_heated")),
    (SUMO, 11, 4): (("linkQuality",), "B", None),
    (SUMO, 19, 0): (("video",), "I", ("enabled", "disabled", "error")),
    (COMMON, 3, 2): (("name",), "z", None),
    (COMMON, 3, 3): (("software", "hardware"), "z", None),
    (COMMON, 5, 1): (("batteryPercent",), "B", None),
    (COMMON, 5, 7): (("wifiRssi",), "h", None),
}


class LinkError(Exception):
    """The drone could not be reached, or stopped answering."""


def command(project, cls, cmd, fmt="", *values):
    return struct.pack("<BBH" + fmt, project, cls, cmd, *values)


def decode(payload):
    """What an event tells, as {name: value}; {} for one this module does not read."""
    if len(payload) < 4:
        return {}
    known = EVENTS.get(struct.unpack_from("<BBH", payload))
    if known is None:
        return {}
    names, fmt, enum = known
    body = payload[4:]
    if fmt == "z":
        return dict(zip(names, (s.decode("utf-8", "replace") for s in body.split(b"\0"))))
    if len(body) < struct.calcsize("<" + fmt):
        return {}
    values = struct.unpack_from("<" + fmt, body)
    if enum:
        values = [enum[v] if v < len(enum) else f"unknown ({v})" for v in values]
    told = dict(zip(names, values))
    if told.get("speedCmPerS") == -32768:  # Parrot's "not available"
        told["speedCmPerS"] = None
    return told


def frames(datagram):
    """Each (type, id, seq, payload) of a datagram, up to the first that is not whole."""
    at = 0
    while at + HEADER.size <= len(datagram):
        kind, ident, seq, size = HEADER.unpack_from(datagram, at)
        if size < HEADER.size or at + size > len(datagram):
            return
        yield kind, ident, seq, datagram[at + HEADER.size:at + size]
        at += size


class Video:
    """Puts together the JPEG frames of ARStream 1 and answers which fragments came."""

    def __init__(self):
        self.number, self.parts = None, {}
        self.changed = threading.Condition()
        self.count, self.jpeg = 0, None

    def add(self, payload):
        """Takes one fragment; returns the acknowledgement to send, or None."""
        if len(payload) < 5:
            return None
        number, _flags, part, total = struct.unpack_from("<HBBB", payload)
        if number != self.number:
            self.number, self.parts = number, {}
        fresh = part not in self.parts
        self.parts[part] = payload[5:]
        if fresh and len(self.parts) == total:
            jpeg = b"".join(self.parts[i] for i in sorted(self.parts))
            if jpeg[:2] == b"\xff\xd8":
                with self.changed:
                    self.count, self.jpeg = self.count + 1, jpeg
                    self.changed.notify_all()
        # A fragment beyond the frame's own count is marked as had, as Parrot's reader does.
        bits = sum(1 << i for i in range(128) if i in self.parts or i >= total)
        return struct.pack("<HQQ", number, bits >> 64, bits & (1 << 64) - 1)

    def after(self, count, timeout):
        """(how many frames have come, the newest) once `count` have, or None after `timeout`."""
        with self.changed:
            if self.changed.wait_for(lambda: self.count >= count, timeout):
                return self.count, self.jpeg
            return None


class Link:
    """One connection to one drone. Made linked, or raises LinkError."""

    def __init__(self, host=HOST, port=DISCOVERY_PORT, d2c_port=D2C_PORT, timeout=4.0):
        self.host = host
        self.state = {}
        self.changed = threading.Condition()
        self.video = Video()
        self.closed = threading.Event()
        self._seq, self._seq_lock = {}, threading.Lock()
        self._acks, self._acked = set(), threading.Condition()
        self._reliable = threading.Lock()
        self._heard_seq = {}
        self._pilot, self._pilot_lock = (0, 0, 0.0), threading.Lock()
        self._heard = None

        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # Commands leave from the port the drone answers to, so that a firewall that lets
            # answers in takes the drone's datagrams for answers.
            self._udp.bind(("", d2c_port))
            self._udp.settimeout(0.2)
            self.peer = (host, self._discover(port, timeout))
        except OSError as e:
            self._udp.close()
            raise LinkError(self._why(e)) from e
        except LinkError:
            self._udp.close()
            raise
        for work in (self._receive, self._drive):
            threading.Thread(target=work, daemon=True, name=f"piloto{work.__name__}").start()
        try:
            self.send(command(COMMON, 2, 0))  # AllSettings
            self.send(command(COMMON, 4, 0))  # AllStates
            with self.changed:
                self.changed.wait_for(lambda: "batteryPercent" in self.state, 2.0)
        except LinkError as e:
            self.close()
            if self._heard is None:
                raise LinkError(
                    f"{host} accepted the connection but none of its UDP datagrams arrived: a firewall on "
                    f"this computer is probably blocking UDP port {d2c_port}") from e
            raise

    def _why(self, e):
        here = "?"
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((self.host, 9))
                here = s.getsockname()[0]
        except OSError:
            pass
        if here.rsplit(".", 1)[0] != self.host.rsplit(".", 1)[0]:
            return (f"no drone at {self.host}: this computer is not on the drone's Wi-Fi. Switch the drone on "
                    "and join its network, named JumpingSumo-...")
        return f"no drone answered at {self.host}: {e}"

    def _discover(self, port, timeout):
        hello = {"controller_type": "computer", "controller_name": "piloto",
                 "d2c_port": self._udp.getsockname()[1]}
        with socket.create_connection((self.host, port), timeout) as s:
            s.settimeout(timeout)
            s.sendall(json.dumps(hello).encode() + b"\0")
            said = b""
            while b"}" not in said:
                more = s.recv(4096)
                if not more:
                    break
                said += more
        try:
            answer = json.loads(said.split(b"\0")[0])
            if answer.get("status", 0) != 0:
                raise LinkError(f"the drone refused the connection (status {answer['status']}): another "
                                "controller, such as a phone's app, is probably connected to it")
            return int(answer["c2d_port"])
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise LinkError(f"{self.host} did not answer as a Jumping Sumo does: {said[:80]!r}") from e

    @property
    def alive(self):
        return not self.closed.is_set() and self._heard is not None \
            and time.monotonic() - self._heard < LOST_AFTER

    # --- sending

    def _frame(self, kind, ident, payload):
        with self._seq_lock:
            seq = self._seq[ident] = (self._seq.get(ident, -1) + 1) & 0xFF
        return seq, HEADER.pack(kind, ident, seq, HEADER.size + len(payload)) + payload

    def _put(self, data):
        try:
            self._udp.sendto(data, self.peer)
        except OSError:
            pass  # A network that went away shows as a drone no longer heard.

    def send(self, payload):
        """Sends a command until the drone acknowledges it."""
        with self._reliable:
            seq, data = self._frame(DATA_WITH_ACK, C2D_ACK, payload)
            with self._acked:
                self._acks.discard(seq)
                for _ in range(TRIES):
                    self._put(data)
                    if self._acked.wait_for(lambda: seq in self._acks or self.closed.is_set(), ACK_TIMEOUT):
                        break
                if seq not in self._acks:
                    raise LinkError("the drone did not acknowledge the command: the link is lost or weak")

    def pilot(self, speed, turn, seconds):
        """Drives at this speed and turn, -100 to 100, for so long and no longer."""
        with self._pilot_lock:
            self._pilot = (speed, turn, time.monotonic() + seconds)

    def halt(self):
        """Zero speed and turn, sent at once and not only at the next beat."""
        with self._pilot_lock:
            self._pilot = (0, 0, 0.0)
        self._beat()

    def _beat(self):
        with self._pilot_lock:
            speed, turn, end = self._pilot
        if time.monotonic() >= end:
            speed = turn = 0
        flag = 1 if speed or turn else 0
        self._put(self._frame(DATA, C2D, command(SUMO, 0, 0, "Bbb", flag, speed, turn))[1])

    def _drive(self):
        while not self.closed.wait(PILOT_EVERY):
            self._beat()

    # --- receiving

    def _receive(self):
        while not self.closed.is_set():
            try:
                datagram, sender = self._udp.recvfrom(65535)
            except TimeoutError:
                continue
            except ConnectionError:
                continue  # Windows tells an earlier datagram's refusal here.
            except OSError:
                return
            if sender[0] == self.host:
                self._heard = time.monotonic()
                for frame in frames(datagram):
                    self._take(*frame)

    def _take(self, kind, ident, seq, payload):
        if kind == ACK:
            if ident == C2D_ACK + ACK_OF and payload:
                with self._acked:
                    self._acks.add(payload[0])
                    self._acked.notify_all()
            return
        if ident == PING:
            self._put(self._frame(DATA, PONG, payload)[1])
            return
        if ident == VIDEO:
            answer = self.video.add(payload)
            if answer:
                self._put(self._frame(DATA, C2D_VIDEO_ACK, answer)[1])
            return
        if kind == DATA_WITH_ACK:
            self._put(self._frame(ACK, ident + ACK_OF, bytes([seq]))[1])
            if self._heard_seq.get(ident) == seq:
                return  # Sent again because our acknowledgement was lost.
            self._heard_seq[ident] = seq
        if ident in (EVENT, NAVDATA):
            told = decode(payload)
            if told:
                with self.changed:
                    self.state.update(told)
                    self.changed.notify_all()

    def close(self):
        if not self.closed.is_set():
            for _ in range(3):  # Unacknowledged datagrams: more than one, in case one is lost.
                self.halt()
            self.closed.set()
            self._udp.close()
