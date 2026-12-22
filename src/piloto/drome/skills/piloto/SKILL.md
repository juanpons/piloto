---
name: piloto
description: Pilot a Parrot Jumping Sumo, a small two-wheeled ground robot with a camera and a spring, through piloto, with drome's calls or piloto's own status, look, drive, turn, jump, posture, animate and stop. Use when the person wants the drone to move, jump, turn, explore, show what its camera sees or report its battery, and when piloto says no drone is connected.
---

# Piloting the Jumping Sumo

The drone drives on the floor on two wheels, turns on the spot, jumps with a spring, and sees through
one front camera. It senses no obstacle and no edge: you are its only caution.

Through drome, make each call with drome's `call`, such as
`{"call": "piloto.drive", "arguments": {"speed": 20, "seconds": 1}}`. The Tool may be installed under
another name: use the references drome's `calls` gives. With piloto's own tools, call them as they are.

## Before the first move

1. Call `status`. With `connected: false`, tell the person what `why` says; you cannot join the
   drone's Wi-Fi for them. With `simulated: true`, say so: no real drone will move.
2. Ask the person whether the drone is on the floor with a clear metre around it, away from stairs,
   people and pets. Two clear metres before a jump. Wait for their answer. Their request to move is
   not that answer.
3. Under 15 percent `batteryPercent`, say so and do not jump.

## Moving

- Work in small steps: `look`, one move, `look` again. Begin with `speed` 20 for 1 second, and learn
  from it how far the drone goes on this floor.
- `drive` takes `speed` (-100 to 100, negative backwards), `seconds` (10 at most) and `turn` (positive
  right). The drone stands still when it ends.
- `turn` takes `degrees`, positive right. It is not exact: check with `look`.
- `posture` changes how it stands; `kicker` puts the spring in front.
- `jump` and `animate` only when the person asked for them.
- An answer with `done: true` says the time of the move passed, not that the drone got where you
  meant: it reports no position. An answer with `done: false` was stopped.

## Stopping

- Call `stop` at once when the person says stop, or a picture shows a person, a pet, stairs or an edge
  close ahead. It works during a move.
- Never repeat a failed move without `status` and `look` first: it may have moved.
- If `stop` itself fails, tell the person to pick the drone up.

## Pictures

`look` answers the picture as an image, and as the artifact `picture`. Through drome, read it with
drome's `artifact` by its digest. It may show people and their home: post it nowhere the person did
not ask for.
