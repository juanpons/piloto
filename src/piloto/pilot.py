"""What piloto's calls do, over one link that is opened when first needed and opened again if lost."""
import math
import threading
import time

from piloto import link as wire
from piloto.link import SUMO, Link, LinkError, command

MAX_SECONDS = 10
JUMP_SETTLES, POSTURE_SETTLES, ANIMATION_RUNS = 3.0, 2.0, 5.0
# The camera's first frames are dark while its exposure settles.
FRAMES_SKIPPED, PICTURE_WAIT = 8, 6.0


class Failed(Exception):
    """A call that ends as an error, with drome's class for why (TOOLS.md, T-5)."""

    def __init__(self, cls, why):
        super().__init__(why)
        self.cls = cls


class Pilot:
    def __init__(self, simulator=None, **where):
        self.simulator = simulator
        self.where = where if simulator is None else dict(host=simulator.host, port=simulator.port, d2c_port=0)
        self._link, self._linking = None, threading.Lock()
        self._moving = threading.Lock()
        self._stops, self._stopped = 0, threading.Condition()
        self._jumped = 0.0
        # How many want the camera's stream, for each link: the live view's pages and `look`.
        self._watching, self._watch_lock = {}, threading.Lock()

    def link(self):
        with self._linking:
            if self._link is not None and not self._link.alive:
                self._link.close()
                self._link = None
            if self._link is None:
                try:
                    self._link = Link(**self.where)
                except LinkError as e:
                    raise Failed("transient", str(e)) from e
            return self._link

    def close(self):
        with self._linking:
            if self._link is not None:
                self._link.close()
                self._link = None

    def state(self, link):
        with link.changed:
            told = dict(link.state)
        told.pop("video", None)
        return dict({"connected": True, "simulated": self.simulator is not None}, **told)

    # --- the calls

    def status(self):
        try:
            return self.state(self.link())
        except Failed as e:
            return {"connected": False, "simulated": self.simulator is not None, "why": str(e)}

    def stop(self):
        """Never waits for a move to end: it is what ends it."""
        with self._stopped:
            self._stops += 1
            self._stopped.notify_all()
        # Not through self.link(), whose lock a slow connection may hold: with no link nothing moves.
        link = self._link
        if link is None or link.closed.is_set():
            return {"stopped": True, "connected": False,
                    "why": "piloto has no link to a drone, so it is driving none"}
        link.halt()
        try:
            link.send(command(SUMO, 2, 4, "I", 0))
            if time.monotonic() - self._jumped < 10:
                link.send(command(SUMO, 2, 0))
        except LinkError as e:
            raise Failed("transient", f"stop was sent, but {e}. Pick the drone up if it is still moving") from e
        return dict({"stopped": True}, **self.state(link))

    def _move(self, start, seconds):
        """Makes one move and waits for it: until its time is up, a stop, or a lost link."""
        if not self._moving.acquire(blocking=False):
            raise Failed("transient", "the drone is still making another move: wait for it to end, or call stop")
        try:
            with self._stopped:
                stops = self._stops
            link = self.link()
            if self._stops != stops:
                return dict({"done": False, "why": "stopped before it began"}, **self.state(link))
            try:
                start(link)
                end = time.monotonic() + seconds
                with self._stopped:
                    while (left := end - time.monotonic()) > 0 and self._stops == stops:
                        if not link.alive:
                            raise LinkError("the drone stopped answering during the move")
                        self._stopped.wait(min(left, 0.1))
            except LinkError as e:
                raise Failed("transient", str(e)) from e
            finally:
                link.halt()
            if self._stops != stops:
                return dict({"done": False, "why": "stopped by a call of stop"}, **self.state(link))
            told = dict({"done": True}, **self.state(link))
            # Told up to half a second ago, while it still moved.
            return {k: v for k, v in told.items() if k not in ("speed", "speedCmPerS")}
        finally:
            self._moving.release()

    def drive(self, speed, seconds, turn=0):
        # The link itself ends the drive, so it ends on time whatever becomes of this thread.
        return self._move(lambda link: link.pilot(speed, turn, seconds), seconds)

    def turn(self, degrees):
        return self._move(lambda link: link.send(command(SUMO, 0, 2, "f", math.radians(degrees))),
                          0.7 + abs(degrees) / 180)

    def jump(self, type):
        def start(link):
            self._jumped = time.monotonic()
            link.send(command(SUMO, 2, 3, "I", wire.JUMPS.index(type)))

        done = self._move(start, JUMP_SETTLES)
        if done.get("jumpMotor", "none") != "none":
            raise Failed("capability", f"the drone's jump motor reports: {done['jumpMotor']}")
        return done

    def posture(self, posture):
        return self._move(lambda link: link.send(command(SUMO, 0, 1, "I", wire.POSTURES.index(posture))),
                          POSTURE_SETTLES)

    def animate(self, animation):
        return self._move(lambda link: link.send(command(SUMO, 2, 4, "I", wire.ANIMATIONS.index(animation))),
                          ANIMATION_RUNS)

    def watch(self):
        """Starts the camera's stream, or counts one more who wants it; answers the link it is on."""
        link = self.link()
        with self._watch_lock:
            if not self._watching.get(link):
                try:
                    link.send(command(SUMO, 18, 0, "B", 1))
                except LinkError as e:
                    raise Failed("transient", str(e)) from e
            self._watching[link] = self._watching.get(link, 0) + 1
        return link

    def unwatch(self, link):
        """One fewer wants the stream; the last one stops it."""
        with self._watch_lock:
            self._watching[link] -= 1
            if self._watching[link]:
                return
            del self._watching[link]
            if not link.closed.is_set():
                try:
                    link.send(command(SUMO, 18, 0, "B", 0))
                except LinkError:
                    pass  # A drone not heard any more sends no video either.

    def look(self):
        """One JPEG from the camera. Works during a move, and while the live view is watched."""
        link = self.watch()
        try:
            got = link.video.after(link.video.count + FRAMES_SKIPPED, PICTURE_WAIT)
        finally:
            self.unwatch(link)
        if got is None:
            raise Failed("transient", "the drone's camera sent no whole picture in time")
        return got[1]
