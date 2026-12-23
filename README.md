# <img src="piloto-title.png" alt="piloto" width="441">

> from *pēdōtēs* = helmsman

**piloto** is the tool [drome](https://github.com/juanpons/drome) installs to pilot a Parrot Jumping
Sumo. A job or a session drives it, turns it, makes it jump, and sees through its camera.

It is an MCP server that speaks the drone's own Wi-Fi protocol. It knows nothing of drome, so Claude
Code or any other MCP client can call it too.

<p><br><img src="piloto-p.png" alt="" width="16"><br><br></p>

## Status

**Alpha.** Tested against a simulated drone, which comes with it, and `drome tool check`. Not yet
tried on a real drone.

## Install

On a computer with two network connections, one of them Wi-Fi for the drone, and Python 3.12 or later:

```powershell
git clone https://github.com/juanpons/piloto.git
cd piloto
uv venv .venv
uv pip install --python .venv\Scripts\python.exe .
```

The last `.` is this folder: it installs piloto from the code just fetched. Run the rest from here too.

## Quick start

1. Switch the drone on, and join its Wi-Fi, `JumpingSumo-...`, with one adapter. The other stays on
   your network.
2. Start piloto, and its tunnel to drome's host:

   ```powershell
   .\start.ps1 -DromeHost homelab      # add -Simulate to pilot a simulated drone
   ```

3. On drome's host, once:

   ```bash
   drome install mcp://127.0.0.1:8790/mcp
   ```

Then ask in your session: *What does the drone see?* or *Drive forward a little.*

Without drome, any MCP client on the same computer reaches it at `http://127.0.0.1:8790/mcp`. On any
other address `piloto serve --http` wants a token its clients send as a bearer, in `PILOTO_TOKEN`.

## Tools

| Call | What it does |
|---|---|
| `status` | Battery, posture, alerts, and whether the drone is reached |
| `look` | One picture from the camera |
| `drive` | Drives at a speed, for 10 seconds at most, straight or in a curve |
| `turn` | Turns on the spot by an angle |
| `jump` | Jumps, long or high |
| `posture` | Standing, jumper or kicker |
| `animate` | Plays one of the drone's animations |
| `stop` | Ends any move at once |

The drone senses no obstacle and no edge: give it clear floor. Every drive has an end that piloto keeps
by itself, and a move stops when its caller goes away. If piloto or the Wi-Fi fails during a move, what
the drone does is up to the drone: stay near it.

If `status` says no datagrams arrive, let Python through Windows Firewall on the drone's network.

## Live view

While piloto runs, open `http://127.0.0.1:8790/video` in a browser on the same computer to watch the
drone's camera live. The drone streams only while a page or a `look` wants it, and stops when the
last page closes. drome's sessions don't see the stream: they see the stills `look` answers. The view
is not served to other computers: on another address than 127.0.0.1, `piloto serve` wants a token a
browser cannot send.

## Development

To change piloto, install it so that it runs from this folder's code (`-e`), with what its tests need (`[test]`):

```powershell
uv pip install --python .venv\Scripts\python.exe -e ".[test]"
```

`.venv\Scripts\python -m pytest -n auto tests` runs the tests.
`tools/artwork.py` draws the images. The manifest and the skill drome installs are in
[`src/piloto/drome/`](src/piloto/drome/).

## Community

- **Ask** a question or share an idea in [Discussions](https://github.com/juanpons/piloto/discussions).
- **Report** a bug with an issue: what you did and what piloto did.
- **Report a security problem** [privately](https://github.com/juanpons/piloto/security/advisories/new), not
  in an issue.

## Credits

piloto is not affiliated with Parrot. Its protocol was written from Parrot's published ARSDK sources;
none of their code is included.

## License

[Apache License 2.0](LICENSE).
