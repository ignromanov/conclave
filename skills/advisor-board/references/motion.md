# Marking a drawing so that it moves

The room moves an SVG avatar and the things in a backdrop. The drawing only **names its parts**; what a name does and how
often is decided by the engine, so every figure on a board keeps one rhythm. No scripts, no styles, no `<animate>`.

```xml
<g id="do-wave-1" transform-origin="178 178"> … the whole arm, drawn as usual … </g>
```

- The id is `do-` + a name from the table, exactly, + any tail after a hyphen: `do-wave`, `do-wave-1`. Ids in one file differ.
- `transform-origin="x y"` is the point the part turns around: a shoulder, a hip, the middle of an eye. It counts in the
  coordinates of the part itself.
- The part must not have a `transform` of its own, the motion would replace it. Put the transform on a `<g>` around it.
- Groups with one name start together, so a neck in two layers is `do-lean-1` and `do-lean-2`.
- The drawing at rest must look right without any motion: that is what the wall and "Motion: off" show.
- A figure with no marks still breathes while it works. A raster avatar only breathes.

| Name | What it does | When |
|---|---|---|
| `blink` | the eye closes for a moment | all the time, while at work or waiting |
| `lid` | an eyelid drops over the eye | the same |
| `look` | pupils slide to the side; no origin | a habit: one of them every 12-20 s at work |
| `nod` | the head tilts | habit |
| `twitch-l`, `twitch-r` | ears, feelers, a crest | habit |
| `sway` | a branch, a wing, a sheet of paper | habit |
| `swing` | something that hangs: an arm, a leg, a lamp | habit |
| `wave` | a wide move of the arm | your own work: all you have, together, every 45-75 s |
| `snip`, `snipback` | two blades, towards each other | work |
| `scan` | a lens going over a page | work |
| `fall` | something small drops and fades; no origin; add `opacity="0"` | work |
| `rock`, `level` | the whole body rocks; `level` is what keeps the horizon inside it | work |
| `write` | a pen in small strokes | work |
| `lean` | neck or body bends forward | work |
| `strike` | a hand crosses something out | work |
| `draw` | a line is drawn anew; no origin, `pathLength="1"` on the line itself | work |
| `tap` | a foot, a sign | once, when you start to wait for the operator |

Mark `working` and `waiting` first: they are seen most. Give your work one gesture that says who you are, not all of them.

## Things in a backdrop

Wrap a thing in `<g id="thing-<name>">` and name its parts the same way. Things move only while somebody on the board is at work.

| Name | What it does | When |
|---|---|---|
| `flicker` | a flame; the tail `-2` burns at another pace | all the time |
| `flap` | a wing | rarely |
| `smoke` | rises and fades; tails `-1`, `-2`, `-3` follow each other; no origin, `opacity="0"` | once, when an advisor is done |
| `cast` | drops from above; no origin, `opacity="0"` | once, when a note is hung |

A part with the id `alert` (and `opacity="0"`) sweeps across once when somebody starts to wait for the operator.

## Check it

```bash
python3 -m engine avatar validate .conclave/agent-memory/advisors/avatars/<id>   # names a wrong mark
```

`avatar layer-add` and `board theme --backdrop-file` check the same. Then open your board, set your state to `working` and watch
for a minute. The motion can be turned off in the room under **View → Motion**, and it stops by itself without a connection.
