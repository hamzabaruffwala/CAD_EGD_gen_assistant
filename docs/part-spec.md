# Part spec reference (`cad-egd/partspec@1`)

A part spec describes one printable part as a **base shape plus features**, with **provenance on every
number**. It is the input to `cad-egd part build | drawing | check` and the file an AI draft writes first.
Examples: [`examples/print-parts/`](../examples/print-parts).

```yaml
schema: cad-egd/partspec@1      # optional; this version is the default
name: Reader adapter plate      # required: drawing title
part_number: reader-adapter-plate   # optional: file stem and title block (else the name is used)
job: J-0006                     # optional: job reference, shown in the title block if there is no part number
material: PETG                  # required (free text)
process: FDM                    # required: FDM | SLA | SLS | CNC | laser | other
units: mm                       # only mm
description: ...                # optional
dims: {...}                     # required: every number, with provenance (below)
base: {...}                     # required: plate, cylinder, profile (any outline) or revolve
features: [...]                 # optional: holes, pockets, bosses, slots, cutouts, pads, fillets, chamfers, mirrors
notes: [...]                    # optional: extra drawing notes
print: {...}                    # optional: print intent (drawing notes, Creality project)
review: {...}                   # optional: AI review data copied into report.json
```

## Dims and provenance

```yaml
dims:
  reader_dx: {value: 67, prov: read,    source: "installation guide rev 1.3 p.6"}
  mech_dx:   {value: 49, prov: assumed, source: "scaled off the listing photo"}
  t:         {value: 6,  prov: derived, source: "M4 x 10 csk screw into a 5 mm insert"}
  win_h:     {expr: "win_h0 + 2 * win_dy", prov: derived}
```

| `prov` | Meaning | Rules |
|---|---|---|
| `read` | Taken from a document, datasheet, drawing, or a measurement the customer gave | `source` required: cite it (doc, page, photo, message) |
| `derived` | Calculated or chosen by a stated rule (clearance, wall, house style) | `value` + `source`, or `expr` over other dims |
| `assumed` | A guess | `source` required (why this guess). Listed under **CONFIRM** on the drawing and in `report.json`; anything computed from it gets a `*` |

Expressions use `+ - * / ** %`, parentheses, `min max abs sqrt round`, and `sin cos tan` (degrees). An
expression must use at least one dim, so constants cannot slip in without a source.

## Parameters

