"""`piloto serve`: an MCP server over HTTP whose tools pilot one Jumping Sumo. It keeps drome's tool
specification, TOOLS.md, as an endpoint tool whose calls are all short (T-1 to T-5, T-11, T-12,
T-14 to T-16).

A call that moves the drone ends with it standing still, however it ends: its time is up, `stop`
is called, or its client goes away. The same call sent again with its `drome/idempotencyKey` is
answered as the first was, and moves nothing twice.
"""
import argparse
import base64
import collections
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import traceback
from pathlib import Path

from piloto import __version__, link as wire
from piloto.pilot import MAX_SECONDS, Failed, Pilot

PATH, OLDER, KEY, CLASS = "/mcp", "2025-06-18", "drome/idempotencyKey", "drome/class"
KEPT_KEYS, KEPT_ARTIFACTS, LARGEST = 256, 32, 8 << 20
SERVED = Path(__file__).with_name("drome")
INSTRUCTIONS = (
    "piloto pilots one Parrot Jumping Sumo, a two-wheeled ground robot that drives, turns, jumps and has a "
    "camera. Call `status` first, `look` to see what is ahead, then move in short steps, looking between "
    "them. `stop` ends any move at once. The drone senses no obstacle and no edge.")


def tool(description, required=(), **properties):
    return {"description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": list(required),
                            "additionalProperties": False}}


ENDS = " One move is made at a time; the call is answered when the move has ended."
TOOLS = {
    "status": tool(
        "Whether the drone is reached, and what it last said: batteryPercent, posture, alert, jumpLoad, "
        "jumpMotor, speedCmPerS, linkQuality. Moves nothing. With connected false, why says what to do. "
        "simulated is true where no real drone is behind this server."),
    "look": tool(
        "Takes one picture with the drone's front camera and answers it, as an image and as the artifact "
        "`picture`. Moves nothing. Look before a move, and after it."),
    "stop": tool(
        "Stops the drone at once: ends the move under way, its animation or its jump. Safe to call at any "
        "time. It does not wait for the move's own call."),
    "drive": tool(
        "Drives at a speed for some seconds, then stands still. Start slow and short, such as speed 20 for 1 "
        "second, and look at what it did: the distance depends on the floor. Give turn too to drive in a "
        "curve." + ENDS, ["speed", "seconds"],
        speed={"type": "integer", "minimum": -100, "maximum": 100,
               "description": "Percent of full speed, about 2 m/s; negative drives backwards."},
        seconds={"type": "number", "exclusiveMinimum": 0, "maximum": MAX_SECONDS,
                 "description": f"How long to drive, {MAX_SECONDS} at most."},
        turn={"type": "integer", "minimum": -100, "maximum": 100, "default": 0,
              "description": "How hard to turn while driving: positive to the right, negative to the left."}),
    "turn": tool(
        "Turns on the spot by an angle." + ENDS, ["degrees"],
        degrees={"type": "number", "minimum": -360, "maximum": 360,
                 "description": "Positive to the right, negative to the left."}),
    "jump": tool(
        "Jumps with the spring: long, forwards, about 80 cm, or high, up, about 80 cm. It lands hard: only "
        "with a clear floor, nothing fragile near and nobody close." + ENDS, ["type"],
        type={"type": "string", "enum": list(wire.JUMPS)}),
    "posture": tool(
        "Takes a posture: standing, balanced on its wheels; jumper, the spring down, ready to jump; or kicker, "
        "the spring in front, to push things." + ENDS, ["posture"],
        posture={"type": "string", "enum": list(wire.POSTURES)}),
    "animate": tool(
        "Plays one of the drone's own animations. All of them move it, and spinjump jumps: leave a metre clear "
        "around it. One still playing after 5 seconds goes on; stop ends it." + ENDS, ["animation"],
        animation={"type": "string", "enum": list(wire.ANIMATIONS[1:])}),
}


def checked(name, arguments):
    """The arguments, or Failed `underspecified` for what the schema does not allow."""
    schema = TOOLS[name]["inputSchema"]
    known = schema["properties"]

    def refuse(why):
        raise Failed("underspecified", f"{name}: {why}")

    for argument, value in arguments.items():
        if argument not in known:
            refuse(f"takes no argument {argument}" + (f": it takes {', '.join(known)}" if known else ""))
        p, shown = known[argument], json.dumps(value)[:80]
        if p["type"] == "string":
            if value not in p["enum"]:
                refuse(f"{argument} is {shown}: give one of {', '.join(p['enum'])}")
            continue
        whole = p["type"] == "integer"
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (whole and value != int(value)):
            refuse(f"{argument} is {shown}: give a {'whole ' if whole else ''}number")
        low = p.get("minimum", p.get("exclusiveMinimum"))
        # Written so that NaN, which compares false, is refused.
        if not low <= value <= p["maximum"] or value == p.get("exclusiveMinimum"):
            refuse(f"{argument} is {shown}: give {'more than ' if 'exclusiveMinimum' in p else ''}{low} "
                   f"to {p['maximum']}")
        if whole:
            arguments = dict(arguments, **{argument: int(value)})
    for argument in schema["required"]:
        if argument not in arguments:
            refuse(f"needs {argument}")
    return arguments


