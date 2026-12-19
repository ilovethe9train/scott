# BallsDex FNAF — v10 event-logic reconstruction overlay

This is a **code-only update** for the existing BallsDex FNAF package. It does not redistribute the supplied game's images, audio, or Clickteam runtime. Keep your existing local `fnaf/assets/original_export/resources/` folder and extract this ZIP over your current `extra/fnaf/` folder, choosing **merge/overwrite**, not delete-and-replace.

## Install

1. Back up your current `extra/fnaf` directory.
2. Extract this ZIP into the existing `extra/fnaf` directory and allow `fnaf/cog.py` to be overwritten.
3. Do not delete `fnaf/assets/`; the existing code references those local files.
4. Keep your existing `extra.toml` entry:

```toml
[[ballsdex.packages]]
location = "/code/extra/fnaf"
path = "fnaf"
enabled = true
editable = true
```

5. Restart the bot and use `/fnaf start`.

## What changed in v10

- AI opportunities use a 4.97-second check interval.
- Freddy has a dedicated East Hall Corner terminal state; the previous code treated him like a normal right-door attacker.
- Freddy's camera observation blocks his movement while his current feed is being watched; his final approach is resolved separately from Bonnie/Chica doorway logic.
- Foxy's progress pauses while Pirate Cove is actively watched; leaving the feed allows progress checks to resume.
- Foxy's run, door collision, power penalty, and return-to-cove cycle are separated.
- Doorway logic distinguishes Bonnie/Chica door waits from Freddy's East Hall Corner behavior.
- Light buttons emulate a short press (1.35 seconds) instead of leaving lights on indefinitely, which better matches the original hold-to-use control with Discord's click-only interface.
- Power drain is recalculated after short light pulses expire.
- Golden Freddy's rare camera trigger is separated from the office apparition on monitor-lower.
- The mode progression reflects the source's labels: Nights 1–5, 6th Night, and 7th Night/Custom Night (0–20 per-character AI controls). The source export itself has a demo end-screen describing the full five-day experience plus two unlockable modes.
- Message refresh interval increased to 5 seconds to reduce Discord edit pressure.

## What is actually recovered from the source

The supplied `.cc1` contains `Application.ccj`, a serialized Clickteam project container. Its UTF-16LE strings include the game's object/state names: `bonie AI`, `chica AI`, `freddy AI`, `foxy AI`, `fox progress`, `power left`, `usage meter`, `ready to attack left`, `ready to attack right`, `got you left`, `got you right`, `freddy got in`, `control room view`, `control room follow`, `not using tablet`, `time of day`, and `minute counter`, plus camera labels for 1A–7. The export also contains the string `(0-2)easy (3-6)med (7-12)hard (12+)extreme` and the demo message about a five-day experience plus two unlockable modes.

These are real identifiers/text recovered from the binary. They do **not** reveal the complete event expressions, condition/action ordering, or every random/timer constant. Therefore v10 is a more disciplined reconstruction, not a byte-for-byte decompilation. Default AI values, route branching, power drain coefficients, and some timing remain estimates.

## Runtime constraints

Discord messages cannot host the original Clickteam canvas, hold a key continuously, or autoplay an embedded game soundtrack. The interface therefore uses buttons, short light pulses, refreshed still images, and text/audio cues. The original HTML5 export remains in the user's existing local asset folder; it is not executed by this Python package.