A geometry parameter is a **dim name** (`plate_w`), an **expression** (`"plate_w / 2 - 6"`) or an
**inline dim** (`{value: 3, prov: derived, source: "..."}`). Bare numbers are refused. The only exceptions
are positions of exactly `0`, angles (countersink, slot, revolve `angle`), pattern `count` and `start_angle`,
and the positions in an edge selector (they pick edges; they don't size anything).

### Paths (outlines)

A path is a list of points `[x, y]` and arcs `{via: [x, y], to: [x, y]}` (an arc from the previous point
through `via` to `to`). It closes back to its first point by itself. Every coordinate is a parameter like any
other: a dim, an expression or 0.

```yaml
outline: [[0, tip], ["-tx", "ty"], {via: [0, "-r"], to: ["tx", "ty"]}]     # a teardrop
```

## Coordinates

Millimetres. The base sits on the print bed with its bottom face at z = 0, centred on the origin in X and Y.
`from: top` is the face at z = thickness (or height); `from: bottom` is the bed face. Model the part **in
its print orientation**.

## Base

| `type` | Required | Optional |
|---|---|---|
| `plate` | `width` (X), `depth` (Y), `thickness` (Z) | `corner_radius`, `bottom_chamfer`, `top_chamfer` |
| `cylinder` | `diameter`, `height` | `bottom_chamfer`, `top_chamfer` |
| `profile` | `outline` (a path in XY), `thickness` (Z) | (use `fillet` / `chamfer` features for edges) |
| `revolve` | `profile` (a path of `[r, z]` points, r ≥ 0, lowest z = 0) | `angle` (degrees, default 360) |

A `bottom_chamfer` of about 0.4 to 0.6 mm hides elephant's foot. A `profile` base is not centred for you: the
outline's own coordinates are used. A shape best seen from the side (a wedge, a hook, a lip) is drawn as its
side view and printed on its side, with `thickness` as its width. A `revolve` turns about the Z axis.

## Features

Common keys: `id` (unique; default `<type>-<n>`), `from` (`top` or `bottom`), `at` (`[x, y]` or a list of
them; default `[0, 0]`), `pattern`, `thread` (callout text such as `M4 thread-forming`), `note`.

| `type` | Required | Optional |
|---|---|---|
| `hole` | `diameter`, `depth` (dim or `thru`) | `countersink: {diameter, angle=90, recess}`, `counterbore: {diameter, depth}`, `lead_in` |
| `pocket` | `width`, `length`, `depth` (dim or `thru`) | `corner_radius` |
| `boss` | `diameter`, `height` | (adds material on the chosen face) |
| `slot` | `length` (end to end), `width`, `depth` (dim or `thru`) | `angle` (degrees, from X) |
| `cutout` | `outline` (a path, relative to each `at`), `depth` (dim or `thru`) | |
| `pad` | `outline` (a path, relative to each `at`), `height` | (adds material on the chosen face) |
| `fillet` | `radius`, `edges` | |
| `chamfer` | `size`, `edges` | |
| `mirror` | `plane`: `yz` (x → -x) or `xz` (y → -y) | `keep` (true: add the mirror image; false: flip), `offset` |

A `thru` hole, pocket, slot or cutout also goes through any boss or pad.

**Order.** Holes, pockets, slots, cutouts, bosses and pads are gathered and applied together (bosses and pads
first, then every cut). `fillet`, `chamfer` and `mirror` act on the part built up to that point, in the order
the spec lists them, and take only `id`, `note` and their own keys. A `mirror` that keeps the original adds the
mirror image and applies every cut made so far on both sides, so a hole on one side is mirrored, not filled.

**Edge selectors** pick the edges of the part built so far by where they are; every key narrows the choice:

| Key | Picks |
|---|---|
| `where` | `all`, `top` / `bottom` (in the highest / lowest Z plane), `vertical`, `horizontal` |
| `axis` | `x`, `y` or `z`: straight edges along that axis |
| `at` | `{z: 8}` (or x / y): edges lying in that plane |
| `near` | `[x, y, z]`: edges within `tol` (default 1 mm) of the point |
| `within` | `[[x0, y0, z0], [x1, y1, z1]]`: edges wholly inside the box |
| `kind` | `line` or `curve` |

`edges: top` is short for `edges: {where: top}`.

Patterns repeat a feature around each `at` point:

| `pattern.type` | Keys | Points |
|---|---|---|
| `rect` | `dx`, `dy` | 4 corners of a dx × dy rectangle, centred (dimensioned on the plan) |
| `circle` | `diameter`, `count`, `start_angle` (deg) | equally spaced on the pitch circle |
| `linear` | `count`, `dx`, `dy` | `count` points, stepping by (dx, dy) |

## Checks done when loading

- Unknown keys and types are refused, as are missing sources, cycles and bare numbers.
- Positive sizes are required, and corner radii must be less than half a side.
- Chamfers must be less than half the height.
- A hole, pocket, slot or cutout that breaks out of the base, a boss that overhangs it, or a pad that doesn't
  touch it, is an error. On `profile` and `revolve` bases the wall checks are not done; the solid check
  (size, holes) and the drawing show what was built.
- A path that encloses no area, repeats a point or has an arc through three points in a line is an error; so
  is a revolve profile with r < 0 or not starting at z = 0, and an edge selector with unknown keys.
- A blind depth deeper than the base, a countersink or counterbore no bigger than its hole, or one deeper
  than the base, is an error.
- A wall under 1.2 mm between a feature and the edge, or under 0.6 mm of skin below a blind hole, is a
  **warning**. It is printed by `part build` and listed in the report.

## `print` and `review`

```yaml
print:
  orientation: front face down; countersinks open upward, no supports   # drawing note
  supports: none
  layer_height: 0.2
  walls: 6
  infill: 40% gyroid
  creality:                 # optional: write a Creality Print project (see printprep/creality3mf.py)
    slot: 3                 # CFS slot (1-4) holding the material
    process: {wall_loops: "6", sparse_infill_density: "40%"}   # Creality process keys, string values
review:
  confidence: medium        # low | medium | high (capped by the rules in docs/report-json.md)
  library_search: [{site: MakerWorld, query: "...", result: "..."}]
  open_questions: ["Measure the bolt pattern"]
```