class Artifacts:
    """The last few pictures, and what was put, in memory, by digest."""

    def __init__(self):
        self.held, self.lock = collections.OrderedDict(), threading.Lock()

    def keep(self, data):
        digest = hashlib.sha256(data).hexdigest()
        with self.lock:
            self.held[digest] = data
            self.held.move_to_end(digest)
            while len(self.held) > KEPT_ARTIFACTS:
                self.held.popitem(last=False)
        return digest


class Service:
    def __init__(self, pilot):
        self.pilot, self.artifacts = pilot, Artifacts()
        self.keys, self.lock = collections.OrderedDict(), threading.Lock()

    def call(self, name, arguments, key=None):
        if not key:
            return self._made(name, arguments)
        with self.lock:
            first = key not in self.keys
            if first:
                self.keys[key] = {"ended": threading.Event(), "result": None, "call": (name, arguments)}
                while len(self.keys) > KEPT_KEYS:
                    self.keys.popitem(last=False)
            kept = self.keys[key]
        if kept["call"] != (name, arguments):
            return error("underspecified", "this idempotency key was given with another call")
        if first:
            try:
                kept["result"] = self._made(name, arguments)
            finally:
                kept["ended"].set()
        kept["ended"].wait()
        return kept["result"]

    def _made(self, name, arguments):
        try:
            arguments = checked(name, arguments)
            if name == "look":
                return self._look()
            return result(getattr(self.pilot, name)(**arguments))
        except Failed as e:
            return error(e.cls, str(e))
        except Exception as e:  # noqa: BLE001 - a fault of piloto's own is the call's error
            traceback.print_exc()
            return error("transient", f"{name} failed inside piloto: {type(e).__name__}: {e}")

    def _look(self):
        jpeg = self.pilot.look()
        told = {"picture": {"artifact": "sha256:" + self.artifacts.keep(jpeg), "bytes": len(jpeg),
                            "mediaType": "image/jpeg"},
                "simulated": self.pilot.simulator is not None}
        out = result(told)
        out["content"].append({"type": "image", "data": base64.b64encode(jpeg).decode(), "mimeType": "image/jpeg"})
        return out


def result(told):
    return {"resultType": "complete", "isError": False, "structuredContent": told,
            "content": [{"type": "text", "text": json.dumps(told)}]}


def error(cls, why):
    return {"resultType": "complete", "isError": True, "_meta": {CLASS: cls},
            "content": [{"type": "text", "text": why}]}


def resources():
    """{uri: (type, text)}: the manifest and the skill drome installs piloto with (T-15, T-16)."""
    files = {"drome://tool.yaml": ("application/yaml", SERVED / "tool.yaml"),
             "skill://piloto/SKILL.md": ("text/markdown", SERVED / "skills" / "piloto" / "SKILL.md")}
    # LF whatever a Windows checkout made of them, so the digests drome keeps are the same everywhere.
    return {uri: (kind, path.read_bytes().replace(b"\r\n", b"\n").decode()) for uri, (kind, path) in files.items()}


def names_both_revisions():
    """T-3 wants the error for an unknown version to name both revisions; the SDK names the modern
    ones alone. As academia does, for mcp 2.3.0, which pyproject.toml pins."""
    import mcp.shared.inbound as inbound
    real = inbound.UnsupportedProtocolVersionErrorData
    if getattr(real, "both", False):
        return

    def both(*, supported, requested):
        return real(supported=[*supported, *({OLDER} - set(supported))], requested=requested)

    both.both, both.model_validate = True, real.model_validate
    inbound.UnsupportedProtocolVersionErrorData = both


def server_of(service):
    import anyio
    from mcp.server.lowlevel import Server
    from mcp.shared.exceptions import MCPError
    names_both_revisions()
    served, always = resources(), {"resultType": "complete", "ttlMs": 0, "cacheScope": "public"}

    async def list_tools(ctx, params):
        return dict(always, tools=[dict(t, name=name) for name, t in TOOLS.items()])

    async def list_resources(ctx, params):
        return dict(always, resources=[{"uri": uri, "name": uri.split("://")[1], "mimeType": kind}
                                       for uri, (kind, _) in served.items()])

    async def read_resource(ctx, params):
        uri = str(params.uri)
        if uri not in served:
            raise MCPError(-32602, f"no resource {uri}: piloto has {', '.join(served)}")
        kind, text = served[uri]
        return dict(always, contents=[{"uri": uri, "mimeType": kind, "text": text}])

    async def call_tool(ctx, params):
        if params.name not in TOOLS:
            raise MCPError(-32602, f"no tool {params.name}: piloto has {', '.join(TOOLS)}")
        key = ((ctx.params or {}).get("_meta") or {}).get(KEY)
        moves = params.name not in ("status", "look", "stop")
        try:
            return await anyio.to_thread.run_sync(
                service.call, params.name, params.arguments or {}, key if isinstance(key, str) else None,
                abandon_on_cancel=True)
        except anyio.get_cancelled_exc_class():
            if moves:  # Its client is gone: nobody is watching this move any more.
                threading.Thread(target=quietly, args=(service.pilot.stop,), daemon=True).start()
            raise

    return Server("piloto", version=__version__, instructions=INSTRUCTIONS, on_list_tools=list_tools,
                  on_call_tool=call_tool, on_list_resources=list_resources, on_read_resource=read_resource)


def quietly(work):
    try:
        work()
    except Failed as e:
        print(f"piloto: {e}", file=sys.stderr)


def routes(service):
    from starlette.responses import Response
    from starlette.routing import Route

    async def artifact(request):
        digest = request.path_params["digest"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            return Response("not a SHA-256 digest\n", status_code=400)
        if request.method in ("GET", "HEAD"):
            data = service.artifacts.held.get(digest)
            return Response(status_code=404) if data is None else Response(data, media_type="image/jpeg")
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > LARGEST:
                return Response(status_code=413)
        if hashlib.sha256(body).hexdigest() != digest:
            return Response("the body is not that digest's: nothing was stored\n", status_code=400)
        service.artifacts.keep(body)
        return Response(status_code=204)

    return [Route(PATH + "/artifacts/{digest}", artifact, methods=["GET", "HEAD", "PUT"])]


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>piloto: live view</title>
<style>
html, body { margin: 0; height: 100%; background: #0d1117; color: #d4592a; font: 16px/1.4 "Palatino Linotype", Palatino, serif; }
body { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; }
img { max-width: 100vw; max-height: calc(100vh - 60px); image-rendering: auto; background: #000; }
</style></head>
<body><img src="video.mjpg" alt="The drone's camera">
<div>DRONE &middot; the stream ends when this page is closed</div></body></html>
"""
# Each frame waits at most this long for the next; a camera quiet for longer ends the stream.
FRAME_WAIT = 3.0


def video_routes(pilot):
    """The live view, for a browser on this computer: /video, a page, and /video.mjpg, its stream."""
    import anyio
    from starlette.responses import HTMLResponse, Response, StreamingResponse
    from starlette.routing import Route

    async def page(request):
        drone = "a SIMULATED drone" if pilot.simulator else "the drone's camera"
        return HTMLResponse(PAGE.replace("DRONE", drone))

    async def stream(request):
        try:
            link = await anyio.to_thread.run_sync(pilot.watch)
        except Failed as e:
            return Response(f"{e}\n", status_code=503, media_type="text/plain")

        async def frames():
            try:
                seen = link.video.count
                while True:
                    got = await anyio.to_thread.run_sync(link.video.after, seen + 1, FRAME_WAIT,
                                                         abandon_on_cancel=True)
                    if got is None:
                        return
                    seen, jpeg = got
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                           + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
            finally:
                # Even when the page closing cancelled the stream.
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(pilot.unwatch, link)

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    return [Route("/video", page), Route("/video.mjpg", stream)]


def guarded(app, token):
    """Every request needs the token."""
    want = b"Bearer " + token.encode()

    async def asgi(scope, receive, send):
        if scope["type"] == "http" and not hmac.compare_digest(
                dict(scope["headers"]).get(b"authorization", b""), want):
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"www-authenticate", b"Bearer"), (b"content-length", b"0")]})
            await send({"type": "http.response.body"})
            return
        await app(scope, receive, send)

    return asgi


def app_of(service, host="127.0.0.1", token=None):
    app = server_of(service).streamable_http_app(streamable_http_path=PATH, host=host, stateless_http=True,
                                                 custom_starlette_routes=routes(service) + video_routes(service.pilot))
    return guarded(app, token) if token else app


def main(argv=None):
    p = argparse.ArgumentParser(prog="piloto", description="Pilots a Parrot Jumping Sumo as an MCP server.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("serve", help="serve MCP over HTTP at /mcp")
    s.add_argument("--http", default="127.0.0.1:8790", metavar="HOST:PORT")
    s.add_argument("--drone", default=wire.HOST, metavar="ADDRESS", help="the drone's address (%(default)s)")
    s.add_argument("--simulate", action="store_true", help="pilot a simulated drone, and no real one")
    args = p.parse_args(argv)
    host, _, port = args.http.rpartition(":")
    if not host or not port.isdigit():
        p.error("--http: give HOST:PORT")
    token = os.environ.get("PILOTO_TOKEN")
    if host not in ("127.0.0.1", "localhost") and not token:
        p.error("on an address other than 127.0.0.1 anyone on the network could move the drone: "
                "set PILOTO_TOKEN to the token its clients must send")
    import uvicorn
    simulator = None
    if args.simulate:
        from piloto.sim import Simulator
        simulator = Simulator()
    pilot = Pilot(simulator, host=args.drone)
    print(f"piloto {__version__}: MCP at http://{host}:{port}{PATH}, live view at http://{host}:{port}/video, "
          + ("a SIMULATED drone" if simulator else f"the drone at {args.drone}"), file=sys.stderr, flush=True)
    try:
        uvicorn.run(app_of(Service(pilot), host, token), host=host, port=int(port), log_level="warning",
                    timeout_graceful_shutdown=1)
    finally:
        pilot.close()
